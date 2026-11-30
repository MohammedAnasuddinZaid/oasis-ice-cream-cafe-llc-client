from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.cart.service import add_item, get_active_cart
from backend.app.catalog.service import get_business, get_business_settings, list_products, list_variants
from backend.app.customers.service import get_or_create_customer
from backend.app.orders.service import confirm_order, prepare_checkout


def _checkout(db: Session):
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    customer, _ = get_or_create_customer(db, business.id, wa_id="order-user", bsuid=None)
    cart = get_active_cart(db, customer.id, business.id)
    assert cart is not None
    product = list_products(db, business.id)[0]
    variant = list_variants(db, product.id, business.id)[0]
    add_item(db, cart, variant.id, 1, setting)
    checkout = prepare_checkout(
        db,
        customer=customer,
        cart=cart,
        setting=setting,
        method="pickup",
        address={},
        payment_method="Pay at pickup",
    )
    return customer, checkout


def test_order_confirmation_is_idempotent(db: Session) -> None:
    customer, checkout = _checkout(db)
    first = confirm_order(db, customer=customer, confirmation_token=checkout.confirmation_token)
    second = confirm_order(db, customer=customer, confirmation_token=checkout.confirmation_token)
    assert first.id == second.id
    assert first.order_number == second.order_number
