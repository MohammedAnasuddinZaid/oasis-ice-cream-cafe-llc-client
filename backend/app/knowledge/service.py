"""Small, deterministic FAQ retrieval and configured company facts."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import format_money
from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.customer import FAQ

_STOPWORDS = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "do",
    "you",
    "your",
    "what",
    "how",
    "where",
    "when",
    "i",
    "we",
    "can",
    "could",
    "would",
    "please",
    "tell",
    "me",
    "about",
    "for",
    "of",
    "and",
    "to",
    "it",
    "s",
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if token not in _STOPWORDS and len(token) > 1
    }


def _score(question: str, keywords: str, answer: str, query_tokens: set[str]) -> float:
    haystack = _tokens(question) | _tokens(keywords)
    if not haystack:
        return 0.0
    overlap = len(query_tokens & haystack) / max(1, len(query_tokens))
    ratio = SequenceMatcher(
        None, " ".join(sorted(query_tokens)), " ".join(sorted(haystack))
    ).ratio()
    answer_bonus = 0.1 * len(query_tokens & _tokens(answer)) / max(1, len(query_tokens))
    return overlap + 0.35 * ratio + answer_bonus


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
        score = _score(faq.question, faq.keywords, faq.answer, tokens)
        if best is None or score > best[0]:
            best = (score, faq.answer)
    return best[1] if best and best[0] >= threshold else None


def company_answer(business: Business, setting: BusinessSetting, question: str) -> str | None:
    """Answer only from configured fields. Never invent missing facts."""
    q = question.lower()
    lines: list[str] = []
    if any(word in q for word in ("open", "hours", "time", "closed")):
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
