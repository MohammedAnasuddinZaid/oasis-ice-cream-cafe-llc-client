"""Driver portal authentication.

Deliberately separate from the administrator session so a driver phone or
tablet can be signed in on the van without touching staff credentials.
"""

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
from backend.app.db.models.booking import Driver, DriverSession
from backend.app.db.session import get_db
from backend.app.errors import Forbidden, InvalidInput, Unauthorized

_session = PasswordHasher()
DRIVER_COOKIE = "oasis_driver"
DRIVER_CSRF_COOKIE = "oasis_driver_csrf"
DRIVER_SESSION_TTL_HOURS = 30 * 24


@dataclass
class _Attempts:
    failures: dict[str, tuple[int, float]]


_attempts = _Attempts({})
_attempts_lock = threading.Lock()


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise InvalidInput("Driver password must be at least 8 characters")
    return _session.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _session.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_driver(
    db: Session,
    *,
    business_id: str,
    name: str,
    phone: str,
    password: str,
    email: str | None = None,
    vehicle_label: str = "",
    service_areas: list[str] | None = None,
) -> Driver:
    phone = phone.strip()
    if db.scalar(
        select(Driver).where(Driver.business_id == business_id, Driver.phone == phone)
    ):
        raise InvalidInput("A driver with that phone already exists")
    driver = Driver(
        business_id=business_id,
        name=name.strip()[:150],
        phone=phone,
        email=(email or None),
        password_hash=hash_password(password),
        vehicle_label=vehicle_label[:120],
        service_areas=list(service_areas or []),
    )
    db.add(driver)
    db.commit()
    db.refresh(driver)
    return driver


def _throttle_check(phone: str) -> None:
    with _attempts_lock:
        entry = _attempts.failures.get(phone)
        if entry and entry[0] >= 8:
            if time.time() - entry[1] < 15 * 60:
                raise Unauthorized("Too many failed login attempts. Try again shortly.")
            _attempts.failures.pop(phone, None)


def _throttle_fail(phone: str) -> None:
    with _attempts_lock:
        count, _ = _attempts.failures.get(phone, (0, time.time()))
        _attempts.failures[phone] = (count + 1, time.time())


def login(db: Session, phone: str, password: str, settings: Settings) -> tuple[str, str]:
    phone = phone.strip()
    _throttle_check(phone)
    driver = db.scalar(
        select(Driver).where(Driver.phone == phone, Driver.active.is_(True))
    )
    if driver is None or not verify_password(driver.password_hash, password):
        _throttle_fail(phone)
        raise Unauthorized("Invalid phone or password")
    with _attempts_lock:
        _attempts.failures.pop(phone, None)
    token = secrets.token_urlsafe(32)
    session = DriverSession(
        driver_id=driver.id,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=utcnow() + timedelta(hours=DRIVER_SESSION_TTL_HOURS),
    )
    driver.last_login_at = utcnow()
    db.add(session)
    db.commit()
    csrf = hmac.new(
        settings.secret_key.get_secret_value().encode(), token.encode(), hashlib.sha256
    ).hexdigest()
    return token, csrf


def session_from_token(db: Session, token: str | None) -> DriverSession | None:
    if not token:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    session = db.scalar(select(DriverSession).where(DriverSession.token_hash == digest))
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


def require_driver_csrf(request: Request, settings: Settings = Depends(get_settings)) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    token = request.cookies.get(DRIVER_COOKIE, "")
    supplied = request.headers.get("X-CSRF-Token", "")
    expected = csrf_for_token(token, settings)
    if not token or not hmac.compare_digest(supplied, expected):
        raise Forbidden("CSRF token is missing or invalid")


def require_driver(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Driver:
    session = session_from_token(db, request.cookies.get(DRIVER_COOKIE))
    if session is None:
        raise Unauthorized("Driver session is missing or expired")
    driver = db.get(Driver, session.driver_id)
    if driver is None or not driver.active:
        raise Unauthorized("Driver account is not active")
    return driver
