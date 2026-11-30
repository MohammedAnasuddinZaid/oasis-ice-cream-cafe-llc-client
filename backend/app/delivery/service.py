"""Delivery-zone, address and fee validation."""

from __future__ import annotations

import re

from backend.app.catalog.service import format_money
from backend.app.db.models.business import BusinessSetting
from backend.app.errors import DeliveryError, InvalidInput

REQUIRED_ADDRESS_FIELDS = ("recipient_name", "line1", "city")


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def find_zone(setting: BusinessSetting, address: dict) -> dict | None:
    haystack = normalize(
        " ".join(str(address.get(k, "")) for k in ("line1", "city", "postal_code", "line2"))
    )
    for zone in setting.delivery_zones or []:
        if not zone.get("enabled", True):
            continue
        terms = list(zone.get("areas", [])) + [zone.get("name", "")]
        if any(term and normalize(str(term)) in haystack for term in terms):
            return zone
    return None


def validate_address(address: dict) -> tuple[bool, list[str]]:
    errors = []
    for field in REQUIRED_ADDRESS_FIELDS:
        if not str(address.get(field, "")).strip():
            errors.append(f"missing {field.replace('_', ' ')}")
    contact = str(address.get("contact_number", "")).strip()
    if contact and len(re.sub(r"\D", "", contact)) < 7:
        errors.append("invalid contact number")
    return not errors, errors


def delivery_quote(setting: BusinessSetting, method: str, subtotal: int, address: dict) -> dict:
    """Return validated delivery metadata. Raises DeliveryError for invalid requests."""
    if method not in {"delivery", "pickup"}:
        raise InvalidInput("Choose either delivery or pickup")
    if method == "pickup":
        if not setting.pickup_enabled:
            raise DeliveryError("Pickup is not currently available")
        return {
            "zone": None,
            "fee_minor": 0,
            "eta_minutes": None,
            "min_order_minor": 0,
            "label": "Store pickup",
        }
    if "delivery" not in (setting.ordering_methods or []):
        raise DeliveryError("Delivery is not currently available")
    ok, errors = validate_address(address)
    if not ok:
        raise DeliveryError("Delivery address is incomplete: " + ", ".join(errors))
    zone = find_zone(setting, address)
    if zone is None:
        raise DeliveryError("Sorry, we do not currently deliver to that area")
    minimum = int(zone.get("min_order_minor", setting.minimum_order_minor))
    if subtotal < minimum:
        raise DeliveryError(
            f"Minimum order for {zone.get('name', 'this area')} is {format_money(minimum, setting.currency)}"
        )
    threshold = setting.free_delivery_threshold_minor
    fee = 0 if threshold is not None and subtotal >= threshold else int(zone.get("fee_minor", 0))
    return {
        "zone": zone.get("name"),
        "fee_minor": fee,
        "eta_minutes": zone.get("eta_minutes"),
        "min_order_minor": minimum,
        "label": f"Delivery — {zone.get('name', 'your area')}",
    }


def format_address(address: dict) -> str:
    parts = [
        str(address.get("recipient_name", "")).strip(),
        str(address.get("line1", "")).strip(),
        str(address.get("line2", "")).strip(),
        " ".join(
            filter(
                None,
                [str(address.get("city", "")).strip(), str(address.get("postal_code", "")).strip()],
            )
        ),
        str(address.get("instructions", "")).strip(),
    ]
    return "\n".join(part for part in parts if part)


def parse_address_text(text: str, current: dict | None = None) -> dict:
    """Best-effort conversational parse; asks for missing fields rather than guessing."""
    draft = dict(current or {})
    cleaned = " ".join(text.strip().split())
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        if len(parts) >= 3:
            draft["recipient_name"] = parts[0]
            draft["line1"] = parts[1]
            draft["city"] = parts[-1]
            if len(parts) >= 4:
                draft["postal_code"] = parts[-2]
            if len(parts) >= 4:
                draft["line2"] = ", ".join(parts[2:-2])
            return draft
    if not draft.get("recipient_name"):
        draft["recipient_name"] = cleaned
    elif not draft.get("line1"):
        draft["line1"] = cleaned
    elif not draft.get("city"):
        draft["city"] = cleaned
    elif not draft.get("postal_code"):
        draft["postal_code"] = cleaned
    return draft
