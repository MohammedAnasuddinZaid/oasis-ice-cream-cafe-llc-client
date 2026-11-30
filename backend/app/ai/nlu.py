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
from backend.app.conversations.service import (
    AWAITING_ORDER_CONFIRMATION,
    COLLECTING_ADDRESS,
    REGISTRATION,
)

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


_SIZE_UNITS = r"(?:ml|millilit(?:re|er)s?|l|lit(?:re|er)s?|kg|kilograms?|g|grams?|gm)"


def extract_quantity(text: str) -> int:
    """Read the number of units a customer wants.

    Size numbers (``500 ml``, ``1 litre``) are deliberately ignored: treating them
    as quantities used to turn "one Belgian Chocolate 500 ml" into 500 tubs.
    """
    norm = _normalize(text)
    # Explicit quantity markers are the most reliable.
    explicit_patterns = (
        r"\bqty\s*[:=]?\s*(\d{1,2})\b",
        r"\bquantity\s*(?:to|of|is|:|=)?\s*(\d{1,2})\b",
        r"\b(\d{1,2})\s*(?:x|×)\b",
        r"\bx\s*(\d{1,2})\b",
        r"\b(\d{1,2})\s*(?:tubs?|packs?|scoops?|pieces?|units?|boxes?|cones?|cups?|bottles?|jars?)\b",
        r"\b(\d{1,2})\s*more\b",
    )
    for pattern in explicit_patterns:
        match = re.search(pattern, norm)
        if match:
            return max(1, min(20, int(match.group(1))))
    # A leading number is a quantity unless it is a size ("2 litre", "500 ml").
    match = re.match(rf"\s*(\d{{1,2}})\b(?!\s*{_SIZE_UNITS}\b)", norm)
    if match:
        return max(1, min(20, int(match.group(1))))
    # Number words, but not when they describe a size ("one litre").
    for word, value in _NUMBER_WORDS.items():
        if word in {"a", "an"}:
            continue
        if re.search(rf"\b{word}\b(?!\s*{_SIZE_UNITS}\b)", norm):
            return max(1, min(20, value))
    return 1


def extract_variant_hint(text: str) -> str | None:
    raw = (text or "").lower()
    # Keep decimals intact here; normalize_text turns "1.5" into "1 5".
    match = re.search(
        rf"(\d+(?:[.,]\d+)?)\s*({_SIZE_UNITS})\b",
        raw,
    )
    if match:
        amount = match.group(1).replace(",", ".")
        unit = match.group(2)
        if unit.startswith(("ml", "millilit")):
            return f"{amount} ml"
        if unit.startswith(("l", "lit")):
            return f"{amount} litre"
        if unit.startswith(("kg", "kilogram")):
            return f"{amount} kg"
        return f"{amount} {unit}"
    norm = _normalize(text)
    if re.search(r"\b1\s+5\s+lit", norm):
        return "1.5 litre"
    if "family" in norm or "large pack" in norm:
        return "family"
    if "half" in norm and re.search(r"\b(half|1/2)\b", norm):
        return "500 ml"
    if "single" in norm or "scoop" in norm:
        return "single"
    if "small" in norm:
        return "small"
    if "medium" in norm:
        return "medium"
    if "large" in norm:
        return "large"
    return None


_quantity = extract_quantity
_variant_hint = extract_variant_hint


_CART_COMMAND_WORDS = {
    "add",
    "another",
    "cart",
    "change",
    "delete",
    "drop",
    "extra",
    "for",
    "from",
    "in",
    "increase",
    "item",
    "less",
    "make",
    "minus",
    "more",
    "my",
    "of",
    "off",
    "out",
    "please",
    "plus",
    "qty",
    "quantity",
    "reduce",
    "remove",
    "set",
    "take",
    "the",
    "to",
    "update",
}


