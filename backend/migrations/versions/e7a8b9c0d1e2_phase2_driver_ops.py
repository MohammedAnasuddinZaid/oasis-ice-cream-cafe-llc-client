"""driver availability and service-completion reports

Revision ID: e7a8b9c0d1e2
Revises: d5e6f7a8b9c0
Create Date: 2026-12-03 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e7a8b9c0d1e2"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "drivers",
        sa.Column(
            "availability_status",
            sa.String(length=24),
            nullable=False,
            server_default="AVAILABLE",
        ),
    )
    op.add_column(
        "drivers", sa.Column("availability_updated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("drivers", sa.Column("last_location_lat", sa.Float(), nullable=True))
    op.add_column("drivers", sa.Column("last_location_lng", sa.Float(), nullable=True))
    op.add_column(
        "drivers", sa.Column("last_location_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        op.f("ix_drivers_availability_status"),
        "drivers",
        ["availability_status"],
        unique=False,
    )

    op.create_table(
        "driver_availability_events",
        sa.Column("driver_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("previous_status", sa.String(length=24), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("actor_type", sa.String(length=24), nullable=False, server_default="driver"),
        sa.Column("actor_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_driver_availability_events_driver_id"),
        "driver_availability_events",
        ["driver_id"],
        unique=False,
    )
    op.create_index(
        "ix_availability_driver_created",
        "driver_availability_events",
        ["driver_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "service_reports",
        sa.Column("booking_id", sa.String(length=36), nullable=False),
        sa.Column("driver_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="SUBMITTED"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("exception_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("service_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("service_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("voice_transcript", sa.Text(), nullable=False, server_default=""),
        sa.Column("voice_provider", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("booking_id", name="uq_service_report_booking"),
    )
    op.create_index(
        op.f("ix_service_reports_booking_id"), "service_reports", ["booking_id"], unique=False
    )
    op.create_index(
        op.f("ix_service_reports_driver_id"), "service_reports", ["driver_id"], unique=False
    )
    op.create_index(
        op.f("ix_service_reports_status"), "service_reports", ["status"], unique=False
    )
    op.create_index(
        "ix_service_reports_driver_created",
        "service_reports",
        ["driver_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_service_reports_status_created",
        "service_reports",
        ["status", "created_at"],
        unique=False,
    )

    op.create_table(
        "service_report_lines",
        sa.Column("report_id", sa.String(length=36), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("quantity", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["service_reports.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_report_lines_report", "service_report_lines", ["report_id"], unique=False
    )

    op.create_table(
        "service_report_corrections",
        sa.Column("report_id", sa.String(length=36), nullable=False),
        sa.Column("actor_type", sa.String(length=24), nullable=False, server_default="driver"),
        sa.Column("actor_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("previous", sa.JSON(), nullable=False),
        sa.Column("new", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["service_reports.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_report_corrections_report",
        "service_report_corrections",
        ["report_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("service_report_corrections")
    op.drop_table("service_report_lines")
    op.drop_index("ix_service_reports_status_created", table_name="service_reports")
    op.drop_index("ix_service_reports_driver_created", table_name="service_reports")
    op.drop_index(op.f("ix_service_reports_status"), table_name="service_reports")
    op.drop_index(op.f("ix_service_reports_driver_id"), table_name="service_reports")
    op.drop_index(op.f("ix_service_reports_booking_id"), table_name="service_reports")
    op.drop_table("service_reports")
    op.drop_index("ix_availability_driver_created", table_name="driver_availability_events")
    op.drop_index(
        op.f("ix_driver_availability_events_driver_id"),
        table_name="driver_availability_events",
    )
    op.drop_table("driver_availability_events")
    op.drop_index(op.f("ix_drivers_availability_status"), table_name="drivers")
    op.drop_column("drivers", "last_location_at")
    op.drop_column("drivers", "last_location_lng")
    op.drop_column("drivers", "last_location_lat")
    op.drop_column("drivers", "availability_updated_at")
    op.drop_column("drivers", "availability_status")