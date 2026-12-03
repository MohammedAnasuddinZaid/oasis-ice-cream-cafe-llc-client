"""Operational models: availability history and service-completion reports.

Booking lifecycle, dispatch lifecycle, availability, service completion and
report review are distinct concepts. These tables keep the availability and
report histories append-only so a reassignment or correction never erases the
evidence of what happened.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DriverAvailabilityEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "driver_availability_events"
    __table_args__ = (
        Index("ix_availability_driver_created", "driver_id", "created_at"),
    )

    driver_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    previous_status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor_type: Mapped[str] = mapped_column(String(24), default="driver", nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)


class ServiceReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "service_reports"
    __table_args__ = (
        UniqueConstraint("booking_id", name="uq_service_report_booking"),
        Index("ix_service_reports_driver_created", "driver_id", "created_at"),
        Index("ix_service_reports_status_created", "status", "created_at"),
    )

    booking_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True
    )
    driver_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(24), default="SUBMITTED", nullable=False, index=True
    )
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    exception_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    service_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    service_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    voice_transcript: Mapped[str] = mapped_column(Text, default="", nullable=False)
    voice_provider: Mapped[str] = mapped_column(String(32), default="", nullable=False)


class ServiceReportLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "service_report_lines"
    __table_args__ = (Index("ix_report_lines_report", "report_id"),)

    report_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("service_reports.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)


class ServiceReportCorrection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "service_report_corrections"
    __table_args__ = (Index("ix_report_corrections_report", "report_id", "created_at"),)

    report_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("service_reports.id", ondelete="CASCADE"), nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(24), default="driver", nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    previous: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    new: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)