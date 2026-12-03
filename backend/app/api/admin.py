"""Authenticated admin JSON API for the small-business dashboard."""

from __future__ import annotations

import csv
import io
import logging
import time

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.admin.authoring import (
    draft_buzzword,
    draft_faq,
    draft_knowledge,
    draft_product,
)
from backend.app.admin.media import save_image
from backend.app.admin.service import audit, bump_knowledge_version
from backend.app.ai.cag import shop_knowledge_cache
from backend.app.bookings import ops as ops_bookings
from backend.app.bookings import service as bookings
from backend.app.catalog.service import get_business, get_business_settings, validate_image_url
from backend.app.config import Settings, get_settings
from backend.app.db.models.booking import Booking, Driver
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.db.models.commerce import Order, OrderItem
from backend.app.db.models.conversation import Conversation, Message
from backend.app.db.models.customer import FAQ, BuzzwordAlias, ConsentRecord, Customer, KnowledgeArticle
from backend.app.db.models.knowledge import KnowledgeGap
from backend.app.db.models.ops import ServiceReport
from backend.app.db.models.platform import AdminUser, AuditLog
from backend.app.db.session import get_db
from backend.app.errors import AppError, InvalidInput, NotFound
from backend.app.knowledge.gaps import list_gaps, set_resolved
from backend.app.orders.service import ORDER_TRANSITIONS, update_order_status
from backend.app.schemas.admin import (
    AssistPrompt,
    BookingRescheduleRequest,
    BusinessUpdate,
    BuzzwordCreate,
    BuzzwordUpdate,
    CustomerUpdate,
    FAQCreate,
    FAQUpdate,
    HandoffUpdate,
    ImageUploadRequest,
    KnowledgeArticleCreate,
    KnowledgeArticleUpdate,
    KnowledgeGapResolve,
    LoginRequest,
    OrderStatusUpdate,
    ProductCreate,
    ProductUpdate,
    SettingsUpdate,
    VariantCreate,
    VariantUpdate,
)
from backend.app.security.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    create_admin,
    logout,
    require_admin,
    require_csrf,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])
logger = logging.getLogger(__name__)


def _paginate(skip: int = 0, limit: int = 20) -> tuple[int, int]:
    return max(0, min(skip, 100_000)), max(1, min(limit, 100))


def _product_names(db: Session, business_id: str) -> list[str]:
    return list(
        db.scalars(select(Product.name).where(Product.business_id == business_id)).all()
    )


def _variant_out(v: ProductVariant) -> dict:
    return {
        "id": v.id,
        "name": v.name,
        "size_label": v.size_label,
        "pack_quantity": v.pack_quantity,
        "price_minor": v.price_minor,
        "currency": v.currency,
        "stock_quantity": v.stock_quantity,
        "track_stock": v.track_stock,
        "active": v.active,
    }


def _product_out(p: Product) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "category": p.category,
        "active": p.active,
        "ingredients": p.ingredients,
        "allergens": p.allergens,
        "dietary": p.dietary,
        "image_url": p.image_url,
        "variants": [_variant_out(v) for v in p.variants],
    }


def _order_out(o: Order, items: list[OrderItem] | None = None) -> dict:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "customer_id": o.customer_id,
        "status": o.status,
        "payment_status": o.payment_status,
        "payment_method": o.payment_method,
        "delivery_method": o.delivery_method,
        "address_snapshot": o.address_snapshot if o.delivery_method == "delivery" else {},
        "subtotal_minor": o.subtotal_minor,
        "delivery_fee_minor": o.delivery_fee_minor,
        "total_minor": o.total_minor,
        "currency": o.currency,
        "confirmed_at": o.confirmed_at.isoformat() if o.confirmed_at else None,
        "items": [
            {
                "product_name": i.product_name,
                "variant_name": i.variant_name,
                "size_label": i.size_label,
                "quantity": i.quantity,
                "unit_price_minor": i.unit_price_minor,
                "line_total_minor": i.line_total_minor,
            }
            for i in (items or [])
        ],
    }


@router.post("/login")
def admin_login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    from backend.app.security.auth import login

    token, csrf = login(db, payload.email, payload.password, settings)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=settings.admin_session_ttl_hours * 3600,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf, httponly=False, secure=settings.is_production, samesite="lax", path="/"
    )
    return {"status": "ok"}


@router.post("/logout")
def admin_logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    logout(db, request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"status": "ok"}


@router.get("/me")
def me(admin: AdminUser = Depends(require_admin)) -> dict:
    return {"email": admin.email, "full_name": admin.full_name}


@router.get("/overview")
def overview(db: Session = Depends(get_db), _admin: AdminUser = Depends(require_admin)) -> dict:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    counts: dict[str, int] = {
        str(status): int(count)
        for status, count in db.execute(
            select(Order.status, func.count()).group_by(Order.status)
        ).all()
    }
    return {
        "orders_by_status": counts,
        "total_orders": db.scalar(select(func.count()).select_from(Order)) or 0,
        "customers": db.scalar(select(func.count()).select_from(Customer)) or 0,
        "products": db.scalar(
            select(func.count()).select_from(Product).where(Product.business_id == business.id)
        )
        or 0,
        "knowledge_version": int(business.knowledge_version or 0),
        "accepting_orders": setting.accepting_orders,
        "cache_version": shop_knowledge_cache.version,
        "active_conversations": db.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.status == "ACTIVE")
        )
        or 0,
        "pending_handoffs": db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.handoff_status == "PENDING")
        )
        or 0,
        "recent_orders": [
            _order_out(o)
            for o in db.scalars(select(Order).order_by(Order.created_at.desc()).limit(5)).all()
        ],
    }


@router.get("/products")
def list_products_admin(
    skip: int = 0,
    limit: int = 20,
    search: str | None = None,
    active: bool | None = None,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    business = get_business(db)
    assert business is not None
    stmt = select(Product).where(Product.business_id == business.id)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(like),
                Product.description.ilike(like),
                Product.category.ilike(like),
            )
        )
    if active is not None:
        stmt = stmt.where(Product.active.is_(active))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    products = db.scalars(stmt.order_by(Product.name).offset(skip).limit(limit)).all()
    return {"total": total, "items": [_product_out(p) for p in products]}


