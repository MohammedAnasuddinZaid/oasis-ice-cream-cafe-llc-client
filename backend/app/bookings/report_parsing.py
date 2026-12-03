"""Deterministic parsing of spoken/typed service reports.

The speech transcript is untrusted: OCR-like errors and background noise are
normal. This module only extracts what was explicitly said. It never guesses a
missing quantity, never converts units and never finalises a report — the
driver must review and confirm every proposed value.
"""

from __future__ import annotations

import re
from typing import Any

# Explicit, business-facing units. Reports must use exactly these values so
# totals never mix incompatible units.
REPORT_UNITS: tuple[str, ...] = ("cups", "cones", "scoops", "servings", "litres", "kg")

_UNIT_ALIASES = {
    "cup": "cups",
    "cups": "cups",
    "cone": "cones",
    "cones": "cones",
    "scoop": "scoops",
    "scoops": "scoops",
    "serving": "servings",
    "servings": "servings",
    "portion": "servings",
    "portions": "servings",
    "litre": "litres",
    "litres": "litres",
    "liter": "litres",
    "liters": "litres",
    "ltr": "litres",
    "ltrs": "litres",
    "kg": "kg",
    "kgs": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
}

_QUANTITY_RE = re.compile(
    r"(?P<qty>\d{1,6}(?:[.,]\d{1,2})?)\s*"
    r"(?P<unit>cups?|cones?|scoops?|servings?|portions?|litres?|liters?|ltrs?|kgs?|kilos?|kilograms?)\b",
    re.IGNORECASE,
)

# Words that must not become a product/flavour label.
_STOPWORDS = {
    "we",
    "i",
    "served",
    "serve",
    "about",
    "approximately",
    "around",
    "roughly",
    "today",
    "and",
    "of",
    "the",
    "a",
    "an",
    "total",
    "maybe",
    "like",
}


def _label_before(text: str, start: int) -> str:
    words = re.findall(r"[A-Za-z][A-Za-z'\-]{1,30}", text[:start])
    picked: list[str] = []
    for word in reversed(words[-4:]):
        if word.lower() in _STOPWORDS:
            break
        picked.insert(0, word)
        if len(picked) == 2:
            break
    return " ".join(picked)


def parse_report_transcript(text: str) -> dict[str, Any]:
    """Return proposed lines plus honest flags for the driver to review."""

    cleaned = (text or "").strip()
    lines: list[dict[str, Any]] = []
    warnings: list[str] = []
    if not cleaned:
        return {
            "lines": [],
            "notes": "",
            "quantity": None,
            "unit": None,
            "needs_review": True,
            "warnings": ["No speech was recognised. Please type the report or try again."],
        }

    for match in _QUANTITY_RE.finditer(cleaned):
        raw_unit = match.group("unit")
        unit = _UNIT_ALIASES.get(raw_unit.lower())
        if unit is None:
            continue
        try:
            quantity = float(match.group("qty").replace(",", "."))
        except ValueError:
            warnings.append(f"Could not read the quantity near '{match.group(0)}'.")
            continue
        if quantity <= 0:
            warnings.append("Quantities must be greater than zero.")
            continue
        lines.append(
            {
                "label": _label_before(cleaned, match.start()),
                "quantity": quantity,
                "unit": unit,
            }
        )

    # Merge duplicate label+unit pairs so "30 cups ... 55 cups" stays two lines
    # only when the labels differ; otherwise sum is clearer and traceable.
    merged: list[dict[str, Any]] = []
    for line in lines:
        for existing in merged:
            if existing["unit"] == line["unit"] and existing["label"] == line["label"]:
                existing["quantity"] = round(existing["quantity"] + line["quantity"], 2)
                break
        else:
            merged.append(dict(line))

    if not merged:
        warnings.append(
            "I couldn't find a quantity and unit (for example '85 cups'). "
            "Please add them before submitting."
        )

    first = merged[0] if merged else None
    return {
        "lines": merged,
        "notes": cleaned,
        "quantity": first["quantity"] if first else None,
        "unit": first["unit"] if first else None,
        "needs_review": True,
        "warnings": warnings,
    }