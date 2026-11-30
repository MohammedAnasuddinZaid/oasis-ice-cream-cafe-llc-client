"""Deterministic prompt-assisted authoring for the admin dashboard.

This is intentionally rule-based, not an LLM call. It turns a short staff prompt
such as "Add Belgian Chocolate, 500ml at 250 and 1 litre at 450, contains milk"
into an editable draft. The draft is never persisted automatically: a human must
review and submit the normal validated admin API.

Keeping this local means the authoring workflow also works in offline/mock mode.
"""

from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "can",
    "do",
    "for",
    "from",
    "has",
    "have",
    "i",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "our",
    "please",
    "the",
    "this",
    "to",
    "we",
    "with",
    "you",
    "your",
}

_SIZE = (
    r"(?:\d+(?:\.\d+)?\s*(?:ml|millilit(?:re|er)s?|l|lit(?:re|er)s?|scoops?|kg)"
    r"|single(?:\s+serving)?|family(?:\s+pack)?|small|medium|large|regular"
    r"|half\s*(?:litre|liter|kg)?)"
)
_PRICE = r"(?:\d{1,6}(?:\.\d{1,2})?)"
_CURRENCY = r"(?:₹|rs\.?|inr)"

_PAIR_FORWARD = re.compile(
    rf"(?P<size>{_SIZE})[^\d₹]{{0,35}}?(?:{_CURRENCY}\s*)?(?P<price>{_PRICE})",
    re.IGNORECASE,
)
_PAIR_REVERSE = re.compile(
    rf"(?:{_CURRENCY}\s*)?(?P<price>{_PRICE})\s*(?:for|at|->|=>)?\s*(?P<size>{_SIZE})",
    re.IGNORECASE,
)
_GENERIC_PRICE = re.compile(
    rf"(?:{_CURRENCY}\s*|price\s*(?:is|at|:)?\s*|priced\s*(?:at|:)?\s*)(?P<price>{_PRICE})",
    re.IGNORECASE,
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _title(text: str) -> str:
    text = _clean(text).strip(" .,:;!?\"'“”‘’")
    if not text:
        return ""
    if text.islower() or text.isupper():
        return " ".join(part.capitalize() for part in text.split())
    return text[:1].upper() + text[1:]


def _minor(rupees: str | float | int) -> int:
    try:
        value = float(rupees)
    except (TypeError, ValueError):
        return 0
    return max(0, int(round(value * 100)))


def _keyword_list(text: str, *, limit: int = 8) -> str:
    words = [
        word
        for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in _STOPWORDS
    ]
    seen: list[str] = []
    for word in words:
        if word not in seen:
            seen.append(word)
    return ", ".join(seen[:limit])


def _size_label(raw: str) -> str:
    label = _clean(raw).lower()
    label = re.sub(r"\b(tub|pack|serving|of)\b", "", label).strip()
    if not label:
        return ""
    if label in {"single", "scoop", "scoops"}:
        return "1 scoop"
    if label.startswith("half"):
        return "500 ml"
    if re.fullmatch(r"\d+(?:\.\d+)?\s*l(?:itre|iter)?s?", label):
        return label.replace("l", " litre", 1) if label.endswith("l") else label
    return label


def _variant_name(size_label: str) -> str:
    low = size_label.lower()
    if not low:
        return "Standard"
    if "scoop" in low or "single" in low:
        return "Single serving"
    if "family" in low or "1.5" in low:
        return "Family pack"
    if "kg" in low:
        return f"{size_label} pack"
    return f"{size_label} tub"


def _extract_name(prompt: str) -> str:
    quoted = re.search(r"[\"“'‘]([^\"”'’]{2,80})[\"”'’]", prompt)
    if quoted:
        return _title(quoted.group(1))
    match = re.search(
        r"(?:(?:add|create|introduce)\s+)?(?:a\s+|an\s+)?(?:new\s+)?"
        r"(?:product|flavour|flavor|item|ice\s*cream)?\s*"
        r"(?:called|named)?\s*([A-Za-z][A-Za-z0-9 &'’\-]{1,70}?)"
        r"(?=\s*(?:,|with|at|for|price|rs|₹|\.|$))",
        prompt,
        re.IGNORECASE,
    )
    if match:
        return _title(match.group(1))
    # "Belgian Chocolate, 500ml at 250" or "Belgian Chocolate - rich cocoa"
    head = re.split(r"[,;\n]|\s[-–—]\s", prompt, maxsplit=1)[0]
    head = re.sub(
        r"^(?:add|create|new|introduce)\s+(?:a\s+|an\s+)?(?:product|flavour|flavor|item|ice\s*cream)?\s*",
        "",
        head,
        flags=re.IGNORECASE,
    )
    head = re.sub(rf"{_CURRENCY}\s*{_PRICE}.*$", "", head, flags=re.IGNORECASE)
    words = _clean(head).split()
    return _title(" ".join(words[:8]))


def _extract_labeled(prompt: str, label: str) -> str:
    pattern = re.compile(
        rf"{label}\s*[:\-]\s*(.+?)(?=(?:ingredients?|allergens?|dietary|price|variants?|sizes?)\s*[:\-]|$)",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(prompt)
    return _clean(match.group(1)).strip(" .;,") if match else ""


def _extract_variants(prompt: str) -> list[dict[str, Any]]:
    found: list[tuple[str, int]] = []
    for regex in (_PAIR_FORWARD, _PAIR_REVERSE):
        for match in regex.finditer(prompt):
            size = _size_label(match.group("size"))
            price = _minor(match.group("price"))
            if not size or price <= 0:
                continue
            found.append((size, price))
    if not found:
        generic = _GENERIC_PRICE.search(prompt)
        if generic:
            found.append(("", _minor(generic.group("price"))))

    variants: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for size, price in found:
        key = (size.lower(), price)
        if key in seen:
            continue
        seen.add(key)
        variants.append(
            {
                "name": _variant_name(size),
                "size_label": size,
                "price_minor": price,
                "stock_quantity": None,
                "track_stock": False,
                "active": True,
            }
        )
    return variants


def _extract_description(prompt: str, name: str) -> str:
    labeled = _extract_labeled(prompt, "description")
    if labeled:
        return labeled[:2000]
    # Remove the leading instruction and price/size sentences, then keep prose.
    text = prompt
    if name:
        text = re.sub(re.escape(name), " ", text, count=1, flags=re.IGNORECASE)
    text = re.sub(
        rf"{_SIZE}\s*(?:at|for|[-–—])?\s*(?:{_CURRENCY}\s*)?{_PRICE}",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?:{_CURRENCY}\s*)?{_PRICE}\s*(?:for|at|[-–—])?\s*{_SIZE}",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(rf"{_CURRENCY}\s*{_PRICE}", " ", text)
    text = re.sub(
        r"^(?:add|create|new|introduce)\s+(?:a\s+|an\s+)?"
        r"(?:product|flavour|flavor|item|ice\s*cream)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = _clean(text).strip(" .,:;-")
    if len(text) < 8:
        return ""
    return text[:2000]


def draft_product(prompt: str, *, existing_names: list[str] | None = None) -> dict[str, Any]:
    prompt = _clean(prompt)
    name = _extract_name(prompt)
    variants = _extract_variants(prompt)
    description = _extract_description(prompt, name)

    low = prompt.lower()
    allergens = _extract_labeled(prompt, "allergens?")
    ingredients = _extract_labeled(prompt, "ingredients?")
    dietary = _extract_labeled(prompt, "dietary")
    flags: list[str] = []
    for flag, label in (
        ("vegan", "Vegan"),
        ("dairy free", "Dairy-free"),
        ("dairy-free", "Dairy-free"),
        ("eggless", "Eggless"),
        ("gluten free", "Gluten-free"),
        ("gluten-free", "Gluten-free"),
        ("nut free", "Nut-free"),
        ("nut-free", "Nut-free"),
        ("sugar free", "Sugar-free"),
        ("sugar-free", "Sugar-free"),
    ):
        if flag in low and label not in flags:
            flags.append(label)
    if flags:
        dietary = ", ".join(filter(None, [dietary, ", ".join(flags)]))
    if not allergens:
        match = re.search(r"contains?\s+([a-z0-9 ,&/-]{2,80})", low)
        if match:
            allergens = _clean(match.group(1)).strip(" .,")

    if "sorbet" in low:
        category = "Sorbet"
    elif "vegan" in low:
        category = "Vegan"
    elif "cake" in low:
        category = "Desserts"
    else:
        category = "Ice Cream"

    warnings: list[str] = []
    if not name:
        warnings.append("I could not identify a product name. Add one before publishing.")
    if not variants:
        warnings.append("No price was found. Add at least one size and price.")
    elif any(v["price_minor"] <= 0 for v in variants):
        warnings.append("One or more variants still need a price.")
    if not description:
        warnings.append("No description found. A short description helps customers.")
    if existing_names and name:
        duplicate = max(
            ((fuzz.ratio(name.lower(), other.lower()) / 100.0, other) for other in existing_names),
            default=(0.0, ""),
        )
        if duplicate[0] >= 0.88:
            warnings.append(f"A similar product already exists: {duplicate[1]}.")

    confidence = 0.0
    confidence += 0.4 if name else 0.0
    confidence += 0.3 if variants else 0.0
    confidence += 0.2 if description else 0.0
    confidence += 0.1 if allergens or ingredients or dietary else 0.0

    return {
        "kind": "product",
        "prompt": prompt,
        "confidence": round(min(confidence, 0.99), 2),
        "draft": {
            "name": name,
            "description": description,
            "category": category,
            "image_url": None,
            "ingredients": ingredients,
            "allergens": allergens,
            "dietary": dietary,
            "active": True,
            "variants": variants,
        },
        "warnings": warnings,
    }


def draft_faq(prompt: str) -> dict[str, Any]:
    text = prompt.strip()
    q = re.search(r"(?:q(?:uestion)?)\s*[:\-]\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    a = re.search(r"(?:a(?:nswer)?)\s*[:\-]\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    if q and a:
        question = _clean(q.group(1))
        answer = _clean(a.group(1))
    else:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        question = lines[0] if lines else ""
        answer = " ".join(lines[1:]) if len(lines) > 1 else ""
        if not answer and "?" in text:
            question, answer = text.split("?", 1)
            question = question.strip() + "?"
            answer = answer.strip(" :;-")
    low = (question + " " + answer).lower()
    category = next(
        (
            label
            for label, terms in (
                ("delivery", ("deliver", "shipping", "zone")),
                ("payment", ("pay", "upi", "cash", "card")),
                ("hours", ("open", "hour", "timing", "close")),
                ("refund", ("refund", "cancel", "return")),
                ("allergen", ("allergen", "dairy", "nut", "gluten", "vegan")),
                ("support", ("contact", "phone", "email", "human")),
            )
            if any(term in low for term in terms)
        ),
        "general",
    )
    warnings = []
    if not question:
        warnings.append("Add a customer-style question.")
    if not answer:
        warnings.append("Add an answer. The bot only repeats configured facts.")
    return {
        "kind": "faq",
        "prompt": text,
        "confidence": 0.8 if question and answer else 0.35,
        "draft": {
            "question": question,
            "answer": answer,
            "category": category,
            "keywords": _keyword_list(f"{question} {answer}"),
            "active": True,
        },
        "warnings": warnings,
    }


def draft_knowledge(prompt: str) -> dict[str, Any]:
    text = prompt.strip()
    title_match = re.search(r"(?:title)\s*[:\-]\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    content_match = re.search(r"(?:content|details?|body)\s*[:\-]\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    if title_match and content_match:
        title = _clean(title_match.group(1))
        content = _clean(content_match.group(1))
    else:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        title = lines[0] if lines else ""
        content = " ".join(lines[1:]) if len(lines) > 1 else ""
        if not content and ":" in title:
            title, content = title.split(":", 1)
            title, content = title.strip(), content.strip()
    low = f"{title} {content}".lower()
    category = next(
        (
            label
            for label, terms in (
                ("delivery", ("deliver", "shipping", "zone")),
                ("payment", ("pay", "upi", "cash")),
                ("allergen", ("allergen", "dairy", "nut", "gluten", "vegan")),
                ("policy", ("policy", "refund", "cancel", "privacy")),
                ("operations", ("hours", "holiday", "kitchen", "stock")),
            )
            if any(term in low for term in terms)
        ),
        "general",
    )
    warnings = []
    if len(title) < 2:
        warnings.append("Add a short title.")
    if len(content) < 3:
        warnings.append("Add the facts the bot should answer from.")
    return {
        "kind": "knowledge",
        "prompt": text,
        "confidence": 0.8 if title and content else 0.35,
        "draft": {
            "title": _title(title),
            "category": category,
            "content": content,
            "keywords": _keyword_list(f"{title} {content}"),
            "active": True,
        },
        "warnings": warnings,
    }


def draft_buzzword(prompt: str, *, product_names: list[str] | None = None) -> dict[str, Any]:
    text = _clean(prompt)
    trigger = ""
    canonical = ""
    patterns = (
        r"(?:when|if)\s+(?:a\s+)?(?:customer|user|someone|people)?\s*(?:says?|types?|asks?\s+for)\s+[\"“']?(.+?)[\"”']?\s*(?:,|they\s+mean|mean|means|->|=>|:)\s*(.+)",
        r"(.+?)\s*(?:->|=>|means|maps?\s+to)\s*(.+)",
        r"(.+?)\s*=\s*(.+)",
    )
    for pattern in patterns:
        match = re.match(pattern, text, re.IGNORECASE)
        if match:
            trigger = _clean(match.group(1)).strip(" \"“”'‘’")
            canonical = _clean(match.group(2)).strip(" \"“”'‘’")
            canonical = re.sub(
                r"^(?:they|we|it|customers?|users?)\s+(?:mean|means|want|wants)\s+",
                "",
                canonical,
                flags=re.IGNORECASE,
            )
            break
    target_type = "product"
    target_id = None
    if product_names and canonical:
        best = max(
            ((fuzz.ratio(canonical.lower(), name.lower()) / 100.0, name) for name in product_names),
            default=(0.0, ""),
        )
        if best[0] >= 0.82:
            canonical = best[1]
    if canonical and re.search(r"\b(deliver|pickup|payment|refund|cancel)\b", canonical, re.I):
        target_type = "intent"
    warnings = []
    if not trigger or not canonical:
        warnings.append("Use the form: when customers say X, they mean Y.")
    return {
        "kind": "buzzword",
        "prompt": text,
        "confidence": 0.8 if trigger and canonical else 0.3,
        "draft": {
            "trigger_phrase": trigger,
            "canonical_term": canonical,
            "target_type": target_type,
            "target_id": target_id,
            "notes": "Created from an admin authoring prompt.",
            "active": True,
        },
        "warnings": warnings,
    }
