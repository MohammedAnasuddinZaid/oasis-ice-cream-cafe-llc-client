"""Health, liveness, and readiness endpoints.

`/health` is a lightweight compatibility alias for liveness. Readiness checks
dependencies required to serve requests (currently database connectivity).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db.session import get_db

router = APIRouter(tags=["health"])


def _live_payload() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health")
def health() -> dict[str, str]:
    """Lightweight process health check; does not report dependency readiness."""
    return _live_payload()


@router.get("/health/live")
def live() -> dict[str, str]:
    return _live_payload()


@router.get("/health/ready")
def ready(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    checks: dict[str, str] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "unavailable"
    healthy = checks["database"] == "ok"
    payload = {
        "status": "ok" if healthy else "unavailable",
        "checks": checks,
        "mode": {"whatsapp": settings.whatsapp_mode, "ai": settings.ai_provider},
    }
    return JSONResponse(status_code=200 if healthy else 503, content=payload)
