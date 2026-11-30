"""dynamic ai admin fields

Revision ID: 7b9f2c1a4d10
Revises: 0a6a1ff5bf1d
Create Date: 2026-11-30 23:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "7b9f2c1a4d10"
down_revision = "0a6a1ff5bf1d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("business_settings", sa.Column("bot_name", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("business_settings", sa.Column("brand_voice", sa.String(length=120), nullable=False, server_default="warm and friendly"))
    op.add_column("business_settings", sa.Column("response_detail_level", sa.String(length=32), nullable=False, server_default="balanced"))
    op.add_column("business_settings", sa.Column("fallback_escalation_message", sa.Text(), nullable=False, server_default=""))
    op.add_column("business_settings", sa.Column("custom_business_rules", sa.Text(), nullable=False, server_default=""))

    op.create_table(
        "knowledge_articles",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False, server_default="general"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("keywords", sa.Text(), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_knowledge_articles_business_id"), "knowledge_articles", ["business_id"], unique=False)

    op.create_table(
        "buzzword_aliases",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("trigger_phrase", sa.String(length=200), nullable=False),
        sa.Column("canonical_term", sa.String(length=200), nullable=False),
        sa.Column("target_type", sa.String(length=40), nullable=False, server_default="product"),
        sa.Column("target_id", sa.String(length=36), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_buzzword_aliases_business_id"), "buzzword_aliases", ["business_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_buzzword_aliases_business_id"), table_name="buzzword_aliases")
    op.drop_table("buzzword_aliases")
    op.drop_index(op.f("ix_knowledge_articles_business_id"), table_name="knowledge_articles")
    op.drop_table("knowledge_articles")
    op.drop_column("business_settings", "custom_business_rules")
    op.drop_column("business_settings", "fallback_escalation_message")
    op.drop_column("business_settings", "response_detail_level")
    op.drop_column("business_settings", "brand_voice")
    op.drop_column("business_settings", "bot_name")