@router.post("/products", status_code=201)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    name = payload.name.strip()
    if db.scalar(
        select(Product).where(
            Product.business_id == business.id, func.lower(Product.name) == name.lower()
        )
    ):
        raise InvalidInput("A product with that name already exists")
    variant_names = [variant.name.strip().lower() for variant in payload.variants]
    if len(set(variant_names)) != len(variant_names):
        raise InvalidInput("Variant names must be unique within a product")
    data = payload.model_dump(exclude={"variants", "image_url"})
    data["name"] = name
    product = Product(
        business_id=business.id,
        **data,
        image_url=validate_image_url(payload.image_url),
    )
    db.add(product)
    db.flush()
    for variant in payload.variants:
        db.add(ProductVariant(product_id=product.id, **variant.model_dump()))
    bump_knowledge_version(db, business.id)
    try:
        audit(
            db,
            admin,
            "product_created",
            target_type="product",
            target_id=product.id,
            metadata={"name": product.name},
        )
    except IntegrityError as exc:
        db.rollback()
        raise InvalidInput("A product or variant with that name already exists") from exc
    db.refresh(product)
    shop_knowledge_cache.invalidate(product.business_id)
    return _product_out(product)


@router.patch("/products/{product_id}")
def update_product(
    product_id: str,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    product = db.get(Product, product_id)
    if product is None:
        raise NotFound("Product not found")
    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is not None:
        updates["name"] = str(updates["name"]).strip()
        duplicate = db.scalar(
            select(Product).where(
                Product.business_id == product.business_id,
                func.lower(Product.name) == updates["name"].lower(),
                Product.id != product.id,
            )
        )
        if duplicate is not None:
            raise InvalidInput("A product with that name already exists")
    if "image_url" in updates:
        updates["image_url"] = validate_image_url(updates["image_url"])
    for key, value in updates.items():
        setattr(product, key, value)
    bump_knowledge_version(db, product.business_id)
    try:
        audit(
            db,
            admin,
            "product_updated",
            target_type="product",
            target_id=product.id,
            metadata=updates,
        )
    except IntegrityError as exc:
        db.rollback()
        raise InvalidInput("A product with that name already exists") from exc
    db.refresh(product)
    shop_knowledge_cache.invalidate(product.business_id)
    return _product_out(product)


@router.delete("/products/{product_id}")
def deactivate_product(
    product_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    product = db.get(Product, product_id)
    if product is None:
        raise NotFound("Product not found")
    product.active = False
    for variant in product.variants:
        variant.active = False
    bump_knowledge_version(db, product.business_id)
    audit(
        db,
        admin,
        "product_deactivated",
        target_type="product",
        target_id=product.id,
        metadata={"name": product.name},
    )
    shop_knowledge_cache.invalidate(product.business_id)
    return {"status": "deactivated"}


@router.post("/products/{product_id}/variants", status_code=201)
def create_variant(
    product_id: str,
    payload: VariantCreate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    product = db.get(Product, product_id)
    if product is None:
        raise NotFound("Product not found")
    if db.scalar(
        select(ProductVariant).where(
            ProductVariant.product_id == product.id,
            func.lower(ProductVariant.name) == payload.name.strip().lower(),
        )
    ):
        raise InvalidInput("A variant with that name already exists")
    variant = ProductVariant(
        product_id=product.id,
        **payload.model_dump(exclude={"name"}),
        name=payload.name.strip(),
    )
    db.add(variant)
    bump_knowledge_version(db, product.business_id)
    try:
        audit(db, admin, "variant_created", target_type="variant", target_id=variant.id)
    except IntegrityError as exc:
        db.rollback()
        raise InvalidInput("A variant with that name already exists") from exc
    shop_knowledge_cache.invalidate(product.business_id)
    return _variant_out(variant)


@router.patch("/variants/{variant_id}")
def update_variant(
    variant_id: str,
    payload: VariantUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    variant = db.get(ProductVariant, variant_id)
    if variant is None:
        raise NotFound("Variant not found")
    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is not None:
        updates["name"] = str(updates["name"]).strip()
        duplicate = db.scalar(
            select(ProductVariant).where(
                ProductVariant.product_id == variant.product_id,
                func.lower(ProductVariant.name) == updates["name"].lower(),
                ProductVariant.id != variant.id,
            )
        )
        if duplicate is not None:
            raise InvalidInput("A variant with that name already exists")
    for key, value in updates.items():
        setattr(variant, key, value)
    product = db.get(Product, variant.product_id)
    if product is not None:
        bump_knowledge_version(db, product.business_id)
    try:
        audit(
            db,
            admin,
            "variant_updated",
            target_type="variant",
            target_id=variant.id,
            metadata=updates,
        )
    except IntegrityError as exc:
        db.rollback()
        raise InvalidInput("A variant with that name already exists") from exc
    db.refresh(variant)
    if product:
        shop_knowledge_cache.invalidate(product.business_id)
    return _variant_out(variant)


@router.delete("/variants/{variant_id}")
def deactivate_variant(
    variant_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    variant = db.get(ProductVariant, variant_id)
    if variant is None:
        raise NotFound("Variant not found")
    variant.active = False
    product = db.get(Product, variant.product_id)
    if product is not None:
        bump_knowledge_version(db, product.business_id)
    audit(db, admin, "variant_deactivated", target_type="variant", target_id=variant.id)
    if product:
        shop_knowledge_cache.invalidate(product.business_id)
    return {"status": "deactivated"}


@router.get("/orders")
def list_orders(
    skip: int = 0,
    limit: int = 20,
    status: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    stmt = select(Order)
    if status:
        stmt = stmt.where(Order.status == status.upper())
    if search:
        stmt = stmt.where(Order.order_number.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    orders = db.scalars(stmt.order_by(Order.created_at.desc()).offset(skip).limit(limit)).all()
    return {"total": total, "items": [_order_out(o) for o in orders]}


@router.get("/orders/{order_id}")
def get_order(
    order_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise NotFound("Order not found")
    items = list(db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all())
    return _order_out(order, items)


@router.patch("/orders/{order_id}/status")
def change_order_status(
    order_id: str,
    payload: OrderStatusUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise NotFound("Order not found")
    try:
        update_order_status(db, order, payload.status.upper(), admin.id)
    except AppError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc
    return _order_out(order)


@router.get("/order-transitions")
def order_transitions(_admin: AdminUser = Depends(require_admin)) -> dict:
    return {key: sorted(value) for key, value in ORDER_TRANSITIONS.items()}


@router.get("/customers")
def list_customers(
    skip: int = 0,
    limit: int = 20,
    search: str | None = None,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    stmt = select(Customer)
    if search:
        like = f"%{search}%"
        stmt = stmt.where(
            or_(
                Customer.whatsapp_id.ilike(like),
                Customer.verified_name.ilike(like),
                Customer.email.ilike(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    customers = db.scalars(
        stmt.order_by(Customer.created_at.desc()).offset(skip).limit(limit)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": c.id,
                "whatsapp_id": c.whatsapp_id,
                "display_name": "***" if c.display_name == "Deleted customer" else c.display_name,
                "verified_name": c.verified_name,
                "email": c.email,
                "phone_number": c.phone_number,
                "registration_status": c.registration_status,
                "created_at": c.created_at.isoformat(),
            }
            for c in customers
        ],
    }


@router.get("/customers/{customer_id}")
def customer_detail(
    customer_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    """Customer 360: profile, lifetime counts, bookings and conversations."""
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise NotFound("Customer not found")

    booking_rows = list(
        db.scalars(
            select(Booking)
            .where(Booking.customer_id == customer.id)
            .order_by(Booking.created_at.desc())
        ).all()
    )
    conversation_rows = list(
        db.scalars(
            select(Conversation)
            .where(Conversation.customer_id == customer.id)
            .order_by(Conversation.updated_at.desc())
        ).all()
    )
    consent_rows = list(
        db.scalars(
            select(ConsentRecord)
            .where(ConsentRecord.customer_id == customer.id)
            .order_by(ConsentRecord.created_at.desc())
        ).all()
    )

    statuses = [booking.status for booking in booking_rows]
    return {
        "customer": {
            "id": customer.id,
            "whatsapp_id": customer.whatsapp_id,
            "display_name": (
                "***" if customer.display_name == "Deleted customer" else customer.display_name
            ),
            "verified_name": customer.verified_name,
            "phone_number": customer.phone_number,
            "email": customer.email,
            "registration_status": customer.registration_status,
            "created_at": customer.created_at.isoformat(),
        },
        "stats": {
            "bookings": len(booking_rows),
            "completed": statuses.count("COMPLETED"),
            "cancelled": statuses.count("CANCELLED"),
            "upcoming": sum(
                1
                for booking in booking_rows
                if booking.status in ("CONFIRMED", "OFFERED", "AWAITING_CUSTOMER")
            ),
            "first_booking_at": (
                booking_rows[-1].created_at.isoformat() if booking_rows else None
            ),
            "last_booking_at": (
                booking_rows[0].created_at.isoformat() if booking_rows else None
            ),
        },
        "bookings": [bookings.booking_out(db, booking) for booking in booking_rows],
        "conversations": [
            {
                "id": conversation.id,
                "status": conversation.status,
                "handoff_status": conversation.handoff_status,
                "updated_at": conversation.updated_at.isoformat(),
            }
            for conversation in conversation_rows
        ],
        "consent": [
            {
                "kind": record.kind,
                "text": record.text,
                "granted": record.granted,
                "source": record.source,
                "created_at": record.created_at.isoformat(),
            }
            for record in consent_rows
        ],
    }


@router.patch("/customers/{customer_id}")
def update_customer_admin(
    customer_id: str,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise NotFound("Customer not found")
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(customer, key, value)
    audit(db, admin, "customer_corrected", target_type="customer", target_id=customer.id)
    db.commit()
    return {"id": customer.id, "registration_status": customer.registration_status}


@router.delete("/customers/{customer_id}")
def request_customer_deletion(
    customer_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    from backend.app.customers.service import redact_customer

    customer = db.get(Customer, customer_id)
    if customer is None:
        raise NotFound("Customer not found")
    redact_customer(db, customer)
    audit(db, admin, "customer_redacted", target_type="customer", target_id=customer.id)
    return {"status": "redacted"}


@router.get("/conversations")
def list_conversations(
    skip: int = 0,
    limit: int = 20,
    handoff: bool | None = None,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    stmt = select(Conversation)
    if handoff is not None:
        stmt = stmt.where(
            Conversation.handoff_status == "PENDING"
            if handoff
            else Conversation.handoff_status != "PENDING"
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Conversation.last_interaction_at.desc()).offset(skip).limit(limit)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": c.id,
                "customer_id": c.customer_id,
                "state": c.state,
                "handoff_status": c.handoff_status,
                "handoff_reason": c.handoff_reason,
                "last_interaction_at": c.last_interaction_at.isoformat(),
            }
            for c in rows
        ],
    }


@router.get("/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    ).all()
    return {
        "items": [
            {"direction": m.direction, "type": m.message_type, "text": m.text_preview} for m in rows
        ]
    }


@router.post("/conversations/{conversation_id}/handoff")
def update_handoff(
    conversation_id: str,
    payload: HandoffUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    from backend.app.conversations.service import get_conversation, resolve_handoff

    conversation = get_conversation(db, conversation_id)
    if payload.action == "resolve":
        resolve_handoff(db, conversation)
    else:
        conversation.handoff_status = "HANDLING"
        db.commit()
    audit(
        db,
        admin,
        "handoff_" + payload.action,
        target_type="conversation",
        target_id=conversation.id,
    )
    return {"status": conversation.handoff_status}


@router.get("/settings")
def get_settings_admin(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    return {
        "business": {
            "id": business.id,
            "name": business.name,
            "description": business.description,
            "contact_email": business.contact_email,
            "contact_phone": business.contact_phone,
            "address": business.address,
            "business_hours": business.business_hours,
        },
        "settings": {
            "ordering_methods": setting.ordering_methods,
            "delivery_zones": setting.delivery_zones,
            "minimum_order_minor": setting.minimum_order_minor,
            "free_delivery_threshold_minor": setting.free_delivery_threshold_minor,
            "currency": setting.currency,
            "pickup_enabled": setting.pickup_enabled,
            "payment_methods": setting.payment_methods,
            "privacy_notice": setting.privacy_notice,
            "support_instructions": setting.support_instructions,
            "announcements": setting.announcements,
            "cancellation_policy": setting.cancellation_policy,
            "refund_policy": setting.refund_policy,
            "ai_enabled": setting.ai_enabled,
            "max_cart_quantity": setting.max_cart_quantity,
            "cart_timeout_minutes": setting.cart_timeout_minutes,
            "bot_name": setting.bot_name,
            "brand_voice": setting.brand_voice,
            "response_detail_level": setting.response_detail_level,
            "fallback_escalation_message": setting.fallback_escalation_message,
            "custom_business_rules": setting.custom_business_rules,
            "accepting_orders": setting.accepting_orders,
            "pause_message": setting.pause_message,
        },
    }


@router.patch("/settings/business")
def patch_business(
    payload: BusinessUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(business, key, value)
    bump_knowledge_version(db, business.id)
    audit(
        db,
        admin,
        "business_updated",
        target_type="business",
        target_id=business.id,
        metadata=updates,
    )
    shop_knowledge_cache.invalidate(business.id)
    return {"status": "ok", "knowledge_version": int(business.knowledge_version or 0)}


@router.patch("/settings")
def patch_settings(
    payload: SettingsUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    updates = payload.model_dump(exclude_unset=True)
    if "currency" in updates and updates["currency"]:
        updates["currency"] = str(updates["currency"]).strip().upper()
    for key, value in updates.items():
        setattr(setting, key, value)
    bump_knowledge_version(db, business.id)
    audit(
        db,
        admin,
        "business_settings_updated",
        target_type="business_setting",
        target_id=setting.id,
        metadata=updates,
    )
    shop_knowledge_cache.invalidate(business.id)
    return {"status": "ok", "knowledge_version": int(business.knowledge_version or 0)}


@router.get("/faqs")
def list_faqs(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    rows = db.scalars(
        select(FAQ).where(FAQ.business_id == business.id).order_by(FAQ.question)
    ).all()
    return {
        "items": [
            {
                "id": f.id,
                "question": f.question,
                "answer": f.answer,
                "category": f.category,
                "keywords": f.keywords,
                "active": f.active,
            }
            for f in rows
        ]
    }


@router.post("/faqs", status_code=201)
def create_faq(
    payload: FAQCreate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    if db.scalar(
        select(FAQ).where(
            FAQ.business_id == business.id,
            func.lower(FAQ.question) == payload.question.strip().lower(),
        )
    ):
        raise InvalidInput("An FAQ with that question already exists")
    faq = FAQ(
        business_id=business.id,
        **payload.model_dump(exclude={"question"}),
        question=payload.question.strip(),
    )
    db.add(faq)
    bump_knowledge_version(db, business.id)
    audit(db, admin, "faq_created", target_type="faq", target_id=faq.id)
    shop_knowledge_cache.invalidate(business.id)
    return {"id": faq.id, "question": faq.question}


@router.patch("/faqs/{faq_id}")
def update_faq(
    faq_id: str,
    payload: FAQUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    faq = db.get(FAQ, faq_id)
    if faq is None:
        raise NotFound("FAQ not found")
    updates = payload.model_dump(exclude_unset=True)
    if "question" in updates and updates["question"] is not None:
        updates["question"] = str(updates["question"]).strip()
        duplicate = db.scalar(
            select(FAQ).where(
                FAQ.business_id == faq.business_id,
                func.lower(FAQ.question) == updates["question"].lower(),
                FAQ.id != faq.id,
            )
        )
        if duplicate is not None:
            raise InvalidInput("An FAQ with that question already exists")
    for k, v in updates.items():
        setattr(faq, k, v)
    bump_knowledge_version(db, faq.business_id)
    audit(db, admin, "faq_updated", target_type="faq", target_id=faq.id, metadata=updates)
    shop_knowledge_cache.invalidate(faq.business_id)
    return {"id": faq.id, "question": faq.question}


@router.delete("/faqs/{faq_id}")
def delete_faq(
    faq_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    faq = db.get(FAQ, faq_id)
    if faq is None:
        raise NotFound("FAQ not found")
    business_id = faq.business_id
    db.delete(faq)
    bump_knowledge_version(db, business_id)
    audit(db, admin, "faq_deleted", target_type="faq", target_id=faq_id)
    shop_knowledge_cache.invalidate(business_id)
    return {"status": "deleted"}


# ----------------------- Knowledge Articles -----------------------


@router.get("/knowledge")
def list_knowledge(db: Session = Depends(get_db), _admin: AdminUser = Depends(require_admin)) -> dict:
    business = get_business(db)
    assert business is not None
    rows = db.scalars(
        select(KnowledgeArticle)
        .where(KnowledgeArticle.business_id == business.id)
        .order_by(KnowledgeArticle.title)
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "title": r.title,
                "category": r.category,
                "content": r.content,
                "keywords": r.keywords,
                "active": r.active,
            }
            for r in rows
        ]
    }


@router.post("/knowledge", status_code=201)
def create_knowledge(
    payload: KnowledgeArticleCreate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    if db.scalar(
        select(KnowledgeArticle).where(
            KnowledgeArticle.business_id == business.id,
            func.lower(KnowledgeArticle.title) == payload.title.strip().lower(),
        )
    ):
        raise InvalidInput("A knowledge article with that title already exists")
    row = KnowledgeArticle(
        business_id=business.id,
        **payload.model_dump(exclude={"title"}),
        title=payload.title.strip(),
    )
    db.add(row)
    bump_knowledge_version(db, business.id)
    audit(db, admin, "knowledge_created", target_type="knowledge_article", target_id=row.id)
    shop_knowledge_cache.invalidate(business.id)
    return {"id": row.id, "title": row.title}


@router.patch("/knowledge/{article_id}")
def update_knowledge(
    article_id: str,
    payload: KnowledgeArticleUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    row = db.get(KnowledgeArticle, article_id)
    if row is None:
        raise NotFound("Knowledge article not found")
    updates = payload.model_dump(exclude_unset=True)
    if "title" in updates and updates["title"] is not None:
        updates["title"] = str(updates["title"]).strip()
        duplicate = db.scalar(
            select(KnowledgeArticle).where(
                KnowledgeArticle.business_id == row.business_id,
                func.lower(KnowledgeArticle.title) == updates["title"].lower(),
                KnowledgeArticle.id != row.id,
            )
        )
        if duplicate is not None:
            raise InvalidInput("A knowledge article with that title already exists")
    for k, v in updates.items():
        setattr(row, k, v)
    bump_knowledge_version(db, row.business_id)
    audit(db, admin, "knowledge_updated", target_type="knowledge_article", target_id=row.id)
    shop_knowledge_cache.invalidate(row.business_id)
    return {"id": row.id, "title": row.title}


@router.delete("/knowledge/{article_id}")
def delete_knowledge(
    article_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    row = db.get(KnowledgeArticle, article_id)
    if row is None:
        raise NotFound("Knowledge article not found")
    bid = row.business_id
    db.delete(row)
    bump_knowledge_version(db, bid)
    audit(db, admin, "knowledge_deleted", target_type="knowledge_article", target_id=article_id)
    shop_knowledge_cache.invalidate(bid)
    return {"status": "deleted"}


# ----------------------- Buzzwords -----------------------


@router.get("/buzzwords")
def list_buzzwords(db: Session = Depends(get_db), _admin: AdminUser = Depends(require_admin)) -> dict:
    business = get_business(db)
    assert business is not None
    rows = db.scalars(
        select(BuzzwordAlias)
        .where(BuzzwordAlias.business_id == business.id)
        .order_by(BuzzwordAlias.trigger_phrase)
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "trigger_phrase": r.trigger_phrase,
                "canonical_term": r.canonical_term,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "notes": r.notes,
                "active": r.active,
            }
            for r in rows
        ]
    }


@router.post("/buzzwords", status_code=201)
def create_buzzword(
    payload: BuzzwordCreate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    if db.scalar(
        select(BuzzwordAlias).where(
            BuzzwordAlias.business_id == business.id,
            func.lower(BuzzwordAlias.trigger_phrase) == payload.trigger_phrase.strip().lower(),
        )
    ):
        raise InvalidInput("A buzzword with that trigger already exists")
    row = BuzzwordAlias(
        business_id=business.id,
        **payload.model_dump(exclude={"trigger_phrase"}),
        trigger_phrase=payload.trigger_phrase.strip(),
    )
    db.add(row)
    bump_knowledge_version(db, business.id)
    audit(db, admin, "buzzword_created", target_type="buzzword", target_id=row.id)
    shop_knowledge_cache.invalidate(business.id)
    return {"id": row.id, "trigger_phrase": row.trigger_phrase}


@router.patch("/buzzwords/{buzzword_id}")
def update_buzzword(
    buzzword_id: str,
    payload: BuzzwordUpdate,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    row = db.get(BuzzwordAlias, buzzword_id)
    if row is None:
        raise NotFound("Buzzword not found")
    updates = payload.model_dump(exclude_unset=True)
    if "trigger_phrase" in updates and updates["trigger_phrase"] is not None:
        updates["trigger_phrase"] = str(updates["trigger_phrase"]).strip()
        duplicate = db.scalar(
            select(BuzzwordAlias).where(
                BuzzwordAlias.business_id == row.business_id,
                func.lower(BuzzwordAlias.trigger_phrase)
                == updates["trigger_phrase"].lower(),
                BuzzwordAlias.id != row.id,
            )
        )
        if duplicate is not None:
            raise InvalidInput("A buzzword with that trigger already exists")
    for k, v in updates.items():
        setattr(row, k, v)
    bump_knowledge_version(db, row.business_id)
    audit(db, admin, "buzzword_updated", target_type="buzzword", target_id=row.id)
    shop_knowledge_cache.invalidate(row.business_id)
    return {"id": row.id, "trigger_phrase": row.trigger_phrase}


@router.delete("/buzzwords/{buzzword_id}")
def delete_buzzword(
    buzzword_id: str,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    row = db.get(BuzzwordAlias, buzzword_id)
    if row is None:
        raise NotFound("Buzzword not found")
    bid = row.business_id
    db.delete(row)
    bump_knowledge_version(db, bid)
    audit(db, admin, "buzzword_deleted", target_type="buzzword", target_id=buzzword_id)
    shop_knowledge_cache.invalidate(bid)
    return {"status": "deleted"}


# ----------------------- Prompt-assisted authoring -----------------------


@router.post("/assist/product-draft")
def assist_product_draft(
    payload: AssistPrompt,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    result = draft_product(payload.prompt, existing_names=_product_names(db, business.id))
    if payload.image_url:
        result["draft"]["image_url"] = validate_image_url(payload.image_url)
    result["duplicate_names"] = [
        name
        for name in _product_names(db, business.id)
        if name.lower() in payload.prompt.lower()
    ]
    return result


@router.post("/assist/faq-draft")
def assist_faq_draft(
    payload: AssistPrompt,
    _admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    return draft_faq(payload.prompt)


@router.post("/assist/knowledge-draft")
def assist_knowledge_draft(
    payload: AssistPrompt,
    _admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    return draft_knowledge(payload.prompt)


@router.post("/assist/buzzword-draft")
def assist_buzzword_draft(
    payload: AssistPrompt,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    return draft_buzzword(payload.prompt, product_names=_product_names(db, business.id))


@router.post("/uploads/image", status_code=201)
def upload_product_image(
    payload: ImageUploadRequest,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    _csrf=Depends(require_csrf),
) -> dict:
    business = get_business(db)
    assert business is not None
    result = save_image(
        media_root=settings.media_root,
        business_id=business.id,
        filename=payload.filename,
        content_type=payload.content_type,
        data_base64=payload.data_base64,
        max_bytes=settings.admin_upload_max_bytes,
    )
    audit(
        db,
        admin,
        "image_uploaded",
        target_type="business",
        target_id=business.id,
        metadata={"filename": result["filename"], "size_bytes": result["size_bytes"]},
    )
    return result


@router.get("/diagnostics")
def diagnostics(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    snapshot = shop_knowledge_cache.get(db, business.id)
    return {
        "app_env": settings.app_env,
        "whatsapp_mode": settings.whatsapp_mode,
        "ai_provider": settings.ai_provider,
        "database": db.get_bind().dialect.name,
        "accepting_orders": setting.accepting_orders,
        "knowledge_version": int(business.knowledge_version or 0),
        "cache_version": snapshot.version,
        "cache_age_seconds": round(time.monotonic() - snapshot.built_at, 1),
        "catalog_products": len({p["product_id"] for p in snapshot.product_index}),
        "catalog_variants": len(snapshot.product_index),
        "faqs": len(snapshot.faq_index),
        "knowledge_articles": len(snapshot.knowledge_index),
        "buzzwords": len(snapshot.buzzword_index),
        "pending_handoffs": db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.handoff_status == "PENDING")
        )
        or 0,
        "media_root": settings.media_root,
        "upload_limit_bytes": settings.admin_upload_max_bytes,
    }


# ----------------------- Knowledge gaps -----------------------


@router.get("/knowledge-gaps")
def list_knowledge_gaps(
    include_resolved: bool = False,
    limit: int = 50,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    rows = list_gaps(
        db,
        business.id,
        include_resolved=include_resolved,
        limit=limit,
    )
    return {
        "items": [
            {
                "id": row.id,
                "question": row.question,
                "occurrences": row.occurrences,
                "resolved": row.resolved,
                "first_asked_at": row.first_asked_at.isoformat(),
                "last_asked_at": row.last_asked_at.isoformat(),
            }
            for row in rows
        ]
    }


@router.patch("/knowledge-gaps/{gap_id}")
def resolve_knowledge_gap(
    gap_id: str,
    payload: KnowledgeGapResolve,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
    _csrf=Depends(require_csrf),
) -> dict:
    gap = db.get(KnowledgeGap, gap_id)
    if gap is None:
        raise NotFound("Knowledge gap not found")
    business = get_business(db)
    assert business is not None
    if gap.business_id != business.id:
        raise NotFound("Knowledge gap not found")
    created_faq_id: str | None = None
    if payload.answer:
        question = gap.question.strip()
        existing = db.scalar(
            select(FAQ).where(
                FAQ.business_id == business.id,
                func.lower(FAQ.question) == question.lower(),
            )
        )
        if existing is not None:
            existing.answer = payload.answer.strip()
            existing.active = True
            created_faq_id = existing.id
        else:
            faq = FAQ(
                business_id=business.id,
                question=question,
                answer=payload.answer.strip(),
                category=payload.category,
                keywords="",
                active=True,
            )
            db.add(faq)
            db.flush()
            created_faq_id = faq.id
        bump_knowledge_version(db, business.id)
        shop_knowledge_cache.invalidate(business.id)
    set_resolved(db, gap, payload.resolved)
    audit(
        db,
        admin,
        "knowledge_gap_resolved" if payload.resolved else "knowledge_gap_reopened",
        target_type="knowledge_gap",
        target_id=gap.id,
        metadata={"faq_id": created_faq_id, "occurrences": gap.occurrences},
    )
    return {
        "id": gap.id,
        "resolved": gap.resolved,
        "faq_id": created_faq_id,
        "knowledge_version": int(business.knowledge_version or 0),
    }


@router.get("/audit")
def audit_log(
    skip: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    rows = db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc()).offset(skip).limit(limit)
    ).all()
    return {
        "items": [
            {
                "id": a.id,
                "action": a.action,
                "actor_type": a.actor_type,
                "actor_id": a.actor_id,
                "target_type": a.target_type,
                "target_id": a.target_id,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }


@router.post("/bootstrap", status_code=201)
def bootstrap_admin(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """One-time bootstrap from env vars; refuses to overwrite an existing admin."""
    if db.scalar(select(AdminUser).limit(1)):
        raise InvalidInput("An administrator already exists. Use the CLI to reset a password.")
    if not settings.admin_bootstrap_email or not settings.admin_bootstrap_password:
        raise InvalidInput("ADMIN_BOOTSTRAP_EMAIL and ADMIN_BOOTSTRAP_PASSWORD are not configured")
    admin = create_admin(
        db,
        email=settings.admin_bootstrap_email,
        password=settings.admin_bootstrap_password.get_secret_value(),
        full_name="Store Owner",
    )
    return {"email": admin.email}


@router.get("/dispatch")
def dispatch_overview(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    drivers = list(
        db.scalars(
            select(Driver)
            .where(Driver.business_id == business.id)
            .order_by(Driver.created_at.asc())
        ).all()
    )
    counts = bookings.dashboard_counts(db)
    tower = ops_bookings.dispatch_tower(db)
    counts.update(tower["counts"])
    return {
        "counts": counts,
        "drivers": [bookings.driver_out(d) for d in drivers],
        "as_of": tower["as_of"],
    }


@router.get("/bookings")
def list_bookings(
    status: str = "",
    skip: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    """Dispatch queue: every van booking with its latest state."""
    skip, limit = _paginate(skip, limit)
    stmt = select(Booking).order_by(Booking.created_at.desc())
    if status:
        stmt = stmt.where(Booking.status == status)
    rows = db.scalars(stmt.offset(skip).limit(limit)).all()
    items = [bookings.booking_out(db, row) for row in rows]
    total = db.scalar(select(func.count()).select_from(Booking)) or 0
    return {"items": items, "total": int(total), "skip": skip, "limit": limit}


@router.get("/bookings/{booking_id}")
def get_booking_detail(
    booking_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    booking = bookings.get_booking(db, booking_id)
    payload = bookings.booking_out(db, booking)
    offer_items = []
    for offer in bookings.offers_for(db, booking):
        item = bookings.offer_out(offer)
        driver = db.get(Driver, offer.driver_id)
        item["driver_name"] = driver.name if driver else None
        offer_items.append(item)
    payload["offers"] = offer_items
    payload["events"] = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "actor_type": e.actor_type,
            "actor_id": e.actor_id,
            "details": e.details,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in bookings.events_for(db, booking)
    ]
    payload["notifications"] = [
        {
            "id": n.id,
            "recipient_type": n.recipient_type,
            "recipient": n.recipient,
            "channel": n.channel,
            "purpose": n.purpose,
            "text": n.text,
            "status": n.status,
            "simulated": n.simulated,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in bookings.notifications_for(db, booking)
    ]
    return payload


@router.post("/bookings/{booking_id}/cancel", dependencies=[Depends(require_csrf)])
def cancel_admin_booking(
    booking_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    booking = bookings.get_booking(db, booking_id)
    reason = str(payload.get("reason") or "admin override")
    bookings.cancel_booking(
        db,
        settings,
        booking,
        actor_type="admin",
        actor_id=_admin.id,
        reason=reason,
        provider=None,
    )
    return bookings.booking_out(db, bookings.get_booking(db, booking_id))


@router.post("/bookings/{booking_id}/reschedule", dependencies=[Depends(require_csrf)])
def reschedule_admin_booking(
    booking_id: str,
    payload: BookingRescheduleRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    booking = bookings.get_booking(db, booking_id)
    outcome = bookings.reschedule_booking(
        db,
        settings,
        booking,
        event_date=payload.event_date,
        time_slot=payload.time_slot,
        actor_type="admin",
        actor_id=_admin.id,
        provider=None,
        notify_customer_after=False,
    )
    return bookings.booking_out(db, outcome.booking)


@router.post("/bookings/{booking_id}/driver/assign", dependencies=[Depends(require_csrf)])
def assign_driver(
    booking_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    booking = bookings.get_booking(db, booking_id)
    driver_id = str(payload.get("driver_id") or "")
    driver = db.get(Driver, driver_id) if driver_id else None
    if driver is None:
        raise InvalidInput("Driver not found")
    bookings.admin_assign_driver(db, settings, booking, driver, actor_id=_admin.id)
    return bookings.booking_out(db, bookings.get_booking(db, booking_id))


@router.post("/bookings/{booking_id}/driver/offer", dependencies=[Depends(require_csrf)])
def offer_driver(
    booking_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    """Admin manually offers availability to the customer (human intervention path)."""
    booking = bookings.get_booking(db, booking_id)
    if booking.status not in {
        bookings.PENDING_DISPATCH,
        bookings.OFFERED,
        bookings.RESCHEDULE_REQUESTED,
        bookings.AWAITING_CUSTOMER,
    }:
        raise InvalidInput("This booking is not open for an availability offer")
    driver_id = str(payload.get("driver_id") or "")
    driver = db.get(Driver, driver_id) if driver_id else None
    if driver is None:
        raise InvalidInput("Choose a driver to offer to the customer")
    custom_text = str(payload.get("message") or "").strip() or None
    bookings.send_availability_offer(
        db,
        settings,
        booking,
        driver,
        actor_id=_admin.id,
        custom_text=custom_text,
        provider=None,
    )
    return bookings.booking_out(db, bookings.get_booking(db, booking_id))


@router.post("/bookings/{booking_id}/complete", dependencies=[Depends(require_csrf)])
def complete_admin_booking(
    booking_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    booking = bookings.get_booking(db, booking_id)
    bookings.complete_booking(db, booking, actor_id=_admin.id)
    return bookings.booking_out(db, bookings.get_booking(db, booking_id))


@router.get("/drivers")
def list_drivers(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    business = get_business(db)
    assert business is not None
    drivers = list(
        db.scalars(
            select(Driver).where(Driver.business_id == business.id).order_by(Driver.created_at.asc())
        ).all()
    )
    return {"items": [bookings.driver_out(d) for d in drivers]}


@router.get("/drivers/{driver_id}")
def get_driver_detail(
    driver_id: str,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    """Driver 360: profile, assignment/offer history and performance stats."""
    return bookings.driver_detail(db, driver_id)


@router.post("/drivers", status_code=201, dependencies=[Depends(require_csrf)])
def create_driver_endpoint(
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    from backend.app.security.driver_auth import create_driver

    business = get_business(db)
    assert business is not None
    name = str(payload.get("name") or "").strip()
    phone = str(payload.get("phone") or "").strip()
    password = str(payload.get("password") or "")
    if not name or not phone or not password:
        raise InvalidInput("Name, phone and password are required")
    areas = payload.get("service_areas") or []
    if isinstance(areas, str):
        areas = [item.strip() for item in areas.split(",") if item.strip()]
    driver = create_driver(
        db,
        business_id=business.id,
        name=name,
        phone=phone,
        password=password,
        email=str(payload.get("email") or "") or None,
        vehicle_label=str(payload.get("vehicle_label") or ""),
        service_areas=list(areas),
    )
    audit(
        db,
        _admin,
        "driver_created",
        target_type="driver",
        target_id=driver.id,
        metadata={"phone": phone},
    )
    db.commit()
    return bookings.driver_out(driver)


@router.patch("/drivers/{driver_id}", dependencies=[Depends(require_csrf)])
def update_driver_endpoint(
    driver_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    driver = db.get(Driver, driver_id)
    if driver is None:
        raise NotFound("Driver not found")
    if "active" in payload:
        driver.active = bool(payload.get("active"))
    if "vehicle_label" in payload:
        driver.vehicle_label = str(payload.get("vehicle_label") or "")[:120]
    if "service_areas" in payload:
        areas = payload.get("service_areas") or []
        if isinstance(areas, str):
            areas = [item.strip() for item in areas.split(",") if item.strip()]
        driver.service_areas = list(areas)
    if "name" in payload:
        driver.name = str(payload.get("name") or driver.name)[:150]
    audit(
        db,
        _admin,
        "driver_updated",
        target_type="driver",
        target_id=driver.id,
    )
    db.commit()
    return bookings.driver_out(driver)


@router.post("/drivers/{driver_id}/availability", dependencies=[Depends(require_csrf)])
def set_driver_availability(
    driver_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
) -> dict:
    driver = db.get(Driver, driver_id)
    if driver is None:
        raise NotFound("Driver not found")
    try:
        result = ops_bookings.set_availability(
            db,
            driver,
            str(payload.get("status") or ""),
            note=str(payload.get("note") or ""),
            actor_type="admin",
            actor_id=admin.id,
        )
    except AppError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc
    audit(db, admin, "driver_availability_changed", target_type="driver", target_id=driver.id)
    db.commit()
    return result


# ------------------------------------------------------------------- analytics


@router.get("/analytics/drivers")
def analytics_drivers(
    date_from: str = "",
    date_to: str = "",
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    return {
        "range": {"from": date_from or None, "to": date_to or None},
        "items": ops_bookings.all_driver_stats(
            db,
            date_from=date_from or None,
            date_to=date_to or None,
        ),
    }


@router.get("/analytics/zones")
def analytics_zones(
    date_from: str = "",
    date_to: str = "",
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    return {
        "range": {"from": date_from or None, "to": date_to or None},
        "items": ops_bookings.zone_analytics(
            db,
            date_from=date_from or None,
            date_to=date_to or None,
        ),
    }


@router.get("/analytics/consumption")
def analytics_consumption(
    date_from: str = "",
    date_to: str = "",
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    return {
        "range": {"from": date_from or None, "to": date_to or None},
        **ops_bookings.consumption_analytics(
            db,
            date_from=date_from or None,
            date_to=date_to or None,
        ),
    }


@router.get("/reports")
def list_service_reports(
    status: str = "",
    missing: bool = False,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    if missing:
        missing_rows = db.scalars(
            select(Booking)
            .where(
                Booking.status == "COMPLETED",
                ~select(ServiceReport.id)
                .where(ServiceReport.booking_id == Booking.id)
                .exists(),
            )
            .order_by(Booking.completed_at.desc())
            .offset(skip)
            .limit(limit)
        ).all()
        return {
            "missing": True,
            "items": [bookings.booking_out(db, booking) for booking in missing_rows],
        }

    stmt = select(ServiceReport).order_by(ServiceReport.created_at.desc())
    if status:
        stmt = stmt.where(ServiceReport.status == status.upper())
    report_rows = db.scalars(stmt.offset(skip).limit(limit)).all()
    return {
        "missing": False,
        "items": [ops_bookings.report_out(db, row) for row in report_rows],
    }


@router.post("/reports/{report_id}/review", dependencies=[Depends(require_csrf)])
def review_service_report(
    report_id: str,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(require_admin),
) -> dict:
    report = db.get(ServiceReport, report_id)
    if report is None:
        raise NotFound("Report not found")
    updated = ops_bookings.review_service_report(
        db, report, admin_id=admin.id, note=str(payload.get("note") or "")
    )
    audit(db, admin, "service_report_reviewed", target_type="service_report", target_id=report.id)
    db.commit()
    return ops_bookings.report_out(db, updated)


@router.get("/dispatch/assignments")
def dispatch_assignments(
    status: str = "",
    zone: str = "",
    driver_id: str = "",
    date_from: str = "",
    date_to: str = "",
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    """Dispatch control tower table with an explicit next required action."""
    skip, limit = _paginate(skip, limit)
    stmt = select(Booking).order_by(Booking.event_date.asc(), Booking.created_at.asc())
    if status:
        stmt = stmt.where(Booking.status == status.upper())
    if zone:
        stmt = stmt.where(Booking.area == zone)
    if driver_id:
        stmt = stmt.where(Booking.driver_id == driver_id)
    if date_from:
        stmt = stmt.where(Booking.event_date >= date_from)
    if date_to:
        stmt = stmt.where(Booking.event_date <= date_to)
    rows = db.scalars(stmt.offset(skip).limit(limit)).all()

    today = bookings.utcnow().date().isoformat()
    items = []
    for booking in rows:
        report = ops_bookings.report_for_booking(db, booking.id)
        items.append(
            {
                **bookings.booking_out(db, booking),
                "report_status": report.status if report else None,
                "next_action": _next_action(booking, report, today),
            }
        )
    return {"items": items}


def _next_action(booking: Booking, report: ServiceReport | None, today: str) -> str:
    if booking.status == "CANCELLED":
        return "Closed"
    if booking.status in {"PENDING_DISPATCH", "RESCHEDULE_REQUESTED"}:
        return "Assign an eligible driver"
    if booking.status == "OFFERED":
        return "Waiting for driver response"
    if booking.status == "AWAITING_CUSTOMER":
        return "Waiting for customer confirmation"
    if booking.status == "CONFIRMED":
        if booking.event_date and booking.event_date < today:
            return "Service date passed — confirm completion"
        return "Service scheduled"
    if booking.status == "COMPLETED":
        if report is None:
            return "Completion report missing"
        if report.status == "SUBMITTED":
            return "Review completion report"
        return "Closed"
    return "Review"


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text[:1] in {"=", "+", "-", "@"}:
        return "'" + text
    return text


def _csv_response(header: list[str], rows: list[list[object]], filename: str) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_safe(cell) for cell in row])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/exports/drivers.csv")
def export_drivers(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> Response:
    rows = [
        [
            item["name"],
            item["driver_id"],
            item["offers"],
            item["accepted"],
            item["rejected"],
            item["expired"],
            item["completed_services"],
            item["reports_submitted"],
            item["reports_missing"],
        ]
        for item in ops_bookings.all_driver_stats(db)
    ]
    return _csv_response(
        [
            "Driver",
            "Driver ID",
            "Offers",
            "Accepted",
            "Rejected",
            "Expired",
            "Completed services",
            "Reports submitted",
            "Reports missing",
        ],
        rows,
        "oasis-driver-performance.csv",
    )


@router.get("/exports/reports.csv")
def export_reports(
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> Response:
    rows = []
    for report in db.scalars(
        select(ServiceReport).order_by(ServiceReport.created_at.desc())
    ).all():
        out = ops_bookings.report_out(db, report)
        rows.append(
            [
                out["booking_reference"],
                out["driver_name"],
                out["status"],
                out["submitted_at"],
                "; ".join(
                    f"{line['quantity']} {line['unit']}" for line in out["lines"]
                ),
                out["notes"],
                out["version"],
            ]
        )
    return _csv_response(
        ["Booking", "Driver", "Status", "Submitted", "Quantities", "Notes", "Version"],
        rows,
        "oasis-service-reports.csv",
    )


@router.get("/exports/consumption.csv")
def export_consumption(
    date_from: str = "",
    date_to: str = "",
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> Response:
    data = ops_bookings.consumption_analytics(
        db, date_from=date_from or None, date_to=date_to or None
    )
    rows = [
        [row["driver"], row["unit"], row["quantity"]] for row in data["by_driver"]
    ]
    return _csv_response(
        ["Driver", "Unit", "Quantity"],
        rows,
        "oasis-consumption.csv",
    )


__all__ = ["router"]
