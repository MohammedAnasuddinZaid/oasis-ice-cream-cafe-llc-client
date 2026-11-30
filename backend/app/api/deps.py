"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db.session import SessionLocal


def get_settings_dep() -> Settings:
    return get_settings()


def get_db_dep() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