def _cart_ref(text: str) -> str:
    words = [
        word
        for word in re.findall(r"[a-z0-9]+", _normalize(text))
        if word not in _CART_COMMAND_WORDS
    ]
    return " ".join(words).strip()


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

    # explicit confirm token always wins, but "confirm address" is not an order token
    token_match = re.search(r"\bconfirm(?: order)?\s+([a-z0-9_-]{6,})\b", norm)
    if token_match and (
        re.search(r"\d", token_match.group(1))
        or token_match.group(1).startswith("fs-")
        or len(token_match.group(1)) >= 8
    ):
        return AgentDecision(tool="confirm_order", arguments={"token": token_match.group(1)}, confidence=0.99)

    specific_product = match_product(text, names)
    is_question = bool(re.search(r"\?|^(do you|can you|is there|what|when|where|how)\b", norm))
    yes_like = bool(
        re.search(r"^(yes|ya|yeah|yep|sure|ok|okay|please do|go ahead|do it|y)\b", norm)
    )
    no_like = bool(re.search(r"^(no|nope|not really|not now|wrong|incorrect)\b", norm))
    how_like = bool(
        re.search(r"^(how|how do (you|u|i)|how to|what next|what do i do)\b", norm)
    ) or norm in {"how", "how?"}
    address_pending = (
        pending in {"awaiting_address", "awaiting_address_confirmation"}
        or state == COLLECTING_ADDRESS
    )

    # Cancel a placed order. This must run before the generic "cancel" reset rule.
    if re.search(r"\b(cancel|call off)\s+(?:my\s+|the\s+|this\s+)?order\b", norm) or (
        re.search(r"\b(?:want|need|like)\s+to\s+cancel\b", norm) and "order" in norm
    ):
        order_match = re.search(r"fs-\d{8}-[a-z0-9]+", norm)
        return AgentDecision(
            tool="cancel_my_order",
            arguments={"order_number": order_match.group(0) if order_match else None},
            confidence=0.92,
        )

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
    if re.search(r"\b(my orders|order history|past orders|previous orders|list (?:my )?orders)\b", norm):
        return AgentDecision(tool="list_my_orders", arguments={}, confidence=0.9)
    if re.search(r"\b(reorder|order (?:it )?again|repeat (?:my |the )?(?:last|previous) order)\b", norm) or (
        not address_pending
        and re.search(r"\b(same (?:order )?as last time|my usual order|usual order)\b", norm)
    ):
        replace = bool(re.search(r"\b(replace|clear|start fresh|empty)\b", norm))
        return AgentDecision(
            tool="reorder_last_order", arguments={"replace": replace}, confidence=0.9
        )
    if re.search(
        r"\b(popular|bestsellers?|best sellers?|signature|recommend|suggest|"
        r"what should i (?:get|order|try))\b",
        norm,
    ):
        return AgentDecision(tool="get_popular_products", arguments={}, confidence=0.85)

    # Explicit confirmation of an order summary, including a plain "yes".
    if state == AWAITING_ORDER_CONFIRMATION:
        if yes_like or re.fullmatch(r"(confirm|confirm order|place order|go ahead|ok|okay)", norm):
            return AgentDecision(tool="confirm_order", arguments={"token": ""}, confidence=0.95)
        if no_like or re.search(r"\b(not yet|wait|hold on)\b", norm):
            return AgentDecision(tool="get_cart", arguments={}, confidence=0.8)

    if pending == "awaiting_address_confirmation":
        if no_like:
            return AgentDecision(
                tool="save_delivery_address", arguments={"text": "no"}, confidence=0.9
            )
        correction = re.search(
            r"\b(change|update|correct|set|make)\s+(?:the\s+|my\s+)?"
            r"(?:name|recipient|city|area|locality|pin|pincode|postal code|postcode|street|"
            r"line 1|address|flat|house|building|instructions|landmark)\b",
            norm,
        ) or re.search(
            r"\bmy\s+(?:name|city|area|pin|pincode|postal code|address|street|flat|house|building)\s+is\b",
            norm,
        )
        if correction or re.search(
            r"\b(same as last time|previous address|last address|usual address|saved address)\b",
            norm,
        ):
            return AgentDecision(
                tool="save_delivery_address", arguments={"text": text[:500]}, confidence=0.9
            )

    if state == COLLECTING_ADDRESS and re.search(
        r"\b(same as last time|previous address|last address|usual address|saved address)\b",
        norm,
    ):
        return AgentDecision(
            tool="save_delivery_address", arguments={"text": text[:500]}, confidence=0.9
        )

    # Quantity edits: "make it 3", "change mango to 2", "add one more", "remove two".
    set_quantity_match = re.search(
        r"\b(?:set|change|update)\s+(?:the\s+|my\s+)?(?:quantity|qty)\b.*?\b(\d{1,2})\b",
        norm,
    )
    if set_quantity_match is None:
        set_quantity_match = re.search(r"\bmake it\s+(\d{1,2})\b", norm)
    if set_quantity_match is None:
        set_quantity_match = re.search(r"\b(?:change|make|set)\b.+\bto\s+(\d{1,2})\b", norm)
    if set_quantity_match and (
        specific_product or re.search(r"\b(cart|quantity|qty|it|that|this|one)\b", norm)
    ):
        return AgentDecision(
            tool="set_cart_quantity",
            arguments={
                "variant_ref": _cart_ref(text) or specific_product or "",
                "quantity": int(set_quantity_match.group(1)),
            },
            confidence=0.9,
        )

    increase_match = re.search(
        r"\b(?:add|increase|plus)\s+(?:by\s+)?(\d{1,2})\s*(?:more|extra)\b", norm
    ) or re.search(r"\b(\d{1,2})\s+more\b", norm)
    if increase_match:
        return AgentDecision(
            tool="adjust_cart_quantity",
            arguments={
                "variant_ref": _cart_ref(text) or specific_product or "",
                "delta": int(increase_match.group(1)),
            },
            confidence=0.9,
        )
    if re.search(r"\b(?:one|two|three|four|five)\s+more\b", norm) or re.search(
        r"\banother\s+(?:one|tub|pack|scoop|order|box)\b", norm
    ):
        return AgentDecision(
            tool="adjust_cart_quantity",
            arguments={
                "variant_ref": _cart_ref(text) or specific_product or "",
                "delta": max(1, extract_quantity(text)),
            },
            confidence=0.88,
        )

    decrease_match = re.search(
        r"\b(?:remove|reduce|decrease|minus|take out|take off)\s+(?:by\s+)?(\d{1,2})\b",
        norm,
    ) or re.search(r"\b(\d{1,2})\s+(?:less|fewer)\b", norm)
    if decrease_match:
        return AgentDecision(
            tool="adjust_cart_quantity",
            arguments={
                "variant_ref": _cart_ref(text) or specific_product or "",
                "delta": -int(decrease_match.group(1)),
            },
            confidence=0.9,
        )
    if re.search(
        r"\b(?:remove|reduce|decrease|take out|take off)\s+(?:one|two|three|four|five)\b",
        norm,
    ):
        return AgentDecision(
            tool="adjust_cart_quantity",
            arguments={
                "variant_ref": _cart_ref(text) or specific_product or "",
                "delta": -max(1, extract_quantity(text)),
            },
            confidence=0.88,
        )
    if (
        re.search(r"\b(remove|delete|drop|take out|take off)\b", norm)
        and not is_question
        and not re.search(r"\b(data|account|profile|privacy|personal)\b", norm)
    ):
        return AgentDecision(
            tool="remove_cart_item",
            arguments={"variant_ref": _cart_ref(text) or specific_product or ""},
            confidence=0.86,
        )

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
