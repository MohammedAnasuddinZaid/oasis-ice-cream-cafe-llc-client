"""Persistent cart management with authoritative catalogue validation."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import check_availability, get_variant
from backend.app.db.models.business import BusinessSetting
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.db.models.commerce import Cart, CartItem, Checkout
from backend.app.errors import CartError, InvalidInput, NotFound


def get_active_cart(
    db: Session, customer_id: str, business_id: str, *, create: bool = True
) -> Cart | None:
    cart = db.scalar(
        select(Cart).where(
            Cart.customer_id == customer_id,
            Cart.business_id == business_id,
            Cart.status == "ACTIVE",
        )
    )
    if cart is None and create:
        cart = Cart(
            business_id=business_id, customer_id=customer_id, status="ACTIVE", currency="INR"
        )
        db.add(cart)
        db.commit()
        db.refresh(cart)
    return cart


def cart_items(db: Session, cart_id: str) -> list[CartItem]:
    return list(
        db.scalars(
            select(CartItem).where(CartItem.cart_id == cart_id).order_by(CartItem.created_at)
        ).all()
    )


def _validate_quantity(quantity: int, setting: BusinessSetting) -> None:
    if not isinstance(quantity, int) or quantity < 1 or quantity > setting.max_cart_quantity:
        raise InvalidInput(f"Quantity must be between 1 and {setting.max_cart_quantity}")


def add_items(
    db: Session,
    cart: Cart,
    selections: list[tuple[str, int]],
    setting: BusinessSetting,
) -> list[CartItem]:
    """Validate every requested line first, then write the whole batch atomically.

    A multi-item message must never leave a half-added cart when one line fails
    (for example because another size went out of stock mid-conversation).
    """
    if not selections:
        return []
    merged: dict[str, int] = {}
    for variant_id, quantity in selections:
        _validate_quantity(quantity, setting)
        merged[variant_id] = merged.get(variant_id, 0) + quantity

    resolved: list[tuple[ProductVariant, Product, int]] = []
    for variant_id, quantity in merged.items():
        _validate_quantity(quantity, setting)
        variant, product = get_variant(db, variant_id, cart.business_id)
        available, reason = check_availability(db, variant_id, cart.business_id, quantity)
        if not available:
            raise CartError(reason)
        resolved.append((variant, product, quantity))

    items: list[CartItem] = []
    for variant, product, quantity in resolved:
        item = db.scalar(
            select(CartItem).where(
                CartItem.cart_id == cart.id, CartItem.variant_id == variant.id
            )
        )
        if item is not None:
            new_quantity = item.quantity + quantity
            _validate_quantity(new_quantity, setting)
            available, reason = check_availability(
                db, variant.id, cart.business_id, new_quantity
            )
            if not available:
                raise CartError(reason)
            item.quantity = new_quantity
        else:
            item = CartItem(
                cart_id=cart.id,
                variant_id=variant.id,
                product_id=product.id,
                product_name=product.name,
                variant_name=variant.name,
                size_label=variant.size_label,
                quantity=quantity,
                unit_price_minor=variant.price_minor,
            )
            db.add(item)
        items.append(item)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    for item in items:
        db.refresh(item)
    return items


def add_item(
    db: Session,
    cart: Cart,
    variant_id: str,
    quantity: int,
    setting: BusinessSetting,
) -> CartItem:
    return add_items(db, cart, [(variant_id, quantity)], setting)[0]


def set_quantity(
    db: Session, cart: Cart, variant_id: str, quantity: int, setting: BusinessSetting
) -> None:
    if quantity == 0:
        remove_item(db, cart, variant_id)
        return
    _validate_quantity(quantity, setting)
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id)
    )
    if item is None:
        raise NotFound("That item is not in your cart")
    available, reason = check_availability(db, variant_id, cart.business_id, quantity)
    if not available:
        raise CartError(reason)
    item.quantity = quantity
    db.commit()


def adjust_quantity(
    db: Session,
    cart: Cart,
    variant_id: str,
    delta: int,
    setting: BusinessSetting,
) -> CartItem | None:
    """Apply a relative change (``+1``, ``-2``) without going below zero."""
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id)
    )
    if item is None:
        raise NotFound("That item is not in your cart")
    new_quantity = item.quantity + delta
    if new_quantity <= 0:
        db.delete(item)
        db.commit()
        return None
    _validate_quantity(new_quantity, setting)
    available, reason = check_availability(db, variant_id, cart.business_id, new_quantity)
    if not available:
        raise CartError(reason)
    item.quantity = new_quantity
    db.commit()
    db.refresh(item)
    return item


def replace_item(
    db: Session,
    cart: Cart,
    old_variant_id: str,
    new_variant_id: str,
    quantity: int,
    setting: BusinessSetting,
) -> CartItem:
    """Swap one cart line for another after validating the replacement first."""
    old_item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id, CartItem.variant_id == old_variant_id
        )
    )
    if old_item is None:
        raise NotFound("That item is not in your cart")
    _validate_quantity(quantity, setting)
    variant, product = get_variant(db, new_variant_id, cart.business_id)
    available, reason = check_availability(db, variant.id, cart.business_id, quantity)
    if not available:
        raise CartError(reason)
    if variant.id == old_variant_id:
        old_item.quantity = quantity
        db.commit()
        db.refresh(old_item)
        return old_item
    db.delete(old_item)
    replacement = CartItem(
        cart_id=cart.id,
        variant_id=variant.id,
        product_id=product.id,
        product_name=product.name,
        variant_name=variant.name,
        size_label=variant.size_label,
        quantity=quantity,
        unit_price_minor=variant.price_minor,
    )
    db.add(replacement)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(replacement)
    return replacement


def remove_item(db: Session, cart: Cart, variant_id: str) -> None:
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id)
    )
    if item is None:
        raise NotFound("That item is not in your cart")
    db.delete(item)
    db.commit()


def invalidate_pending_checkouts(db: Session, cart_id: str) -> None:
    for checkout in db.scalars(
        select(Checkout).where(Checkout.cart_id == cart_id, Checkout.status == "PENDING")
    ).all():
        checkout.status = "STALE"


def clear_cart(db: Session, cart: Cart, *, status: str = "CLEARED") -> None:
    for item in cart_items(db, cart.id):
        db.delete(item)
    invalidate_pending_checkouts(db, cart.id)
    cart.status = status
    db.commit()


def subtotal_minor(items: list[CartItem]) -> int:
    return sum(item.quantity * item.unit_price_minor for item in items)
