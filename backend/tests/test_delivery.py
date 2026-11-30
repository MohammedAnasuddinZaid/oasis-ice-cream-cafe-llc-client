from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.catalog.service import get_business, get_business_settings
from backend.app.delivery.service import delivery_quote
from backend.app.errors import DeliveryError


def test_delivery_zone_validation(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    quote = delivery_quote(
        setting,
        "delivery",
        30000,
        {"recipient_name": "Asha", "line1": "12 Lake Road", "city": "Indiranagar", "postal_code": "560038"},
    )
    assert quote["zone"] == "Indiranagar"
    # 30000 minor = ₹300, below default ₹1000 free-delivery threshold in seed.
    assert quote["fee_minor"] == 3000


def test_unsupported_area_rejected(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    setting = get_business_settings(db, business.id)
    try:
        delivery_quote(
            setting,
            "delivery",
            30000,
            {"recipient_name": "Asha", "line1": "Somewhere", "city": "Mysuru", "postal_code": "570001"},
        )
        raise AssertionError("should have raised")
    except DeliveryError as exc:
        assert "do not currently deliver" in exc.message
