"""Persistent cart management with authoritative catalogue validation."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import check_availability, get_variant
from backend.app.db.models.business import BusinessSetting
from backend.app.db.models.commerce import Cart, CartItem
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


def add_item(
    db: Session,
    cart: Cart,
    variant_id: str,
    quantity: int,
    setting: BusinessSetting,
) -> CartItem:
    _validate_quantity(quantity, setting)
    variant, product = get_variant(db, variant_id, cart.business_id)
    available, reason = check_availability(db, variant_id, cart.business_id, quantity)
    if not available:
        raise CartError(reason)
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant.id)
    )
    if item:
        new_quantity = item.quantity + quantity
        _validate_quantity(new_quantity, setting)
        available, reason = check_availability(db, variant_id, cart.business_id, new_quantity)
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
    db.commit()
    db.refresh(item)
    return item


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


def remove_item(db: Session, cart: Cart, variant_id: str) -> None:
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant_id)
    )
    if item is None:
        raise NotFound("That item is not in your cart")
    db.delete(item)
    db.commit()


def clear_cart(db: Session, cart: Cart, *, status: str = "CLEARED") -> None:
    for item in cart_items(db, cart.id):
        db.delete(item)
    cart.status = status
    db.commit()


def subtotal_minor(items: list[CartItem]) -> int:
    return sum(item.quantity * item.unit_price_minor for item in items)
