"""Business and configuration models."""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Business(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "businesses"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    contact_email: Mapped[str | None] = mapped_column(String(255))
    contact_phone: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(Text)
    business_hours: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    locale: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Bumped by every admin knowledge mutation. Lets every worker detect stale CAG caches.
    knowledge_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )


class BusinessSetting(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "business_settings"

    business_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    ordering_methods: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    delivery_zones: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    minimum_order_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    free_delivery_threshold_minor: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    pickup_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    payment_methods: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    privacy_notice: Mapped[str] = mapped_column(Text, default="", nullable=False)
    support_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    announcements: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cancellation_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refund_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    max_cart_quantity: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    cart_timeout_minutes: Mapped[int] = mapped_column(Integer, default=1440, nullable=False)
    # Persona / dynamic AI behavior (admin-configurable)
    bot_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    brand_voice: Mapped[str] = mapped_column(String(120), default="warm and friendly", nullable=False)
    response_detail_level: Mapped[str] = mapped_column(String(32), default="balanced", nullable=False)
    fallback_escalation_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    custom_business_rules: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Operational kill-switch for ordering (holidays, kitchen overload, etc.).
    accepting_orders: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="1", nullable=False
    )
    pause_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
