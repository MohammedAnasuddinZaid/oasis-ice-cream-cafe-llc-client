"""Van-booking, driver and dispatch models.

The customer books an ice-cream van for an event: a date, a time window, an
address and a headcount. There is deliberately no product or cart model here.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Driver(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "drivers"
    __table_args__ = (UniqueConstraint("business_id", "phone", name="uq_driver_business_phone"),)

    business_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(50), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    vehicle_label: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    service_areas: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Declared availability is deliberately separate from ``active`` (account
    # enabled) and from physical location. Nulls mean "unknown", never "live".
    availability_status: Mapped[str] = mapped_column(
        String(24), default="AVAILABLE", nullable=False, index=True
    )
    availability_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_location_lat: Mapped[float | None] = mapped_column(Float)
    last_location_lng: Mapped[float | None] = mapped_column(Float)
    last_location_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DriverSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "driver_sessions"

    driver_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Booking(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "bookings"
    __table_args__ = (
        Index("ix_bookings_status_date", "status", "event_date"),
        Index("ix_bookings_business_created", "business_id", "created_at"),
    )

    reference: Mapped[str] = mapped_column(String(24), nullable=False, unique=True, index=True)
    business_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), index=True)

    customer_name: Mapped[str] = mapped_column(String(150), default="", nullable=False)
    language: Mapped[str] = mapped_column(String(8), default="en", nullable=False)
    phone_number: Mapped[str] = mapped_column(String(50), default="", nullable=False)

    address_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    location_lat: Mapped[float | None] = mapped_column(Float)
    location_lng: Mapped[float | None] = mapped_column(Float)
    maps_url: Mapped[str | None] = mapped_column(Text)
    location_source: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    area: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    serviceability: Mapped[str] = mapped_column(String(24), default="UNKNOWN", nullable=False)

    headcount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    event_date: Mapped[str] = mapped_column(String(10), default="", nullable=False)
    time_slot: Mapped[str] = mapped_column(String(32), default="", nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default="PENDING_DISPATCH", nullable=False, index=True
    )
    driver_id: Mapped[str | None] = mapped_column(String(36), index=True)
    needs_intervention: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    admin_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    customer_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    last_offer_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DispatchOffer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "dispatch_offers"
    __table_args__ = (
        UniqueConstraint("booking_id", "driver_id", name="uq_offer_booking_driver"),
        Index("ix_offers_driver_status", "driver_id", "status"),
    )

    booking_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    driver_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(24), default="portal", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    response_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookingNotification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "booking_notifications"

    booking_id: Mapped[str | None] = mapped_column(String(36), index=True)
    recipient_type: Mapped[str] = mapped_column(String(24), default="customer", nullable=False)
    recipient: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    channel: Mapped[str] = mapped_column(String(24), default="whatsapp", nullable=False)
    purpose: Mapped[str] = mapped_column(String(48), default="update", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", nullable=False, index=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookingEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "booking_events"
    __table_args__ = (Index("ix_booking_events_booking_created", "booking_id", "created_at"),)

    booking_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    actor_type: Mapped[str] = mapped_column(String(24), default="system", nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
