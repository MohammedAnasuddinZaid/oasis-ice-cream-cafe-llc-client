"""Authenticated admin JSON API for the small-business dashboard."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.admin.service import audit
from backend.app.ai.cag import shop_knowledge_cache
from backend.app.catalog.service import get_business, get_business_settings, validate_image_url
from backend.app.config import Settings, get_settings
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.db.models.commerce import Order, OrderItem
from backend.app.db.models.conversation import Conversation, Message
from backend.app.db.models.customer import FAQ, BuzzwordAlias, Customer, KnowledgeArticle
from backend.app.db.models.platform import AdminUser, AuditLog
from backend.app.db.session import get_db
from backend.app.errors import AppError, InvalidInput, NotFound
from backend.app.orders.service import ORDER_TRANSITIONS, update_order_status
from backend.app.schemas.admin import (
    BusinessUpdate,
    BuzzwordCreate,
    BuzzwordUpdate,
    CustomerUpdate,
    FAQCreate,
    FAQUpdate,
    HandoffUpdate,
    KnowledgeArticleCreate,
    KnowledgeArticleUpdate,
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
        "variants": [
            {
                "id": v.id,
                "name": v.name,
                "size_label": v.size_label,
                "price_minor": v.price_minor,
                "currency": v.currency,
                "stock_quantity": v.stock_quantity,
                "track_stock": v.track_stock,
                "active": v.active,
            }
            for v in p.variants
        ],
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
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(require_admin),
) -> dict:
    skip, limit = _paginate(skip, limit)
    total = db.scalar(select(func.count()).select_from(Product)) or 0
    products = db.scalars(select(Product).order_by(Product.name).offset(skip).limit(limit)).all()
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
    if db.scalar(
        select(Product).where(Product.business_id == business.id, Product.name == payload.name)
    ):
        raise InvalidInput("A product with that name already exists")
    product = Product(
        business_id=business.id,
        **payload.model_dump(exclude={"variants"}),
        image_url=validate_image_url(payload.image_url),
    )
    db.add(product)
    db.flush()
    for variant in payload.variants:
        db.add(ProductVariant(product_id=product.id, **variant.model_dump()))
    audit(
        db,
        admin,
        "product_created",
        target_type="product",
        target_id=product.id,
        metadata={"name": product.name},
    )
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
    if "image_url" in updates:
        updates["image_url"] = validate_image_url(updates["image_url"])
    for key, value in updates.items():
        setattr(product, key, value)
    audit(
        db, admin, "product_updated", target_type="product", target_id=product.id, metadata=updates
    )
    db.commit()
    db.refresh(product)
    shop_knowledge_cache.invalidate(product.business_id)
    return _product_out(product)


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
    variant = ProductVariant(product_id=product.id, **payload.model_dump())
    db.add(variant)
    audit(db, admin, "variant_created", target_type="variant", target_id=variant.id)
    db.commit()
    shop_knowledge_cache.invalidate(product.business_id)
    return {
        "id": variant.id,
        "name": variant.name,
        "price_minor": variant.price_minor,
        "active": variant.active,
    }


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
    for key, value in updates.items():
        setattr(variant, key, value)
    audit(
        db, admin, "variant_updated", target_type="variant", target_id=variant.id, metadata=updates
    )
    db.commit()
    db.refresh(variant)
    product = db.get(Product, variant.product_id)
    if product:
        shop_knowledge_cache.invalidate(product.business_id)
    return {
        "id": variant.id,
        "name": variant.name,
        "price_minor": variant.price_minor,
        "active": variant.active,
    }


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
    audit(
        db,
        admin,
        "business_updated",
        target_type="business",
        target_id=business.id,
        metadata=updates,
    )
    db.commit()
    shop_knowledge_cache.invalidate(business.id)
    return {"status": "ok"}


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
    for key, value in updates.items():
        setattr(setting, key, value)
    audit(
        db,
        admin,
        "business_settings_updated",
        target_type="business_setting",
        target_id=setting.id,
        metadata=updates,
    )
    db.commit()
    shop_knowledge_cache.invalidate(business.id)
    return {"status": "ok"}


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
    faq = FAQ(business_id=business.id, **payload.model_dump())
    db.add(faq)
    audit(db, admin, "faq_created", target_type="faq", target_id=faq.id)
    db.commit()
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
    for k, v in updates.items():
        setattr(faq, k, v)
    audit(db, admin, "faq_updated", target_type="faq", target_id=faq.id, metadata=updates)
    db.commit()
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
    audit(db, admin, "faq_deleted", target_type="faq", target_id=faq_id)
    db.commit()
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
    row = KnowledgeArticle(business_id=business.id, **payload.model_dump())
    db.add(row)
    audit(db, admin, "knowledge_created", target_type="knowledge_article", target_id=row.id)
    db.commit()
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
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    audit(db, admin, "knowledge_updated", target_type="knowledge_article", target_id=row.id)
    db.commit()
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
    audit(db, admin, "knowledge_deleted", target_type="knowledge_article", target_id=article_id)
    db.commit()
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
    row = BuzzwordAlias(business_id=business.id, **payload.model_dump())
    db.add(row)
    audit(db, admin, "buzzword_created", target_type="buzzword", target_id=row.id)
    db.commit()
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
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    audit(db, admin, "buzzword_updated", target_type="buzzword", target_id=row.id)
    db.commit()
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
    audit(db, admin, "buzzword_deleted", target_type="buzzword", target_id=buzzword_id)
    db.commit()
    shop_knowledge_cache.invalidate(bid)
    return {"status": "deleted"}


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


__all__ = ["router"]
