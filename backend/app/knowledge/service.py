"""Deterministic FAQ retrieval and configured company facts.

Used as a grounded fallback and by admin/agent flows. Retrieval quality is
augmented elsewhere by CAG/RAG; this module stays local and deterministic.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import format_money
from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.customer import FAQ

_STOPWORDS = {
    "the", "a", "an", "is", "are", "do", "you", "your", "what", "how", "where", "when",
    "i", "we", "can", "could", "would", "please", "tell", "me", "about", "for", "of", "and", "to", "it", "s",
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if token not in _STOPWORDS and len(token) > 1
    }


def search_faq(
    db: Session, business_id: str, question: str, *, threshold: float = 0.45
) -> str | None:
    tokens = _tokens(question)
    if not tokens:
        return None
    best: tuple[float, str] | None = None
    for faq in db.scalars(
        select(FAQ).where(FAQ.business_id == business_id, FAQ.active.is_(True))
    ).all():
        hay = f"{faq.question} {faq.keywords}"
        ratio = fuzz.token_set_ratio(question, hay) / 100.0
        overlap = len(tokens & _tokens(hay)) / max(1, len(tokens))
        score = max(ratio, overlap * 0.9 + ratio * 0.2)
        if best is None or score > best[0]:
            best = (score, faq.answer)
    return best[1] if best and best[0] >= threshold else None


def company_answer(business: Business, setting: BusinessSetting, question: str) -> str | None:
    """Answer only from configured fields. Never invent missing facts."""
    q = question.lower()
    lines: list[str] = []

    # Identity / about the assistant and shop
    if any(
        phrase in q
        for phrase in (
            "who are you",
            "who r u",
            "who ru",
            "what are you",
            "your name",
            "what is this",
            "what's this",
            "whats this",
            "about you",
            "about this shop",
            "about this store",
            "tell me about yourself",
        )
    ) or re.search(r"\bwho\b.*\b(you|u|bot|assistant)\b", q):
        desc = f" {business.description}" if business.description else ""
        lines.append(
            f"I'm the virtual assistant for {business.name}.{desc} "
            "I can help you browse flavours, check prices, answer shop questions, "
            "and place an order when you're ready."
        )

    if any(
        phrase in q
        for phrase in ("are you ok", "are you okay", "how are you", "how r u", "how's it going", "how are u")
    ) or re.search(r"\bhow\s+(are|r)\s+(you|u)\b", q):
        lines.append(
            f"I'm doing great, thanks for asking! I'm here to help with {business.name} - "
            "flavours, prices, orders, or shop questions."
        )

    if any(word in q for word in ("open", "hours", "timing", "close", "closing")) and any(
        word in q for word in ("open", "hours", "timing", "close", "closing", "today", "tomorrow", "when")
    ):
        hours = business.business_hours or {}
        if hours:
            lines.append(
                "Our hours: " + ", ".join(f"{day}: {value}" for day, value in hours.items())
            )
    if "where" in q or "location" in q or "address" in q:
        if business.address:
            lines.append(f"We are at {business.address}.")
    if any(word in q for word in ("minimum", "min order")):
        lines.append(
            f"The minimum order is {format_money(setting.minimum_order_minor, setting.currency)}."
        )
    if "deliver" in q:
        zones = ", ".join(
            str(z.get("name")) for z in setting.delivery_zones if z.get("enabled", True)
        )
        if zones:
            lines.append(f"We deliver to: {zones}.")
        if setting.announcements:
            lines.append(setting.announcements)
    if any(word in q for word in ("payment", "pay", "cash")) and setting.payment_methods:
        lines.append("Payment options: " + ", ".join(setting.payment_methods) + ".")
    if any(word in q for word in ("cancel", "refund")):
        if setting.cancellation_policy:
            lines.append("Cancellation: " + setting.cancellation_policy)
        if setting.refund_policy:
            lines.append("Refund: " + setting.refund_policy)
    if any(word in q for word in ("contact", "speak", "human", "staff", "phone", "email")):
        contact = [value for value in (business.contact_phone, business.contact_email) if value]
        if contact:
            lines.append("You can reach us at " + " / ".join(contact) + ".")
        if setting.support_instructions:
            lines.append(setting.support_instructions)
    return "\n".join(lines) if lines else None
