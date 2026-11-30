"""Administrative audit helper."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.db.models.platform import AdminUser, AuditLog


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
