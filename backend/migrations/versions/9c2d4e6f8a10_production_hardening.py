"""production hardening: cache version, ordering pause, hot-path indexes

Revision ID: 9c2d4e6f8a10
Revises: 7b9f2c1a4d10
Create Date: 2026-12-01 12:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9c2d4e6f8a10"
down_revision = "7b9f2c1a4d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "businesses",
        sa.Column("knowledge_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "business_settings",
        sa.Column("accepting_orders", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "business_settings",
        sa.Column("pause_message", sa.Text(), nullable=False, server_default=""),
    )

    op.create_index(
        "ix_orders_business_status_created", "orders", ["business_id", "status", "created_at"]
    )
    op.create_index(
        "ix_orders_customer_confirmed", "orders", ["customer_id", "confirmed_at"]
    )
    op.create_index(
        "ix_checkouts_customer_status_created",
        "checkouts",
        ["customer_id", "status", "created_at"],
    )
    op.create_index(
        "ix_messages_conversation_created", "messages", ["conversation_id", "created_at"]
    )
    op.create_index(
        "ix_conversations_business_handoff", "conversations", ["business_id", "handoff_status"]
    )
    op.create_index("ix_products_business_active", "products", ["business_id", "active"])


def downgrade() -> None:
    op.drop_index("ix_products_business_active", table_name="products")
    op.drop_index("ix_conversations_business_handoff", table_name="conversations")
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_index("ix_checkouts_customer_status_created", table_name="checkouts")
    op.drop_index("ix_orders_customer_confirmed", table_name="orders")
    op.drop_index("ix_orders_business_status_created", table_name="orders")
    op.drop_column("business_settings", "pause_message")
    op.drop_column("business_settings", "accepting_orders")
    op.drop_column("businesses", "knowledge_version")
