"""Administrator authentication: Argon2 hashes, DB sessions, CSRF, login throttling."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db.base import as_utc, utcnow
from backend.app.db.models.platform import AdminSession, AdminUser
from backend.app.db.session import get_db
from backend.app.errors import Forbidden, InvalidInput, Unauthorized

_session = PasswordHasher()
SESSION_COOKIE = "frosty_session"
CSRF_COOKIE = "frosty_csrf"


@dataclass
class _Attempts:
    failures: dict[str, tuple[int, float]]


_attempts = _Attempts({})
_attempts_lock = threading.Lock()


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise InvalidInput("Password must be at least 12 characters")
    return _session.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _session.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_admin(db: Session, *, email: str, password: str, full_name: str = "") -> AdminUser:
    email = email.strip().lower()
    if "@" not in email:
        raise InvalidInput("A valid admin email is required")
    if db.scalar(select(AdminUser).where(AdminUser.email == email)):
        raise InvalidInput("An administrator with that email already exists")
    admin = AdminUser(email=email, password_hash=hash_password(password), full_name=full_name[:150])
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def _throttle_check(email: str, settings: Settings) -> None:
    with _attempts_lock:
        entry = _attempts.failures.get(email)
        if entry and entry[0] >= settings.admin_login_max_attempts:
            elapsed = time.time() - entry[1]
            if elapsed < settings.admin_login_lockout_minutes * 60:
                raise Unauthorized("Too many failed login attempts. Try again later.")
            _attempts.failures.pop(email, None)


def _throttle_fail(email: str) -> None:
    with _attempts_lock:
        count, _ = _attempts.failures.get(email, (0, time.time()))
        _attempts.failures[email] = (count + 1, time.time())


def login(db: Session, email: str, password: str, settings: Settings) -> tuple[str, str]:
    email = email.strip().lower()
    _throttle_check(email, settings)
    admin = db.scalar(select(AdminUser).where(AdminUser.email == email, AdminUser.active.is_(True)))
    if admin is None or not verify_password(admin.password_hash, password):
        _throttle_fail(email)
        raise Unauthorized("Invalid email or password")
    with _attempts_lock:
        _attempts.failures.pop(email, None)
    token = secrets.token_urlsafe(32)
    session = AdminSession(
        admin_id=admin.id,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=utcnow() + timedelta(hours=settings.admin_session_ttl_hours),
    )
    admin.last_login_at = utcnow()
    db.add(session)
    db.commit()
    csrf = hmac.new(
        settings.secret_key.get_secret_value().encode(), token.encode(), hashlib.sha256
    ).hexdigest()
    return token, csrf


def session_from_token(db: Session, token: str | None) -> AdminSession | None:
    if not token:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    session = db.scalar(select(AdminSession).where(AdminSession.token_hash == digest))
    if session is None or session.revoked_at or as_utc(session.expires_at) < utcnow():
        return None
    return session


def logout(db: Session, token: str | None) -> None:
    session = session_from_token(db, token)
    if session:
        session.revoked_at = utcnow()
        db.commit()


def csrf_for_token(token: str, settings: Settings) -> str:
    return hmac.new(
        settings.secret_key.get_secret_value().encode(), token.encode(), hashlib.sha256
    ).hexdigest()


def require_csrf(request: Request, settings: Settings = Depends(get_settings)) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    token = request.cookies.get(SESSION_COOKIE, "")
    supplied = request.headers.get("X-CSRF-Token", "")
    expected = csrf_for_token(token, settings)
    if not token or not hmac.compare_digest(supplied, expected):
        raise Forbidden("CSRF token is missing or invalid")


def require_admin(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdminUser:
    session = session_from_token(db, request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise Unauthorized("Administrator session is missing or expired")
    admin = db.get(AdminUser, session.admin_id)
    if admin is None or not admin.active:
        raise Unauthorized("Administrator account is not active")
    return admin
