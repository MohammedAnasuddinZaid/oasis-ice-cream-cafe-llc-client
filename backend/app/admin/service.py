"""Administrative audit helper."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.db.models.business import Business
from backend.app.db.models.platform import AdminUser, AuditLog


def bump_knowledge_version(db: Session, business_id: str) -> None:
    """Mark shop knowledge as changed for every worker.

    Call this inside the same transaction as the mutation. The CAG cache compares
    the snapshot against this value, so a worker that did not handle the admin
    request still notices the edit.
    """
    business = db.get(Business, business_id)
    if business is not None:
        business.knowledge_version = int(business.knowledge_version or 0) + 1


def audit(
    db: Session,
    admin: AdminUser,
    action: str,
    *,
    target_type: str = "",
    target_id: str = "",
    metadata: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            business_id=None,
            actor_type="admin",
            actor_id=admin.id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=metadata or {},
        )
    )
    db.commit()
