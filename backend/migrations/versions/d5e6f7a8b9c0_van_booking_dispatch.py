"""van booking, drivers and dispatch

Revision ID: d5e6f7a8b9c0
Revises: b2c3d4e5f6a7
Create Date: 2026-12-02 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d5e6f7a8b9c0"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "drivers",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("phone", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("vehicle_label", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("service_areas", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("business_id", "phone", name="uq_driver_business_phone"),
    )
    op.create_index(op.f("ix_drivers_business_id"), "drivers", ["business_id"], unique=False)
    op.create_index(op.f("ix_drivers_active"), "drivers", ["active"], unique=False)

    op.create_table(
        "driver_sessions",
        sa.Column("driver_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_driver_sessions_driver_id"), "driver_sessions", ["driver_id"], unique=False
    )
    op.create_index(
        op.f("ix_driver_sessions_token_hash"),
        "driver_sessions",
        ["token_hash"],
        unique=True,
    )

    op.create_table(
        "bookings",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=True),
        sa.Column("customer_name", sa.String(length=150), nullable=False, server_default=""),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("phone_number", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("address_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("location_lat", sa.Float(), nullable=True),
        sa.Column("location_lng", sa.Float(), nullable=True),
        sa.Column("maps_url", sa.Text(), nullable=True),
        sa.Column("location_source", sa.String(length=24), nullable=False, server_default="manual"),
        sa.Column("area", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("serviceability", sa.String(length=24), nullable=False, server_default="UNKNOWN"),
        sa.Column("headcount", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("event_date", sa.String(length=10), nullable=False, server_default=""),
        sa.Column("time_slot", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING_DISPATCH"),
        sa.Column("driver_id", sa.String(length=36), nullable=True),
        sa.Column(
            "needs_intervention", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("admin_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("customer_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_offer_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_bookings_reference"), "bookings", ["reference"], unique=True)
    op.create_index(op.f("ix_bookings_business_id"), "bookings", ["business_id"], unique=False)
    op.create_index(op.f("ix_bookings_customer_id"), "bookings", ["customer_id"], unique=False)
    op.create_index(
        op.f("ix_bookings_conversation_id"), "bookings", ["conversation_id"], unique=False
    )
    op.create_index(op.f("ix_bookings_status"), "bookings", ["status"], unique=False)
    op.create_index(op.f("ix_bookings_driver_id"), "bookings", ["driver_id"], unique=False)
    op.create_index(
        op.f("ix_bookings_needs_intervention"),
        "bookings",
        ["needs_intervention"],
        unique=False,
    )
    op.create_index(
        "ix_bookings_status_date", "bookings", ["status", "event_date"], unique=False
    )
    op.create_index(
        "ix_bookings_business_created", "bookings", ["business_id", "created_at"], unique=False
    )

    op.create_table(
        "dispatch_offers",
        sa.Column("booking_id", sa.String(length=36), nullable=False),
        sa.Column("driver_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("channel", sa.String(length=24), nullable=False, server_default="portal"),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("response_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("booking_id", "driver_id", name="uq_offer_booking_driver"),
    )
    op.create_index(
        op.f("ix_dispatch_offers_booking_id"), "dispatch_offers", ["booking_id"], unique=False
    )
    op.create_index(
        op.f("ix_dispatch_offers_driver_id"), "dispatch_offers", ["driver_id"], unique=False
    )
    op.create_index(
        op.f("ix_dispatch_offers_status"), "dispatch_offers", ["status"], unique=False
    )
    op.create_index(
        "ix_offers_driver_status", "dispatch_offers", ["driver_id", "status"], unique=False
    )

    op.create_table(
        "booking_notifications",
        sa.Column("booking_id", sa.String(length=36), nullable=True),
        sa.Column("recipient_type", sa.String(length=24), nullable=False, server_default="customer"),
        sa.Column("recipient", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("channel", sa.String(length=24), nullable=False, server_default="whatsapp"),
        sa.Column("purpose", sa.String(length=48), nullable=False, server_default="update"),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="QUEUED"),
        sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_booking_notifications_booking_id"),
        "booking_notifications",
        ["booking_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_booking_notifications_status"),
        "booking_notifications",
        ["status"],
        unique=False,
    )

    op.create_table(
        "booking_events",
        sa.Column("booking_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("actor_type", sa.String(length=24), nullable=False, server_default="system"),
        sa.Column("actor_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_booking_events_booking_id"), "booking_events", ["booking_id"], unique=False
    )
    op.create_index(
        op.f("ix_booking_events_event_type"), "booking_events", ["event_type"], unique=False
    )
    op.create_index(
        "ix_booking_events_booking_created",
        "booking_events",
        ["booking_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("booking_events")
    op.drop_table("booking_notifications")
    op.drop_table("dispatch_offers")
    op.drop_table("bookings")
    op.drop_table("driver_sessions")
    op.drop_table("drivers")
