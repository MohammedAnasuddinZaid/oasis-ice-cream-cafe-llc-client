"""Checkout, explicit confirmation and transactional order persistence."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.cart.service import cart_items
from backend.app.catalog.service import format_money
from backend.app.db.base import as_utc, utcnow
from backend.app.db.models.business import BusinessSetting
from backend.app.db.models.commerce import Cart, CartItem, Checkout, Order, OrderItem
from backend.app.db.models.customer import Customer
from backend.app.db.models.platform import AuditLog
from backend.app.delivery.service import delivery_quote, format_address
from backend.app.errors import Forbidden, InvalidInput, InvalidStateTransition, NotFound, OrderError

ORDER_TRANSITIONS: dict[str, set[str]] = {
    "CONFIRMED": {"ACCEPTED_BY_STORE", "CANCELLED"},
    "ACCEPTED_BY_STORE": {"PREPARING", "CANCELLED"},
    "PREPARING": {"READY_FOR_PICKUP", "OUT_FOR_DELIVERY", "CANCELLED"},
    "READY_FOR_PICKUP": {"COMPLETED", "CANCELLED"},
    "OUT_FOR_DELIVERY": {"COMPLETED", "CANCELLED"},
    "COMPLETED": set(),
    "CANCELLED": set(),
}


@dataclass(frozen=True)
class Quote:
    items: tuple[CartItem, ...]
    unit_prices: dict[str, int]
    subtotal_minor: int
    delivery_fee_minor: int
    discount_minor: int
    total_minor: int
    currency: str
    fingerprint: str
    delivery_label: str
    eta_minutes: int | None


def _fingerprint(
    items: tuple[CartItem, ...],
    unit_prices: dict[str, int],
    method: str,
    address: dict,
    subtotal: int,
    fee: int,
    currency: str,
) -> str:
    payload = {
        "items": sorted(
            [
                {
                    "variant_id": i.variant_id,
                    "quantity": i.quantity,
                    "unit_price_minor": unit_prices[i.variant_id],
                }
                for i in items
            ],
            key=lambda x: str(x["variant_id"]),
        ),
        "method": method,
        "address": address,
        "subtotal_minor": subtotal,
        "delivery_fee_minor": fee,
        "currency": currency,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def build_quote(
    db: Session,
    *,
    cart: Cart,
    setting: BusinessSetting,
    method: str,
    address: dict,
) -> Quote:
    items = tuple(cart_items(db, cart.id))
    if not items:
        raise OrderError("Your cart is empty")
    unit_prices: dict[str, int] = {}
    for item in items:
        from backend.app.catalog.service import check_availability, get_variant

        variant, product = get_variant(db, item.variant_id, cart.business_id)
        available, reason = check_availability(db, item.variant_id, cart.business_id, item.quantity)
        if not available or not product.active or not variant.active:
            raise OrderError(reason or f"{item.product_name} is no longer available")
        unit_prices[item.variant_id] = variant.price_minor
    subtotal = sum(item.quantity * unit_prices[item.variant_id] for item in items)
    meta = delivery_quote(setting, method, subtotal, address)
    fee = int(meta["fee_minor"])
    total = subtotal + fee
    return Quote(
        items=items,
        unit_prices=unit_prices,
        subtotal_minor=subtotal,
        delivery_fee_minor=fee,
        discount_minor=0,
        total_minor=total,
        currency=setting.currency,
        fingerprint=_fingerprint(
            items, unit_prices, method, address, subtotal, fee, setting.currency
        ),
        delivery_label=str(meta["label"]),
        eta_minutes=meta.get("eta_minutes"),
    )


def prepare_checkout(
    db: Session,
    *,
    customer: Customer,
    cart: Cart,
    setting: BusinessSetting,
    method: str,
    address: dict,
    payment_method: str = "",
) -> Checkout:
    if not setting.accepting_orders:
        raise OrderError(
            (setting.pause_message or "").strip()
            or "We're not accepting new orders right now. Please try again later."
        )
    quote = build_quote(db, cart=cart, setting=setting, method=method, address=address)
    for old in db.scalars(
        select(Checkout).where(Checkout.cart_id == cart.id, Checkout.status == "PENDING")
    ).all():
        old.status = "STALE"
    checkout = Checkout(
        business_id=customer.business_id,
        customer_id=customer.id,
        cart_id=cart.id,
        status="PENDING",
        delivery_method=method,
        address_snapshot=dict(address),
        subtotal_minor=quote.subtotal_minor,
        delivery_fee_minor=quote.delivery_fee_minor,
        discount_minor=quote.discount_minor,
        total_minor=quote.total_minor,
        currency=quote.currency,
        payment_method=payment_method,
        quote_fingerprint=quote.fingerprint,
        confirmation_token=secrets.token_urlsafe(24),
        idempotency_key=secrets.token_urlsafe(24),
        expires_at=utcnow() + timedelta(minutes=30),
    )
    db.add(checkout)
    db.commit()
    db.refresh(checkout)
    db.add(
        AuditLog(
            business_id=customer.business_id,
            actor_type="customer",
            actor_id=customer.id,
            action="checkout_prepared",
            target_type="checkout",
            target_id=checkout.id,
            details={"total_minor": checkout.total_minor, "method": method},
        )
    )
    db.commit()
    return checkout


def _order_number(db: Session) -> str:
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%d")
    for _ in range(5):
        candidate = f"FS-{stamp}-{secrets.token_hex(3).upper()}"
        if db.scalar(select(Order.id).where(Order.order_number == candidate)) is None:
            return candidate
    raise OrderError("Could not generate a unique order number")


def confirm_order(
    db: Session,
    *,
    customer: Customer,
    confirmation_token: str,
    idempotency_key: str | None = None,
) -> Order:
    """Create an order only with a bound, explicit confirmation. Safe to retry."""
    checkout = db.scalar(select(Checkout).where(Checkout.confirmation_token == confirmation_token))
    if checkout is None:
        raise OrderError("That confirmation code is invalid or has expired")
    if checkout.customer_id != customer.id:
        raise Forbidden("That checkout belongs to another customer")
    if idempotency_key and checkout.idempotency_key != idempotency_key:
        raise OrderError("Confirmation code does not match this checkout")

    existing = db.scalar(select(Order).where(Order.checkout_id == checkout.id))
    if existing is not None:
        return existing  # idempotent replay of the same confirmation
    if checkout.status == "CONFIRMED":
        raise OrderError("This checkout was already confirmed")
    if checkout.status != "PENDING" or as_utc(checkout.expires_at) < utcnow():
        raise OrderError("This order preview is no longer valid; please review your cart again")

    setting = db.scalar(
        select(BusinessSetting).where(BusinessSetting.business_id == customer.business_id)
    )
    if setting is not None and not setting.accepting_orders:
        raise OrderError(
            (setting.pause_message or "").strip()
            or "We're not accepting new orders right now. Please try again later."
        )
    cart = db.get(Cart, checkout.cart_id)
    if setting is None or cart is None or cart.status != "ACTIVE":
        raise OrderError("Your cart is no longer active; please start a new order")
    try:
        quote = build_quote(
            db,
            cart=cart,
            setting=setting,
            method=checkout.delivery_method,
            address=checkout.address_snapshot or {},
        )
    except OrderError:
        checkout.status = "STALE"
        db.commit()
        raise
    if quote.fingerprint != checkout.quote_fingerprint:
        checkout.status = "STALE"
        db.commit()
        raise OrderError(
            "Prices or availability changed since your summary. "
            f"The new total is {format_money(quote.total_minor, quote.currency)}. Please review again."
        )

    order = Order(
        order_number=_order_number(db),
        business_id=customer.business_id,
        customer_id=customer.id,
        checkout_id=checkout.id,
        delivery_method=checkout.delivery_method,
        address_snapshot=checkout.address_snapshot or {},
        status="CONFIRMED",
        payment_status="PENDING",
        payment_method=checkout.payment_method,
        subtotal_minor=quote.subtotal_minor,
        delivery_fee_minor=quote.delivery_fee_minor,
        discount_minor=quote.discount_minor,
        total_minor=quote.total_minor,
        currency=quote.currency,
        confirmed_at=utcnow(),
    )
    db.add(order)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise OrderError("Could not create the order; please try again") from exc
    for item in quote.items:
        db.add(
            OrderItem(
                order_id=order.id,
                product_id=item.product_id,
                variant_id=item.variant_id,
                product_name=item.product_name,
                variant_name=item.variant_name,
                size_label=item.size_label,
                quantity=item.quantity,
                unit_price_minor=quote.unit_prices[item.variant_id],
                line_total_minor=item.quantity * quote.unit_prices[item.variant_id],
            )
        )
    checkout.status = "CONFIRMED"
    checkout.confirmed_at = utcnow()
    cart.status = "CHECKED_OUT"
    db.add(
        AuditLog(
            business_id=customer.business_id,
            actor_type="customer",
            actor_id=customer.id,
            action="order_confirmed",
            target_type="order",
            target_id=order.id,
            details={"order_number": order.order_number, "total_minor": order.total_minor},
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise OrderError("Could not create the order; please try again") from exc
    db.refresh(order)
    return order


def get_order_by_number(db: Session, customer: Customer, order_number: str) -> Order:
    order = db.scalar(select(Order).where(Order.order_number == order_number.strip().upper()))
    if order is None:
        raise NotFound("Order not found")
    if order.customer_id != customer.id:
        raise Forbidden("You can only view your own orders")
    return order


def latest_order(db: Session, customer: Customer) -> Order | None:
    return db.scalar(
        select(Order).where(Order.customer_id == customer.id).order_by(Order.confirmed_at.desc())
    )


def list_orders(db: Session, customer: Customer, *, limit: int = 20) -> list[Order]:
    return list(
        db.scalars(
            select(Order)
            .where(Order.customer_id == customer.id)
            .order_by(Order.confirmed_at.desc())
            .limit(limit)
        ).all()
    )


def update_order_status(db: Session, order: Order, new_status: str, actor_id: str) -> Order:
    if new_status not in ORDER_TRANSITIONS:
        raise InvalidInput("Unsupported order status")
    if new_status not in ORDER_TRANSITIONS[order.status]:
        raise InvalidStateTransition(f"Cannot change {order.status} to {new_status}")
    previous = order.status
    order.status = new_status
    db.add(
        AuditLog(
            business_id=order.business_id,
            actor_type="admin",
            actor_id=actor_id,
            action="order_status_changed",
            target_type="order",
            target_id=order.id,
            details={"from": previous, "to": new_status, "order_number": order.order_number},
        )
    )
    db.commit()
    db.refresh(order)
    return order


def order_items(db: Session, order_id: str) -> list[OrderItem]:
    return list(
        db.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == order_id)
            .order_by(OrderItem.product_name)
        ).all()
    )


def order_for_confirmation_token(
    db: Session, customer: Customer, token: str
) -> Order | None:
    token = (token or "").strip().lower()
    if not token:
        return None
    checkout = db.scalar(
        select(Checkout).where(
            Checkout.customer_id == customer.id,
            Checkout.confirmation_token == token,
        )
    )
    if checkout is None:
        return None
    return db.scalar(select(Order).where(Order.checkout_id == checkout.id))


def cancel_order_by_customer(db: Session, order: Order, customer: Customer) -> Order:
    if order.customer_id != customer.id:
        raise Forbidden("You can only cancel your own orders")
    if order.status not in {"CONFIRMED", "ACCEPTED_BY_STORE"}:
        raise OrderError(
            "This order is already being prepared, so it cannot be cancelled in chat. "
            "Please contact the shop for help."
        )
    previous = order.status
    order.status = "CANCELLED"
    db.add(
        AuditLog(
            business_id=order.business_id,
            actor_type="customer",
            actor_id=customer.id,
            action="order_cancelled_by_customer",
            target_type="order",
            target_id=order.id,
            details={"from": previous, "order_number": order.order_number},
        )
    )
    db.commit()
    db.refresh(order)
    return order


def popular_products(
    db: Session, business_id: str, *, limit: int = 3
) -> list[dict[str, int | str]]:
    """Rank products by real ordered quantity, excluding cancelled orders."""
    rows = db.execute(
        select(
            OrderItem.product_id,
            OrderItem.product_name,
            func.sum(OrderItem.quantity).label("ordered_quantity"),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.business_id == business_id, Order.status != "CANCELLED")
        .group_by(OrderItem.product_id, OrderItem.product_name)
        .order_by(func.sum(OrderItem.quantity).desc())
        .limit(max(1, min(limit, 10)))
    ).all()
    return [
        {
            "product_id": str(row.product_id),
            "product_name": str(row.product_name),
            "ordered_quantity": int(row.ordered_quantity or 0),
        }
        for row in rows
    ]


def quote_text(db: Session, checkout: Checkout) -> str:
    lines = ["*Order summary*"]
    for item in cart_items(db, checkout.cart_id):
        unit = db.get(CartItem, item.id)
        assert unit is not None
        lines.append(
            f"• {item.quantity} × {item.product_name} ({item.variant_name}"
            + (f", {item.size_label}" if item.size_label else "")
            + f") — {format_money(unit.unit_price_minor * item.quantity, checkout.currency)}"
        )
    lines.append(f"Subtotal — {format_money(checkout.subtotal_minor, checkout.currency)}")
    lines.append(f"Delivery — {format_money(checkout.delivery_fee_minor, checkout.currency)}")
    lines.append(f"*Total — {format_money(checkout.total_minor, checkout.currency)}*")
    if checkout.delivery_method == "delivery":
        lines.append(f"Delivery address:\n{format_address(checkout.address_snapshot or {})}")
    else:
        lines.append("Pickup from our store.")
    if checkout.payment_method:
        lines.append(f"Payment method: {checkout.payment_method}")
    lines.append(
        "Reply CONFIRM "
        + checkout.confirmation_token[:8]
        + " (or tap Confirm) to place this order."
    )
    return "\n".join(lines)
