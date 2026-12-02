"""Admin API request schemas (all validated server-side)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VariantCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    size_label: str = Field(default="", max_length=100)
    pack_quantity: int = Field(default=1, ge=1, le=1000)
    price_minor: int = Field(gt=0, le=100_000_000)
    currency: str = Field(default="INR", max_length=8)
    stock_quantity: int | None = Field(default=None, ge=0)
    track_stock: bool = False
    active: bool = True


class VariantUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    size_label: str | None = Field(default=None, max_length=100)
    pack_quantity: int | None = Field(default=None, ge=1, le=1000)
    price_minor: int | None = Field(default=None, gt=0, le=100_000_000)
    currency: str | None = Field(default=None, max_length=8)
    stock_quantity: int | None = Field(default=None, ge=0)
    track_stock: bool | None = None
    active: bool | None = None


class ProductCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    category: str = Field(default="Ice Cream", max_length=100)
    image_url: str | None = Field(default=None, max_length=500)
    ingredients: str = Field(default="", max_length=2000)
    allergens: str = Field(default="", max_length=2000)
    dietary: str = Field(default="", max_length=2000)
    active: bool = True
    variants: list[VariantCreate] = Field(min_length=1, max_length=20)


class ProductUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=100)
    image_url: str | None = Field(default=None, max_length=500)
    ingredients: str | None = Field(default=None, max_length=2000)
    allergens: str | None = Field(default=None, max_length=2000)
    dietary: str | None = Field(default=None, max_length=2000)
    active: bool | None = None


class BusinessUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=1000)
    business_hours: dict[str, Any] | None = None


class SettingsUpdate(StrictModel):
    ordering_methods: list[str] | None = None
    delivery_zones: list[dict[str, Any]] | None = None
    minimum_order_minor: int | None = Field(default=None, ge=0)
    free_delivery_threshold_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=8)
    pickup_enabled: bool | None = None
    payment_methods: list[str] | None = None
    privacy_notice: str | None = Field(default=None, max_length=4000)
    support_instructions: str | None = Field(default=None, max_length=4000)
    announcements: str | None = Field(default=None, max_length=4000)
    cancellation_policy: str | None = Field(default=None, max_length=4000)
    refund_policy: str | None = Field(default=None, max_length=4000)
    ai_enabled: bool | None = None
    max_cart_quantity: int | None = Field(default=None, ge=1, le=100)
    cart_timeout_minutes: int | None = Field(default=None, ge=5, le=10080)
    bot_name: str | None = Field(default=None, max_length=120)
    brand_voice: str | None = Field(default=None, max_length=120)
    response_detail_level: Literal["concise", "balanced", "detailed"] | None = None
    fallback_escalation_message: str | None = Field(default=None, max_length=4000)
    custom_business_rules: str | None = Field(default=None, max_length=6000)
    accepting_orders: bool | None = None
    pause_message: str | None = Field(default=None, max_length=2000)

    @field_validator("ordering_methods")
    @classmethod
    def _methods(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        allowed = {"delivery", "pickup"}
        cleaned = [item.strip().lower() for item in value if item.strip()]
        if not cleaned:
            raise ValueError("At least one ordering method is required")
        unknown = sorted(set(cleaned) - allowed)
        if unknown:
            raise ValueError(f"Unsupported ordering methods: {', '.join(unknown)}")
        return sorted(set(cleaned))

    @field_validator("delivery_zones")
    @classmethod
    def _zones(cls, value: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if value is None:
            return None
        cleaned: list[dict[str, Any]] = []
        for index, zone in enumerate(value):
            if not isinstance(zone, dict):
                raise ValueError(f"Delivery zone {index + 1} must be an object")
            name = str(zone.get("name", "")).strip()
            if not name:
                raise ValueError(f"Delivery zone {index + 1} needs a name")
            areas = zone.get("areas") or []
            if not isinstance(areas, list):
                raise ValueError(f"Delivery zone {name} areas must be a list")
            try:
                fee = int(zone.get("fee_minor", 0))
                minimum = int(zone.get("min_order_minor", 0))
                eta = int(zone.get("eta_minutes", 0))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Delivery zone {name} has non-numeric fees") from exc
            if fee < 0 or minimum < 0 or eta < 0:
                raise ValueError(f"Delivery zone {name} values cannot be negative")
            cleaned.append(
                {
                    **zone,
                    "name": name,
                    "areas": [str(area).strip() for area in areas if str(area).strip()],
                    "fee_minor": fee,
                    "min_order_minor": minimum,
                    "eta_minutes": eta,
                    "enabled": bool(zone.get("enabled", True)),
                }
            )
        return cleaned


class FAQCreate(StrictModel):
    question: str = Field(min_length=3, max_length=1000)
    answer: str = Field(min_length=3, max_length=4000)
    category: str = Field(default="general", max_length=80)
    keywords: str = Field(default="", max_length=1000)
    active: bool = True


class FAQUpdate(StrictModel):
    question: str | None = Field(default=None, min_length=3, max_length=1000)
    answer: str | None = Field(default=None, min_length=3, max_length=4000)
    category: str | None = Field(default=None, max_length=80)
    keywords: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class KnowledgeArticleCreate(StrictModel):
    title: str = Field(min_length=2, max_length=200)
    category: str = Field(default="general", max_length=80)
    content: str = Field(min_length=3, max_length=8000)
    keywords: str = Field(default="", max_length=1000)
    active: bool = True


class KnowledgeArticleUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    category: str | None = Field(default=None, max_length=80)
    content: str | None = Field(default=None, min_length=3, max_length=8000)
    keywords: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class BuzzwordCreate(StrictModel):
    trigger_phrase: str = Field(min_length=1, max_length=200)
    canonical_term: str = Field(min_length=1, max_length=200)
    target_type: Literal["product", "variant", "category", "intent", "faq"] = "product"
    target_id: str | None = Field(default=None, max_length=36)
    notes: str = Field(default="", max_length=1000)
    active: bool = True


class BuzzwordUpdate(StrictModel):
    trigger_phrase: str | None = Field(default=None, min_length=1, max_length=200)
    canonical_term: str | None = Field(default=None, min_length=1, max_length=200)
    target_type: Literal["product", "variant", "category", "intent", "faq"] | None = None
    target_id: str | None = Field(default=None, max_length=36)
    notes: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class OrderStatusUpdate(StrictModel):
    status: str = Field(min_length=3, max_length=40)


class LoginRequest(StrictModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


class CustomerUpdate(StrictModel):
    verified_name: str | None = Field(default=None, max_length=150)
    email: str | None = Field(default=None, max_length=255)
    phone_number: str | None = Field(default=None, max_length=50)
    registration_status: Literal["INCOMPLETE", "REGISTERED"] | None = None


class HandoffUpdate(StrictModel):
    action: str = Field(pattern="^(handling|resolve)$")


class AssistPrompt(StrictModel):
    prompt: str = Field(min_length=3, max_length=4000)
    image_url: str | None = Field(default=None, max_length=500)


class ImageUploadRequest(StrictModel):
    filename: str = Field(default="image.png", max_length=200)
    content_type: str = Field(default="image/png", max_length=100)
    data_base64: str = Field(min_length=8, max_length=20_000_000)


class KnowledgeGapResolve(StrictModel):
    resolved: bool = True
    answer: str | None = Field(default=None, min_length=3, max_length=4000)
    category: str = Field(default="from-gap", max_length=80)


class BookingRescheduleRequest(StrictModel):
    event_date: str = Field(min_length=10, max_length=20)
    time_slot: str = Field(min_length=6, max_length=20)
