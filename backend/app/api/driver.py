"""Driver portal JSON API: accept or reject van-booking jobs on the road."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.app.ai.transcription import ALLOWED_AUDIO_TYPES, build_transcriber
from backend.app.bookings import ops
from backend.app.bookings import service as bookings
from backend.app.bookings.report_parsing import parse_report_transcript
from backend.app.config import Settings, get_settings
from backend.app.db.models.booking import Driver
from backend.app.db.session import get_db
from backend.app.errors import AppError, ConfigurationError, ProviderError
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
        "availability": ops.availability_out(driver),
        "csrf": csrf_for_token(token, settings),
    }


@router.post("/availability")
def set_my_availability(
    payload: dict = Body(default_factory=dict),
    driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    status = str(payload.get("status") or "").strip().upper()
    if status == "SUSPENDED":
        raise HTTPException(
            status_code=403, detail="Only the Oasis team can suspend a driver account"
        )
    try:
        return ops.set_availability(
            db,
            driver,
            status,
            note=str(payload.get("note") or ""),
            actor_type="driver",
            actor_id=driver.id,
        )
    except AppError as exc:
        raise _app_error(exc) from exc


@router.get("/jobs")
def driver_jobs(driver: Driver = Depends(require_driver), db: Session = Depends(get_db)) -> dict:
    jobs = bookings.driver_jobs(db, driver.id)
    for job in jobs:
        report = ops.report_for_booking(db, job["id"])
        job["report"] = (
            {
                "id": report.id,
                "status": report.status,
                "version": report.version,
                "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
            }
            if report is not None
            else None
        )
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


def _own_report(db: Session, driver: Driver, booking_id: str):
    report = ops.report_for_booking(db, booking_id)
    if report is None:
        raise HTTPException(status_code=404, detail="No report for this job yet")
    if report.driver_id != driver.id:
        raise HTTPException(status_code=403, detail="This report is not yours")
    return report


@router.get("/reports")
def my_reports(driver: Driver = Depends(require_driver), db: Session = Depends(get_db)) -> dict:
    from sqlalchemy import select

    from backend.app.db.models.ops import ServiceReport

    reports = db.scalars(
        select(ServiceReport)
        .where(ServiceReport.driver_id == driver.id)
        .order_by(ServiceReport.created_at.desc())
    ).all()
    return {"items": [ops.report_out(db, report) for report in reports]}


@router.get("/bookings/{booking_id}/report")
def get_my_report(
    booking_id: str, driver: Driver = Depends(require_driver), db: Session = Depends(get_db)
) -> dict:
    report = _own_report(db, driver, booking_id)
    return {
        "report": ops.report_out(db, report),
        "corrections": ops.corrections_for(db, report.id),
    }


@router.post("/bookings/{booking_id}/report")
def submit_my_report(
    booking_id: str,
    payload: dict = Body(default_factory=dict),
    driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    try:
        report = ops.submit_service_report(
            db,
            driver,
            booking_id,
            payload,
            voice_transcript=str(payload.get("voice_transcript") or ""),
            voice_provider=str(payload.get("voice_provider") or ""),
        )
    except AppError as exc:
        raise _app_error(exc) from exc
    return {"status": "submitted", "report": ops.report_out(db, report)}


@router.post("/bookings/{booking_id}/report/correct")
def correct_my_report(
    booking_id: str,
    payload: dict = Body(default_factory=dict),
    driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    report = _own_report(db, driver, booking_id)
    try:
        updated = ops.correct_service_report(
            db, report, payload, actor_type="driver", actor_id=driver.id
        )
    except AppError as exc:
        raise _app_error(exc) from exc
    return {"status": "corrected", "report": ops.report_out(db, updated)}


@router.post("/reports/parse")
def parse_spoken_report(
    payload: dict = Body(default_factory=dict),
    _driver: Driver = Depends(require_driver),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    """Propose fields from a transcript the browser recognised on the device.

    Nothing is persisted here; the driver still reviews and confirms.
    """
    return {"suggested": parse_report_transcript(str(payload.get("text") or ""))}


@router.post("/transcribe")
async def transcribe_report(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
    hint: str | None = Form(default=None),
    _driver: Driver = Depends(require_driver),
    settings: Settings = Depends(get_settings),
    _csrf=Depends(require_driver_csrf),
) -> dict:
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported audio type")
    audio = await file.read()
    if not audio:
        raise HTTPException(status_code=400, detail="Empty audio upload")
    if len(audio) > settings.transcription_max_bytes:
        raise HTTPException(status_code=413, detail="Audio file is too large")

    transcriber = None
    try:
        transcriber = build_transcriber(settings)
    except ConfigurationError as exc:
        raise HTTPException(status_code=503, detail=exc.message) from exc
    if transcriber is None:
        raise HTTPException(
            status_code=503,
            detail="Voice transcription is not configured. Please type the report.",
        )
    try:
        transcript = await run_in_threadpool(
            transcriber.transcribe,
            audio,
            filename=file.filename or "report.webm",
            content_type=content_type or "application/octet-stream",
            language=language or settings.transcription_language,
            hint=hint,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc

    return {
        "transcript": transcript.text,
        "provider": transcript.provider,
        "simulated": transcript.simulated,
        "suggested": parse_report_transcript(transcript.text),
    }
