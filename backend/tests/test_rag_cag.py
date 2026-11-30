from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.ai.cag import shop_knowledge_cache
from backend.app.ai.providers.mock import OfflineProvider
from backend.app.catalog.service import get_business
from backend.app.config import get_settings
from backend.app.conversations.agent import OrderingAgent
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer
from backend.app.db.models.catalog import Product


def _agent(db: Session, wa_id: str = "rag-user"):
    settings = get_settings()
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id=wa_id, bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    agent = OrderingAgent(db, OfflineProvider(), settings)
    return agent, conversation, customer, business


def test_typo_product_lookup_and_price(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "typo-user")
    reply = agent.handle(conv, "how much is vinila icream").text.lower()
    assert "vanilla" in reply
    assert "₹" in reply or "inr" in reply or "99" in reply


def test_follow_up_add_to_cart_after_product_discussion(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "followup-user")
    r1 = agent.handle(conv, "Tell me about Vanilla ice cream").text.lower()
    assert "vanilla" in r1
    r2 = agent.handle(conv, "add it to cart").text.lower()
    # should ask for size/clarification or add if single variant; must not say empty cart
    assert "empty cart" not in r2
    assert "vanilla" in r2 or "which size" in r2 or "name" in r2 or "added" in r2
    # answer size follow-up (may require registration first in strict flow)
    r3 = agent.handle(conv, "500 ml").text.lower()
    if "name" in r3:
        r3 = agent.handle(conv, "My name is Asha Rao").text.lower()
    assert "added" in r3 or "vanilla" in r3


def test_how_to_order_follow_up(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "how-user")
    agent.handle(conv, "Tell me about Vanilla ice cream")
    reply = agent.handle(conv, "how do u do it").text.lower()
    assert ("order" in reply) or ("cart" in reply) or ("checkout" in reply)
    assert "confirm" in reply or "checkout" in reply or "cart" in reply


def test_grounded_faq_delivery(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "faq-user")
    reply = agent.handle(conv, "Do you deliver to Koramangala?").text.lower()
    assert "koramangala" in reply or "deliver" in reply


def test_cag_cache_invalidates_on_product_update(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    shop_knowledge_cache.get(db, business.id)
    product = db.query(Product).filter(Product.business_id == business.id).first()
    assert product is not None
    old_name = product.name
    product.name = old_name + " X"
    db.commit()
    # without invalidation cache should still be old
    snap_cached = shop_knowledge_cache.get(db, business.id)
    assert old_name in snap_cached.catalog_text
    shop_knowledge_cache.invalidate(business.id)
    snap2 = shop_knowledge_cache.get(db, business.id)
    assert (old_name + " X") in snap2.catalog_text
    # cleanup
    product.name = old_name
    db.commit()
    shop_knowledge_cache.invalidate(business.id)


def test_ambiguous_product_asks_clarification(db: Session) -> None:
    agent, conv, _customer, _biz = _agent(db, "ambig-user")
    # "ice cream" is generic; should not blindly add random item
    reply = agent.handle(conv, "add the ice creem to cart").text.lower()
    assert "which" in reply or "flavour" in reply or "menu" in reply or "vanilla" in reply or "chocolate" in reply
    assert "confirmed your order" not in reply

def test_buzzword_alias_resolves(db: Session) -> None:
    from backend.app.ai.cag import shop_knowledge_cache
    from backend.app.db.models.customer import BuzzwordAlias
    agent, conv, _customer, biz = _agent(db, "buzz-user")
    db.add(
        BuzzwordAlias(
            business_id=biz.id,
            trigger_phrase="choco",
            canonical_term="Belgian Chocolate",
            target_type="product",
            active=True,
        )
    )
    db.commit()
    shop_knowledge_cache.invalidate(biz.id)
    reply = agent.handle(conv, "do u have choco?").text.lower()
    assert "belgian chocolate" in reply


def test_persona_bot_name_used(db: Session) -> None:
    from backend.app.ai.cag import shop_knowledge_cache
    from backend.app.catalog.service import get_business_settings
    agent, conv, _customer, biz = _agent(db, "persona-user")
    setting = get_business_settings(db, biz.id)
    setting.bot_name = "ScoopBot"
    db.commit()
    shop_knowledge_cache.invalidate(biz.id)
    # rebuild agent to pick up setting
    agent2, conv2, _, _ = _agent(db, "persona-user2")
    # directly set same business setting already committed
    reply = agent2.handle(conv2, "hi").text
    assert "ScoopBot" in reply
