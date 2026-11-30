"""Deterministic, offline intent/slot extraction with fuzzy matching and context.

Safe default: no network, no paid key, no invented facts. The same decision shape
can be produced by a live provider and validated by the orchestrator.
"""

from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

from backend.app.ai.provider import AgentDecision
from backend.app.ai.rag import normalize_text
from backend.app.conversations.service import COLLECTING_ADDRESS, REGISTRATION

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "a": 1, "an": 1,
}
_GENERIC_WORDS = {"ice", "cream", "classic", "delight", "scoops", "sorbet", "tub", "serving", "pack", "family"}
_STOPWORDS = {
    "i","want","would","like","the","a","an","some","please","get","me","have","do","you","is","are","it","and",
    "with","of","to","for","can","could","how","much","what","about","my","order","add","change","actually","from",
    "this","that","book","buy","give","need","make",
}


def _normalize(text: str) -> str:
    return normalize_text(text)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", _normalize(text)) if t not in _STOPWORDS and len(t) > 1}


def match_product(text: str, product_names: list[str]) -> str | None:
    """Match a customer phrase to a real catalogue name (returns the exact name)."""
    normalized = _normalize(text)
    if not normalized or not product_names:
        return None
    # literal / alias
    for name in product_names:
        name_norm = _normalize(name)
        if len(name_norm) >= 4 and name_norm in normalized:
            return name
        aliases = {w for w in name_norm.split() if w not in _GENERIC_WORDS and len(w) > 3}
        if any(alias in normalized for alias in aliases):
            return name
    # fuzzy + phonetic
    try:
        from metaphone import doublemetaphone
    except Exception:
        doublemetaphone = None  # type: ignore

    def _pkeys(s: str) -> set[str]:
        if doublemetaphone is None:
            return set()
        keys: set[str] = set()
        for tok in re.findall(r"[a-z0-9]+", s):
            if tok in _GENERIC_WORDS or len(tok) <= 2:
                continue
            k1, k2 = doublemetaphone(tok)
            if k1:
                keys.add(k1)
            if k2:
                keys.add(k2)
        return keys

    norm_keys = _pkeys(normalized)
    best: tuple[float, str] | None = None
    for name in product_names:
        name_norm = _normalize(name)
        score = max(
            fuzz.WRatio(normalized, name_norm),
            fuzz.token_set_ratio(normalized, name_norm),
            fuzz.partial_ratio(normalized, name_norm),
        ) / 100.0
        # phonetic boost only when lexical signal is already moderate; prevents
        # generic overlaps like "cream/creem" from selecting wrong product.
        if norm_keys:
            name_keys = _pkeys(name_norm)
            overlap = len(norm_keys & name_keys)
            if overlap and score >= 0.55:
                score = max(score, 0.74 + min(0.16, overlap * 0.05))
        if score >= 0.72 and (best is None or score > best[0]):
            best = (score, name)
    return best[1] if best else None


def extract_quantity(text: str) -> int:
    norm = _normalize(text)
    m = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b", norm)
    if not m:
        return 1
    raw = m.group(1)
    return int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw, 1)


def extract_variant_hint(text: str) -> str | None:
    norm = _normalize(text)
    for needle, hint in (
        ("family", "family"),
        ("1 5 litre", "family"),
        ("1 litre", "1 litre"),
        ("one litre", "1 litre"),
        ("1l", "1 litre"),
        ("litre", "litre"),
        ("500", "500 ml"),
        ("half", "500 ml"),
        ("single", "single"),
        ("scoop", "single"),
        ("100 ml", "single"),
    ):
        if needle in norm:
            return hint
    return None


_quantity = extract_quantity
_variant_hint = extract_variant_hint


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


