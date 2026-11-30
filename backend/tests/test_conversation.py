from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.ai.providers.mock import OfflineProvider
from backend.app.catalog.service import get_business
from backend.app.config import get_settings
from backend.app.conversations.agent import OrderingAgent
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer, missing_registration_fields
from backend.app.orders.service import latest_order


def test_conversation_creates_confirmed_order(db: Session) -> None:
    settings = get_settings()
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id="conv-user", bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    agent = OrderingAgent(db, OfflineProvider(), settings)

    def say(text: str) -> str:
        return agent.handle(conversation, text).text

    assert "Frosty Scoops" in say("hi") or "assistant" in say("hi").lower()
    say("I want two Belgian Chocolate 500 ml and one Mango Sorbet 500 ml")
    assert missing_registration_fields(customer) == ["name"]
    say("My name is Asha Rao")
    say("delivery")
    say("Asha Rao, 12 Lake Road, Indiranagar, Bengaluru, 560038")
    say("yes, confirm address")
    summary = say("checkout")
    token = (conversation.workflow_data or {}).get("checkout_token")
    assert token
    assert "CONFIRM" in summary
    confirm_text = say(f"confirm {token[:8]}")
    assert "confirmed" in confirm_text.lower()
    order = latest_order(db, customer)
    assert order is not None
    assert order.status == "CONFIRMED"
