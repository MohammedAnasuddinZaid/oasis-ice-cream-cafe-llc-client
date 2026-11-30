from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.cart.service import add_item, cart_items, get_active_cart, set_quantity, subtotal_minor
from backend.app.catalog.service import get_business, get_business_settings, list_products, list_variants
from backend.app.customers.service import get_or_create_customer


def test_cart_persists_and_calculates(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    customer, _ = get_or_create_customer(db, business.id, wa_id="cart-user", bsuid=None)
    cart = get_active_cart(db, customer.id, business.id)
    assert cart is not None

    product = next(p for p in list_products(db, business.id) if p.name == "Belgian Chocolate")
    variant = next(v for v in list_variants(db, product.id, business.id) if "500" in v.size_label)
    add_item(db, cart, variant.id, 2, setting)
    items = cart_items(db, cart.id)
    assert len(items) == 1
    assert items[0].quantity == 2
    assert subtotal_minor(items) == variant.price_minor * 2

    set_quantity(db, cart, variant.id, 3, setting)
    items = cart_items(db, cart.id)
    assert items[0].quantity == 3