def rule_decide(
    text: str,
    state: str,
    product_names: list[str] | None = None,
    *,
    context: dict[str, Any] | None = None,
) -> AgentDecision:
    """Map ordinary language to a single bounded tool request."""
    norm = _normalize(text)
    names = product_names or []
    ctx = context or {}
    last_product = (ctx.get("last_product_name") or "").strip()
    pending = ctx.get("pending_clarification") or ""

    # Small-talk / identity - route to company info, not FAQ dump
    if re.search(r"\bhow\s+(are|r)\s+(you|u)\b", norm) or norm in {"how are you", "how r u", "how are u"}:
        return AgentDecision(tool="get_company_info", arguments={"question": text}, confidence=0.95)
    if re.search(r"\b(who are you|who r u|who ru|what are you|your name)\b", norm):
        return AgentDecision(tool="get_company_info", arguments={"question": text}, confidence=0.95)

    if not norm:
        return AgentDecision(tool="help", arguments={}, confidence=0.5)

    # explicit confirm token always wins
    token_match = re.search(r"\bconfirm(?: order)?\s+([a-z0-9_-]{6,})", norm)
    if token_match:
        return AgentDecision(tool="confirm_order", arguments={"token": token_match.group(1)}, confidence=0.99)

    if re.search(r"\b(human|person|agent|staff|someone|representative)\b", norm):
        return AgentDecision(
            tool="request_human_handoff", arguments={"reason": text[:300]}, confidence=0.9
        )
    if re.search(r"\b(cancel|start over|reset|forget it|never mind|clear cart)\b", norm):
        return AgentDecision(tool="clear_cart", arguments={}, confidence=0.9)
    if re.search(
        r"\b(order number|order id|track|order status|where is my order|status of my order)\b",
        norm,
    ) or re.search(r"\bfs-\d{8}-", norm):
        match = re.search(r"fs-\d{8}-[a-z0-9]+", norm)
        return AgentDecision(
            tool="get_order_status",
            arguments={"order_number": match.group(0) if match else None},
            confidence=0.9,
        )

    # Follow-up resolution using conversation context
    yes_like = bool(
        re.search(r"^(yes|ya|yeah|yep|sure|ok|okay|please do|go ahead|do it|y)\b", norm)
    )
    how_like = bool(
        re.search(r"^(how|how do (you|u|i)|how to|what next|what do i do)\b", norm)
    ) or norm in {"how", "how?"}
    if pending == "awaiting_variant" and last_product:
        # If user names a different product, don't treat as variant answer for last product.
        specific_now = match_product(text, names)
        if specific_now and _normalize(specific_now) != _normalize(last_product):
            pass
        else:
            hint = extract_variant_hint(text)
            if hint or re.search(r"\b\d+\b", norm):
                return AgentDecision(
                    tool="add_to_cart",
                    arguments={
                        "items": [
                            {
                                "query": last_product,
                                "quantity": extract_quantity(text),
                                "variant_hint": hint,
                            }
                        ]
                    },
                    confidence=0.92,
                    source="rules-context",
                )
            if how_like:
                return AgentDecision(
                    tool="get_company_info",
                    arguments={"question": f"How do I order {last_product}?"},
                    confidence=0.8,
                    source="rules-context",
                )
            if yes_like:
                return AgentDecision(
                    tool="get_product_details",
                    arguments={"query": last_product},
                    confidence=0.85,
                    source="rules-context",
                )
    # pending name handled in registration block below (extracts name)
    if pending == "awaiting_add_confirmation" and yes_like and last_product:
        return AgentDecision(
            tool="add_to_cart",
            arguments={
                "items": [
                    {
                        "query": last_product,
                        "quantity": 1,
                        "variant_hint": extract_variant_hint(text),
                    }
                ]
            },
            confidence=0.9,
            source="rules-context",
        )
    if pending == "awaiting_address_confirmation" and yes_like:
        return AgentDecision(tool="save_delivery_address", arguments={"text": "confirm address"}, confidence=0.95)

    # Address confirmation not order confirmation
    address_confirmation = re.search(
        r"\b(confirm address|address confirmed|confirm the address|that(?:'s| is) (?:correct|right|ok))\b",
        norm,
    )
    if (
        address_confirmation
        or re.search(r"\byes[, ]+confirm address\b", norm)
        or (state == COLLECTING_ADDRESS and yes_like)
        or (pending == "awaiting_address_confirmation" and yes_like)
    ):
        return AgentDecision(tool="save_delivery_address", arguments={"text": "confirm address"}, confidence=0.95)

    # Add-to-cart follow-up like "add it to cart" / "add the ice cream to cart"
    add_intent = bool(
        re.search(r"\b(add|put|include|i'll take|ill take|give me|want|need|book)\b", norm)
        and re.search(r"\b(cart|it|that|this|one|them|ice ?cream|scoop|tub)\b", norm)
    )
    if add_intent:
        decision = _add_decision(text, names)
        if decision:
            return decision
        if last_product:
            return AgentDecision(
                tool="add_to_cart",
                arguments={
                    "items": [
                        {
                            "query": last_product,
                            "quantity": extract_quantity(text),
                            "variant_hint": extract_variant_hint(text),
                        }
                    ]
                },
                confidence=0.86,
                source="rules-context",
            )
        # no product resolved: let agent ask clarifying question instead of empty-cart
        return AgentDecision(tool="search_products", arguments={"query": "", "limit": 6}, confidence=0.6)

    is_question = bool(re.search(r"\?|^(do you|can you|is there|what|when|where|how)\b", norm))
    address_like = bool(
        re.search(
            r"\b(address|deliver to|my house|street|locality|pin ?code|pincode|road|rd|lane|ln|"
            r"avenue|ave|floor|apt|apartment)\b",
            norm,
        )
        or re.search(r"\b\d{5,6}\b", norm)
    )
    if state == COLLECTING_ADDRESS or address_like:
        # don't hijack simple delivery answer or delivery policy questions
        if not re.fullmatch(r"(delivery|home delivery)", norm) and not (
            is_question and "deliver" in norm and not re.search(r"\b\d+\b", norm)
        ):
            if state == COLLECTING_ADDRESS or not is_question:
                return AgentDecision(
                    tool="save_delivery_address", arguments={"text": text[:500]}, confidence=0.85
                )

    if re.search(r"\b(pick ?up|collect from|store pickup|delivery|deliver to home|home delivery)\b", norm):
        method = "pickup" if re.search(r"pick ?up|collect from", norm) else "delivery"
        return AgentDecision(tool="set_delivery_method", arguments={"method": method}, confidence=0.9)

    if re.search(r"\b(hi|hello|hey|good morning|good evening|start)\b", norm) and len(_tokens(text)) <= 2:
        return AgentDecision(tool="help", arguments={}, confidence=0.9)
    if (
        re.search(r"\b(help|assist|support)\b", norm)
        and len(_tokens(text)) <= 4
        and not re.search(
            r"\b(order|cart|checkout|deliver|pickup|address|flavou?r|choco|vanilla|mango|strawberry|price)\b",
            norm,
        )
    ):
        return AgentDecision(tool="help", arguments={}, confidence=0.85)

    if state == REGISTRATION or re.search(
        r"\b(register|my name is|call me|email is|e-mail is|phone number is)\b", norm
    ):
        fields: dict[str, Any] = {}
        email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+\b", text)
        if email_match:
            fields["email"] = email_match.group(0)
        name_match = re.search(r"(?:my name is|call me|i am|i m)\s+(.+)", norm)
        if name_match:
            fields["name"] = name_match.group(1).strip(" .,!")[:150]
        elif state == REGISTRATION and pending in {"", "awaiting_name"}:
            # Accept a short plain name reply; avoid swallowing commands/addresses.
            if not re.search(
                r"\b(delivery|pickup|pick up|address|street|road|lane|city|pin|checkout|cart|menu|"
                r"flavou?r|yes|no|confirm|cancel)\b",
                norm,
            ):
                if 1 <= len(norm.split()) <= 5 and not email_match and not re.search(r"\d", norm):
                    fields["name"] = text.strip(" .,!")[:150]
        phone_match = re.search(r"(?:phone|mobile|contact)(?: number)?(?: is|:)?\s*([\d+][\d\s-]{6,})", norm)
        if phone_match:
            fields["phone"] = phone_match.group(1)
        if re.search(r"\b(agree|consent|yes,? (?:you can|i agree))\b", norm):
            fields["consent"] = True
        # In registration, default to registration unless clearly a non-registration command.
        if state == REGISTRATION or fields or pending == "awaiting_name":
            return AgentDecision(tool="update_registration", arguments=fields, confidence=0.8)

    action = bool(
        re.search(
            r"\b(want|need|add|order|get me|i'll take|ill take|give me|actually|instead|change|buy)\b",
            norm,
        )
    )
    specific_product = match_product(text, names)
    if action:
        decision = _add_decision(text, names)
        if decision:
            return decision
        if last_product and yes_like:
            return AgentDecision(
                tool="add_to_cart",
                arguments={
                    "items": [
                        {
                            "query": last_product,
                            "quantity": 1,
                            "variant_hint": extract_variant_hint(text),
                        }
                    ]
                },
                confidence=0.8,
                source="rules-context",
            )
    wants_other = bool(re.search(r"\b(other|another|different|else|any other|something else)\b", norm))
    if specific_product:
        if wants_other:
            return AgentDecision(
                tool="search_products",
                arguments={"query": text[:120], "limit": 10},
                confidence=0.86,
                source="rules-context",
            )
        if action:
            return AgentDecision(
                tool="add_to_cart",
                arguments={
                    "items": [
                        {
                            "query": specific_product,
                            "quantity": extract_quantity(text),
                            "variant_hint": extract_variant_hint(text),
                        }
                    ]
                },
                confidence=0.9,
                source="rules-context",
            )
        # "how much..." should return product details/prices
        return AgentDecision(tool="get_product_details", arguments={"query": specific_product}, confidence=0.88)

    if re.search(r"\b(flavou?rs?|products?|menu|catalog|do you have|sell|available|ingredients|allergen)\b", norm):
        return AgentDecision(
            tool="search_products" if not re.search(r"ingredient|allergen", norm) else "get_product_details",
            arguments={
                "query": ""
                if re.search(r"flavou?rs?|menu|catalog|products?|do you have|sell|available", norm)
                else text[:200],
                "limit": 10,
            },
            confidence=0.8,
        )
    if re.search(r"\b(cart|basket|summary|checkout|order preview)\b", norm):
        tool = "prepare_checkout" if re.search(r"checkout|summary|order preview", norm) else "get_cart"
        return AgentDecision(tool=tool, arguments={}, confidence=0.85)
    if re.search(r"\b(total|how much is my cart|cart total)\b", norm):
        return AgentDecision(tool="get_cart", arguments={}, confidence=0.8)
    # generic "how much is..." fallback to product details/search
    if re.search(r"\b(how much|price|cost)\b", norm):
        if last_product:
            return AgentDecision(
                tool="get_product_details",
                arguments={"query": last_product},
                confidence=0.75,
                source="rules-context",
            )
        return AgentDecision(tool="search_products", arguments={"query": text[:120], "limit": 5}, confidence=0.55)

    # follow-up "how do u do it" / "ya do it" with pending clarification
    if yes_like and pending == "awaiting_add_confirmation" and last_product:
        return AgentDecision(
            tool="add_to_cart",
            arguments={"items": [{"query": last_product, "quantity": 1}]},
            confidence=0.8,
            source="rules-context",
        )
    if how_like:
        q = "How do I order ice cream from you?"
        if last_product:
            q = f"How do I order {last_product}?"
        return AgentDecision(
            tool="get_company_info",
            arguments={"question": q},
            confidence=0.75,
            source="rules-context",
        )

    return AgentDecision(tool="get_company_info", arguments={"question": text[:1000]}, confidence=0.55)
