"""Record and manage questions the assistant could not answer from knowledge."""

from __future__ import annotations

import hashlib
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.db.base import utcnow
from backend.app.db.models.knowledge import KnowledgeGap

_MIN_WORDS = 2
_MAX_QUESTION = 500
_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "do",
    "does",
    "for",
    "i",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "please",
    "the",
    "to",
    "u",
    "you",
    "your",
}


def _clean(question: str) -> str:
    text = re.sub(r"\s+", " ", (question or "").strip())
    return text[:_MAX_QUESTION]


def _key(text: str) -> str:
    normalized = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _capturable(text: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOPWORDS]
    if len(words) < _MIN_WORDS:
        return False
    # Avoid storing keyboard mashing or emoji-only turns.
    letters = re.sub(r"[^a-z]", "", text.lower())
    return len(letters) >= 4


def record_gap(db: Session, business_id: str, question: str) -> KnowledgeGap | None:
    """Upsert a knowledge gap. Never raises for customer-caused input."""
    cleaned = _clean(question)
    if not _capturable(cleaned):
        return None
    key = _key(cleaned)
    row = db.scalar(
        select(KnowledgeGap).where(
            KnowledgeGap.business_id == business_id,
            KnowledgeGap.question_key == key,
        )
    )
    if row is not None:
        row.occurrences = int(row.occurrences or 0) + 1
        row.last_asked_at = utcnow()
        row.resolved = False
        row.question = cleaned
    else:
        row = KnowledgeGap(
            business_id=business_id,
            question_key=key,
            question=cleaned,
            occurrences=1,
            resolved=False,
            first_asked_at=utcnow(),
            last_asked_at=utcnow(),
        )
        db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Another worker inserted the same gap concurrently: count it instead.
        db.rollback()
        row = db.scalar(
            select(KnowledgeGap).where(
                KnowledgeGap.business_id == business_id,
                KnowledgeGap.question_key == key,
            )
        )
        if row is not None:
            row.occurrences = int(row.occurrences or 0) + 1
            row.last_asked_at = utcnow()
            row.resolved = False
            db.commit()
    return row


def list_gaps(
    db: Session,
    business_id: str,
    *,
    include_resolved: bool = False,
    limit: int = 50,
) -> list[KnowledgeGap]:
    stmt = select(KnowledgeGap).where(KnowledgeGap.business_id == business_id)
    if not include_resolved:
        stmt = stmt.where(KnowledgeGap.resolved.is_(False))
    return list(
        db.scalars(
            stmt.order_by(KnowledgeGap.last_asked_at.desc()).limit(max(1, min(limit, 200)))
        ).all()
    )


def set_resolved(db: Session, gap: KnowledgeGap, resolved: bool) -> KnowledgeGap:
    gap.resolved = resolved
    db.commit()
    db.refresh(gap)
    return gap
