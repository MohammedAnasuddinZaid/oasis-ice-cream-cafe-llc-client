"""knowledge gaps for admin-driven continuous improvement

Revision ID: b2c3d4e5f6a7
Revises: 9c2d4e6f8a10
Create Date: 2026-12-01 13:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "b2c3d4e5f6a7"
down_revision = "9c2d4e6f8a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_gaps",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("question_key", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("first_asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "business_id", "question_key", name="uq_knowledge_gap_business_key"
        ),
    )
    op.create_index("ix_knowledge_gaps_business_id", "knowledge_gaps", ["business_id"])
    op.create_index(
        "ix_knowledge_gaps_business_resolved_last",
        "knowledge_gaps",
        ["business_id", "resolved", "last_asked_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_gaps_business_resolved_last", table_name="knowledge_gaps")
    op.drop_index("ix_knowledge_gaps_business_id", table_name="knowledge_gaps")
    op.drop_table("knowledge_gaps")
