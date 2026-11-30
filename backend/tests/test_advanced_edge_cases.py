from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.ai.cag import shop_knowledge_cache
from backend.app.ai.providers.mock import OfflineProvider
from backend.app.cart.service import cart_items, get_active_cart
from backend.app.catalog.service import get_business, get_business_settings
from backend.app.config import get_settings
from backend.app.conversations.agent import OrderingAgent
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer, missing_registration_fields
from backend.app.knowledge.gaps import list_gaps


def _agent(db: Session, wa_id: str):
    settings = get_settings()
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id=wa_id, bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    agent = OrderingAgent(db, OfflineProvider(), settings)
    return agent, conversation, customer, business


def test_quantity_parser_does_not_treat_size_as_quantity(db: Session) -> None:
    agent, conv, customer, _biz = _agent(db, "qty-edge-user")
    agent.handle(conv, "I want one Belgian Chocolate 500 ml")
    if missing_registration_fields(customer):
        agent.handle(conv, "My name is Asha Rao")
    cart = get_active_cart(db, customer.id, (get_business(db)).id, create=False)
    assert cart is not None
    items = cart_items(db, cart.id)
    assert len(items) == 1
    assert items[0].quantity == 1


def test_handoff_can_be_cancelled(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "handoff-cancel-user")
    agent.handle(conv, "I want to speak to a person")
    assert conv.handoff_status == "PENDING"
    reply = agent.handle(conv, "cancel").text.lower()
    assert "cancelled the handoff" in reply or "back with me" in reply
    assert conv.handoff_status == "RESOLVED"


def test_ordering_pause_blocks_cart_adds(db: Session) -> None:
    agent, conv, _customer, biz = _agent(db, "pause-user")
    setting = get_business_settings(db, biz.id)
    setting.accepting_orders = False
    setting.pause_message = "We are closed for the day."
    db.commit()
    shop_knowledge_cache.invalidate(biz.id)
    reply = agent.handle(conv, "I want one Vanilla ice cream").text
    assert "closed for the day" in reply


def test_reorder_last_order_adds_items(db: Session) -> None:
    agent, conv, customer, biz = _agent(db, "reorder-user")
    agent.handle(conv, "I want one Vanilla ice cream 500 ml")
    if missing_registration_fields(customer):
        agent.handle(conv, "My name is Asha Rao")
    agent.handle(conv, "pickup")
    checkout_reply = agent.handle(conv, "checkout").text
    assert "CONFIRM" in checkout_reply
    token = (conv.workflow_data or {}).get("checkout_token")
    assert token
    agent.handle(conv, f"confirm {token[:8]}")
    # cart should be cleared after confirmation
    cart = get_active_cart(db, customer.id, biz.id, create=False)
    assert cart is None or not cart_items(db, cart.id)
    reply = agent.handle(conv, "reorder last order").text.lower()
    assert "repeating" in reply or "added" in reply
    cart = get_active_cart(db, customer.id, biz.id, create=False)
    assert cart is not None
    assert len(cart_items(db, cart.id)) >= 1


def test_knowledge_gap_is_recorded(db: Session) -> None:
    agent, conv, _customer, biz = _agent(db, "gap-user")
    agent.handle(conv, "What is your secret family recipe for moon rocks?")
    gaps = list_gaps(db, biz.id, include_resolved=False, limit=20)
    assert any("moon rocks" in (gap.question or "").lower() for gap in gaps)


def test_saved_address_reuse(db: Session) -> None:
    agent, conv, customer, biz = _agent(db, "address-reuse-user")
    agent.handle(conv, "I want one Vanilla ice cream 500 ml")
    if missing_registration_fields(customer):
        agent.handle(conv, "My name is Asha Rao")
    agent.handle(conv, "delivery")
    agent.handle(conv, "Asha Rao, 12 Lake Road, Indiranagar, Bengaluru, 560038")
    agent.handle(conv, "yes, confirm address")
    # start a fresh conversation for the same customer and reuse saved address
    conv2 = get_or_create_conversation(db, customer.id, biz.id)
    # force a new conversation row by using a different wa? reuse same is okay; saved address exists
    agent.handle(conv2, "I want one Vanilla ice cream")
    agent.handle(conv2, "delivery")
    reply = agent.handle(conv2, "use my saved address").text.lower()
    assert "saved delivery address" in reply or "using your saved" in reply
