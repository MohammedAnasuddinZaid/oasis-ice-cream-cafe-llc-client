"""Deterministic, offline intent/slot extraction.

This is the safe default: no network, no paid key, no invented facts. The same
decision shape is produced by a live provider and validated by the orchestrator.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from backend.app.ai.provider import AgentDecision
from backend.app.conversations.service import COLLECTING_ADDRESS, REGISTRATION

_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "a": 1,
    "an": 1,
}
_GENERIC_WORDS = {
    "ice",
    "cream",
    "classic",
    "delight",
    "scoops",
    "sorbet",
    "tub",
    "serving",
    "pack",
    "family",
}
_STOPWORDS = {
    "i",
    "want",
    "would",
    "like",
    "the",
    "a",
    "an",
    "some",
    "please",
    "get",
    "me",
    "have",
    "do",
    "you",
    "is",
    "are",
    "it",
    "and",
    "with",
    "of",
    "to",
    "for",
    "can",
    "could",
    "how",
    "much",
    "what",
    "about",
    "my",
    "order",
    "add",
    "change",
    "actually",
    "from",
    "this",
    "that",
}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _tokens(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", _normalize(text)) if t not in _STOPWORDS and len(t) > 1
    }


def match_product(text: str, product_names: list[str]) -> str | None:
    """Match a customer phrase to a real catalogue name (returns the exact name)."""
    normalized = _normalize(text)
    best: tuple[float, str] | None = None
    for name in product_names:
        name_norm = _normalize(name)
        # Prefer a literal product-name mention; this avoids inventing a product
        # from fuzzy similarity between short greetings and long names.
        if len(name_norm) >= 4 and name_norm in normalized:
            return name
        aliases = {w for w in name_norm.split() if w not in _GENERIC_WORDS and len(w) > 4}
        aliases.add(name_norm)
        if any(alias and alias in normalized for alias in aliases):
            return name
        tokens = _tokens(name)
        if not tokens:
            continue
        score = SequenceMatcher(
            None, " ".join(sorted(_tokens(text))), " ".join(sorted(tokens))
        ).ratio()
        if score >= 0.6 and (best is None or score > best[0]):
            best = (score, name)
    return best[1] if best else None


def _quantity(text: str) -> int:
    match = re.search(
        r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b", _normalize(text)
    )
    if not match:
        return 1
    raw = match.group(1)
    return int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw, 1)


def _variant_hint(text: str) -> str | None:
    norm = _normalize(text)
    for needle, hint in (
        ("family", "family"),
        ("1 litre", "1 litre"),
        ("one litre", "1 litre"),
        ("litre", "litre"),
        ("500", "500 ml"),
        ("half", "500 ml"),
        ("single", "single"),
    ):
        if needle in norm:
            return hint
    return None


def _add_decision(text: str, product_names: list[str]) -> AgentDecision | None:
    norm = _normalize(text)
    segments = [s for s in re.split(r"\band\b|,|;", norm) if s.strip()]
    selections: list[dict] = []
    for segment in segments:
        name = match_product(segment, product_names)
        if not name:
            continue
        selections.append(
            {"query": name, "quantity": _quantity(segment), "variant_hint": _variant_hint(segment)}
        )
    if not selections:
        return None
    if re.search(r"\b(change|instead|swap)\b", norm) and len(selections) >= 2:
        return AgentDecision(
            tool="change_cart_item",
            arguments={
                "from_query": selections[0]["query"],
                "to_query": selections[1]["query"],
                "quantity": selections[1]["quantity"],
            },
            confidence=0.8,
        )
    return AgentDecision(tool="add_to_cart", arguments={"items": selections[:5]}, confidence=0.85)


def rule_decide(text: str, state: str, product_names: list[str] | None = None) -> AgentDecision:
    """Map ordinary language to a single bounded tool request."""
    norm = _normalize(text)
    names = product_names or []
    if not norm:
        return AgentDecision(tool="help", arguments={}, confidence=0.5)

    if re.search(r"\b(human|person|agent|staff|someone|representative)\b", norm):
        return AgentDecision(
            tool="request_human_handoff", arguments={"reason": text[:300]}, confidence=0.9
        )
    if re.search(r"\b(cancel|start over|reset|forget it|never mind|clear cart)\b", norm):
        return AgentDecision(tool="clear_cart", arguments={}, confidence=0.9)
    if re.search(
        r"\b(order number|order id|track|order status|where is my order|status of my order)\b", norm
    ) or re.search(r"\bfs-\d{8}-", norm):
        match = re.search(r"fs-\d{8}-[a-z0-9]+", norm)
        return AgentDecision(
            tool="get_order_status",
            arguments={"order_number": match.group(0) if match else None},
            confidence=0.9,
        )

    # An address confirmation is not an order confirmation.
    address_confirmation = re.search(
        r"\b(confirm address|address confirmed|confirm the address|that(?:'s| is) (?:correct|right|ok))\b",
        norm,
    )
    if address_confirmation or re.search(r"\byes[, ]+confirm address\b", norm) or (
        state == COLLECTING_ADDRESS and re.search(r"^(yes|correct|ok|okay|y)$", norm)
    ):
        return AgentDecision(
            tool="save_delivery_address", arguments={"text": "confirm address"}, confidence=0.9
        )

    if re.search(r"\b(confirm|place the order|place order|go ahead|finalize|place it)\b", norm):
        # Only an explicit code after the word "confirm" counts. Without a code,
        # the agent uses the checkout bound to this conversation.
        token_match = re.search(r"\bconfirm(?: order)?\s+([a-z0-9_-]{6,})", norm)
        return AgentDecision(
            tool="confirm_order",
            arguments={"token": token_match.group(1) if token_match else ""},
            confidence=0.9,
        )

    if state == COLLECTING_ADDRESS or re.search(
        r"\b(address|deliver to|my house|street|locality|pin ?code)\b", norm
    ):
        return AgentDecision(
            tool="save_delivery_address", arguments={"text": text[:500]}, confidence=0.85
        )
    if re.search(
        r"\b(pick ?up|collect from|store pickup|delivery|deliver to home|home delivery)\b", norm
    ):
        method = "pickup" if re.search(r"pick ?up|collect from", norm) else "delivery"
        return AgentDecision(
            tool="set_delivery_method", arguments={"method": method}, confidence=0.9
        )
    if (
        re.search(r"\b(hi|hello|hey|good morning|good evening|start|help)\b", norm)
        and len(_tokens(text)) <= 2
    ):
        return AgentDecision(tool="help", arguments={}, confidence=0.9)
    if state == REGISTRATION or re.search(
        r"\b(register|my name is|call me|email is|e-mail is|phone number is)\b", norm
    ):
        fields: dict[str, Any] = {}
        email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+\b", text)
        if email_match:
            fields["email"] = email_match.group(0)
        name_match = re.search(r"(?:my name is|call me|i am|i'm)\s+(.+)", norm)
        if name_match:
            fields["name"] = name_match.group(1)[:150]
        phone_match = re.search(
            r"(?:phone|mobile|contact)(?: number)?(?: is|:)?\s*([\d+][\d\s-]{6,})", norm
        )
        if phone_match:
            fields["phone"] = phone_match.group(1)
        if re.search(r"\b(agree|consent|yes,? (?:you can|i agree))\b", norm):
            fields["consent"] = True
        return AgentDecision(tool="update_registration", arguments=fields, confidence=0.8)

    action = bool(
        re.search(
            r"\b(want|need|add|order|get me|i'll take|ill take|give me|actually|instead|change)\b",
            norm,
        )
    )
    specific_product = match_product(text, names)
    if action:
        decision = _add_decision(text, names)
        if decision:
            return decision
    if specific_product:
        return AgentDecision(
            tool="get_product_details", arguments={"query": specific_product}, confidence=0.85
        )
    if re.search(
        r"\b(flavou?rs?|products?|menu|do you have|sell|available|ingredients|allergen)\b", norm
    ):
        return AgentDecision(
            tool="search_products"
            if not re.search(r"ingredient|allergen", norm)
            else "get_product_details",
            arguments={
                "query": ""
                if re.search(r"flavou?rs?|menu|products?|do you have|sell|available", norm)
                else text[:200],
                "limit": 10,
            },
            confidence=0.8,
        )
    if re.search(r"\b(cart|basket|summary|how much|total|checkout|order preview)\b", norm):
        tool = (
            "prepare_checkout" if re.search(r"checkout|summary|order preview", norm) else "get_cart"
        )
        return AgentDecision(tool=tool, arguments={}, confidence=0.85)
    return AgentDecision(
        tool="get_company_info", arguments={"question": text[:1000]}, confidence=0.6
    )
