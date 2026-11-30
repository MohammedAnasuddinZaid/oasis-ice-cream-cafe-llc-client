"""Knowledge-gap tracking for continuous admin improvement.

When the assistant cannot ground an answer in configured knowledge, the question
is recorded (deduplicated and counted) so staff can see what customers ask that
the shop has not documented yet.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class KnowledgeGap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_gaps"
    __table_args__ = (
        UniqueConstraint("business_id", "question_key", name="uq_knowledge_gap_business_key"),
        Index(
            "ix_knowledge_gaps_business_resolved_last",
            "business_id",
            "resolved",
            "last_asked_at",
        ),
    )

    business_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    question_key: Mapped[str] = mapped_column(String(64), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    first_asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
