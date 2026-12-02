"""Driver portal JSON API: accept or reject van-booking jobs on the road."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from backend.app.bookings import service as bookings
from backend.app.config import Settings, get_settings
from backend.app.db.models.booking import Driver
from backend.app.db.session import get_db
from backend.app.errors import AppError
from backend.app.security.driver_auth import (
    DRIVER_COOKIE,
    DRIVER_CSRF_COOKIE,
    csrf_for_token,
    login,
    logout,
    require_driver,
    require_driver_csrf,
)

router = APIRouter(prefix="/api/driver", tags=["driver"])


def _app_error(exc: AppError) -> HTTPException:
    return HTTPException(status_code=exc.http_status, detail=exc.message)


@router.post("/login")
def driver_login(
    response: Response,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    phone = str(payload.get("phone") or "").strip()
    password = str(payload.get("password") or "")
    try:
        token, csrf = login(db, phone, password, settings)
    except AppError as exc:
        raise _app_error(exc) from exc
    response.set_cookie(
        DRIVER_COOKIE,
        token,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=30 * 24 * 3600,
        path="/",
    )
    response.set_cookie(
        DRIVER_CSRF_COOKIE,
        csrf,
        httponly=False,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )
    return {"status": "ok"}


@router.post("/logout")
def driver_logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _driver: Driver = Depends(require_driver),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    logout(db, request.cookies.get(DRIVER_COOKIE))
    response.delete_cookie(DRIVER_COOKIE, path="/")
    response.delete_cookie(DRIVER_CSRF_COOKIE, path="/")
    return {"status": "ok"}


@router.get("/me")
def driver_me(request: Request, driver: Driver = Depends(require_driver)) -> dict:
    token = request.cookies.get(DRIVER_COOKIE, "")
    settings = get_settings()
    return {
        **bookings.driver_out(driver),
        "csrf": csrf_for_token(token, settings),
    }


@router.get("/jobs")
def driver_jobs(driver: Driver = Depends(require_driver), db: Session = Depends(get_db)) -> dict:
    jobs = bookings.driver_jobs(db, driver.id)
    offers = [job for job in jobs if job.get("offer_status") == "PENDING"]
    confirmed = [
        job
        for job in jobs
        if job.get("driver_id") == driver.id
        and job.get("status") in {bookings.CONFIRMED, bookings.COMPLETED}
        and job.get("offer_status") == "ACCEPTED"
    ]
    history = [
        job for job in jobs if job.get("offer_status") in {"REJECTED", "CANCELLED"}
    ]
    return {"offers": offers, "confirmed": confirmed, "history": history}


@router.post("/jobs/{offer_id}/accept")
def accept_job(
    offer_id: str,
    payload: dict = Body(default_factory=dict),
    driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    offer = bookings.get_offer(db, offer_id)
    if offer is None or offer.driver_id != driver.id:
        raise HTTPException(status_code=404, detail="Job not found for this driver")
    if offer.status != "PENDING":
        raise HTTPException(status_code=400, detail="This job offer is no longer open")
    note = str(payload.get("note") or "")
    try:
        booking = bookings.driver_accept(
            db, settings, offer.booking_id, driver.id, note=note, provider=None
        )
    except AppError as exc:
        raise _app_error(exc) from exc
    return {"status": "accepted", "booking": bookings.booking_out(db, booking)}


@router.post("/jobs/{offer_id}/reject")
def reject_job(
    offer_id: str,
    payload: dict = Body(default_factory=dict),
    driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    offer = bookings.get_offer(db, offer_id)
    if offer is None or offer.driver_id != driver.id:
        raise HTTPException(status_code=404, detail="Job not found for this driver")
    if offer.status != "PENDING":
        raise HTTPException(status_code=400, detail="This job offer is no longer open")
    note = str(payload.get("note") or "")
    try:
        outcome = bookings.driver_reject(
            db, settings, offer.booking_id, driver.id, note=note, provider=None
        )
    except AppError as exc:
        raise _app_error(exc) from exc
    return {"status": "rejected", "booking": bookings.booking_out(db, outcome.booking)}
