"""Configuration-driven seed loader. All sample data is explicitly fictional."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.models.booking import Driver
from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.db.models.customer import FAQ
from backend.app.errors import InvalidInput
from backend.app.security.driver_auth import hash_password

DEFAULT_SEED = Path(__file__).resolve().parents[2] / "data" / "seed" / "oasis_ice_cream.json"


def _minor(value: Any) -> int:
    number = float(value)
    if number <= 0:
        raise InvalidInput("Seed prices must be positive")
    return int(round(number * 100))


def load_seed(db: Session, path: Path | None = None, *, force: bool = False) -> dict:
    source = path or DEFAULT_SEED
    data = json.loads(source.read_text(encoding="utf-8"))
    if not data.get("fictional_sample_data"):
        raise InvalidInput("Seed file must be marked fictional_sample_data")
    business_data = data["business"]
    business = db.scalar(select(Business).where(Business.name == business_data["name"]))
    if business is None:
        business = Business(**business_data)
        db.add(business)
        db.flush()
    elif force:
        for key, value in business_data.items():
            setattr(business, key, value)
    else:
        return {
            "seeded": False,
            "reason": "Business already exists; use --force to update",
            "business_id": business.id,
        }

    settings_data = dict(data["settings"])
    zone_overrides = settings_data.pop("delivery_zone_fees_in_rupees", None)
    if zone_overrides:
        for zone in settings_data.get("delivery_zones", []):
            if zone["name"] in zone_overrides:
                zone["fee_minor"] = _minor(zone_overrides[zone["name"]])
    if "minimum_order_rupees" in settings_data:
        settings_data["minimum_order_minor"] = _minor(settings_data.pop("minimum_order_rupees"))
    else:
        settings_data.pop("minimum_order_minor", None)
    if "free_delivery_threshold_rupees" in settings_data:
        threshold = settings_data.pop("free_delivery_threshold_rupees")
        settings_data["free_delivery_threshold_minor"] = (
            _minor(threshold) if threshold is not None else None
        )
    setting = db.scalar(select(BusinessSetting).where(BusinessSetting.business_id == business.id))
    if setting is None:
        db.add(BusinessSetting(business_id=business.id, **settings_data))
    else:
        for key, value in settings_data.items():
            setattr(setting, key, value)

    products = data.get("products", [])
    for payload in products:
        name = payload["name"]
        product = db.scalar(
            select(Product).where(Product.business_id == business.id, Product.name == name)
        )
        if product is None:
            product = Product(
                business_id=business.id,
                name=name,
                description=payload.get("description", ""),
                category=payload.get("category", "Ice Cream"),
                ingredients=payload.get("ingredients", ""),
                allergens=payload.get("allergens", ""),
                dietary=payload.get("dietary", ""),
                image_url=payload.get("image_url"),
                active=payload.get("active", True),
            )
            db.add(product)
            db.flush()
            for variant in payload["variants"]:
                db.add(
                    ProductVariant(
                        product_id=product.id,
                        name=variant["name"],
                        size_label=variant.get("size_label", ""),
                        pack_quantity=variant.get("pack_quantity", 1),
                        price_minor=_minor(variant["price_rupees"]),
                        currency=settings_data.get("currency", "INR"),
                        stock_quantity=variant.get("stock_quantity"),
                        track_stock=variant.get("track_stock", False),
                        active=variant.get("active", True),
                    )
                )
    for faq in data.get("faqs", []):
        exists = db.scalar(
            select(FAQ).where(FAQ.business_id == business.id, FAQ.question == faq["question"])
        )
        if exists is None:
            db.add(FAQ(business_id=business.id, **faq))
    drivers = data.get("drivers", [])
    for payload in drivers:
        phone = str(payload.get("phone") or "").strip()
        if not phone:
            continue
        existing_driver = db.scalar(
            select(Driver).where(Driver.business_id == business.id, Driver.phone == phone)
        )
        if existing_driver is None:
            db.add(
                Driver(
                    business_id=business.id,
                    name=str(payload.get("name") or "Driver")[:150],
                    phone=phone,
                    email=payload.get("email"),
                    password_hash=hash_password(
                        str(payload.get("password") or "OasisDriver2026!")
                    ),
                    vehicle_label=str(payload.get("vehicle_label") or "")[:120],
                    service_areas=list(payload.get("service_areas") or []),
                )
            )
    db.commit()
    return {
        "seeded": True,
        "business_id": business.id,
        "products": len(products),
        "faqs": len(data.get("faqs", [])),
        "drivers": len(drivers),
        "note": "Demonstration data — replace driver credentials and contact details before a live launch.",
    }
