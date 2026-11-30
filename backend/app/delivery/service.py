"""Delivery-zone, address and fee validation."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import format_money
from backend.app.db.models.business import BusinessSetting
from backend.app.db.models.commerce import DeliveryAddress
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
        shortfall = minimum - subtotal
        raise DeliveryError(
            f"Minimum order for {zone.get('name', 'this area')} is "
            f"{format_money(minimum, setting.currency)}. "
            f"Add {format_money(shortfall, setting.currency)} more, or choose pickup."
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
        str(address.get("contact_number", "")).strip(),
        str(address.get("instructions", "")).strip(),
    ]
    return "\n".join(part for part in parts if part)


_NAME_HINT = re.compile(
    r"\b(flat|house|plot|door|building|street|road|lane|nagar|layout|apartment|apt|floor)\b",
    re.IGNORECASE,
)
_PIN = re.compile(r"\b(\d{6}|\d{5})\b")


def _looks_like_name(part: str) -> bool:
    words = part.split()
    return (
        1 <= len(words) <= 4
        and not re.search(r"\d", part)
        and not _NAME_HINT.search(part)
        and len(part) <= 80
    )


def apply_address_correction(text: str, draft: dict) -> tuple[dict, bool]:
    """Apply explicit corrections such as "change city to Whitefield"."""
    updated = dict(draft)
    changed = False
    field_map = {
        "name": "recipient_name",
        "recipient": "recipient_name",
        "city": "city",
        "area": "city",
        "locality": "city",
        "pin": "postal_code",
        "pincode": "postal_code",
        "postal code": "postal_code",
        "postcode": "postal_code",
        "street": "line1",
        "line 1": "line1",
        "address": "line1",
        "flat": "line2",
        "house": "line2",
        "building": "line2",
        "instructions": "instructions",
        "landmark": "instructions",
    }
    pattern = re.compile(
        r"\b(?:change|update|correct|set|make)\s+(?:the\s+|my\s+)?"
        r"(name|recipient|city|area|locality|pin|pincode|postal code|"
        r"postcode|street|line 1|address|flat|house|building|instructions|landmark)"
        r"\s+(?:to|as|is)\s+(.+)",
        re.IGNORECASE,
    )
    match = pattern.search(text)
    if match is None:
        pattern = re.compile(
            r"\bmy\s+(name|city|area|pin|pincode|postal code|address|street|flat|house|building)"
            r"\s+is\s+(.+)",
            re.IGNORECASE,
        )
        match = pattern.search(text)
    if match is None:
        return updated, False
    field = field_map.get(match.group(1).strip().lower())
    value = match.group(2).strip(" .,!;")
    if field and value:
        updated[field] = value
        updated.pop("confirmed", None)
        changed = True
    return updated, changed


_ADDRESS_FIELDS = (
    "recipient_name",
    "contact_number",
    "line1",
    "line2",
    "city",
    "postal_code",
    "instructions",
)


def address_to_dict(address: DeliveryAddress) -> dict:
    return {field: getattr(address, field, "") for field in _ADDRESS_FIELDS}


def latest_saved_address(
    db: Session, business_id: str, customer_id: str
) -> DeliveryAddress | None:
    return db.scalar(
        select(DeliveryAddress)
        .where(
            DeliveryAddress.business_id == business_id,
            DeliveryAddress.customer_id == customer_id,
        )
        .order_by(DeliveryAddress.updated_at.desc())
        .limit(1)
    )


def remember_address(
    db: Session, business_id: str, customer_id: str, address: dict
) -> DeliveryAddress:
    """Persist a confirmed address, reusing the previous row when it is unchanged."""
    clean = {
        field: str(address.get(field, "") or "").strip() for field in _ADDRESS_FIELDS
    }
    existing = latest_saved_address(db, business_id, customer_id)
    if existing is not None and all(
        getattr(existing, field, "") == clean[field] for field in _ADDRESS_FIELDS
    ):
        existing.confirmed = True
        db.commit()
        db.refresh(existing)
        return existing
    row = DeliveryAddress(
        business_id=business_id,
        customer_id=customer_id,
        confirmed=True,
        **clean,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def parse_address_text(
    text: str, current: dict | None = None, *, default_name: str | None = None
) -> dict:
    """Best-effort conversational parse; asks for missing fields rather than guessing.

    It understands comma-separated Indian addresses, an optional six-digit PIN,
    "same as my name", and incremental replies during address collection.
    """
    draft = dict(current or {})
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return draft
    if re.search(r"\b(same as my name|use my name|my name)\b", cleaned, re.IGNORECASE):
        if default_name:
            draft["recipient_name"] = default_name
        cleaned = re.sub(
            r"\b(same as my name|use my name|my name is)\b", " ", cleaned, flags=re.IGNORECASE
        ).strip(" ,")

    pin_match = _PIN.search(cleaned)
    pin = pin_match.group(1) if pin_match else ""
    without_pin = _PIN.sub(" ", cleaned)
    without_pin = re.sub(r"\s+", " ", without_pin).strip(" ,")

    if "," in without_pin:
        parts = [p.strip() for p in without_pin.split(",") if p.strip()]
        if len(parts) >= 2:
            if _looks_like_name(parts[0]) and not draft.get("recipient_name"):
                draft["recipient_name"] = parts[0]
                address_parts = parts[1:]
            else:
                address_parts = parts
                if default_name and not draft.get("recipient_name"):
                    draft["recipient_name"] = default_name
            if address_parts:
                draft["line1"] = address_parts[0]
            if len(address_parts) >= 2:
                draft["city"] = address_parts[-1]
            if len(address_parts) >= 3:
                draft["line2"] = ", ".join(address_parts[1:-1])
            if pin:
                draft["postal_code"] = pin
            return draft

    if pin:
        draft["postal_code"] = pin
    if not draft.get("recipient_name") and default_name:
        draft["recipient_name"] = default_name
    if not draft.get("line1"):
        draft["line1"] = without_pin
    elif not draft.get("city"):
        draft["city"] = without_pin
    elif not draft.get("postal_code") and pin:
        draft["postal_code"] = pin
    elif not draft.get("line2") and without_pin and draft.get("line1") != without_pin:
        draft["line2"] = without_pin
    return draft
