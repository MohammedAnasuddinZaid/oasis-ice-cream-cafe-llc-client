"""Driver availability, service-completion reports and operational analytics.

All writes here are server-authoritative: the driver portal, the admin console
and the analytics endpoints share these functions so a status shown in the UI
always matches the database. Voice input only proposes fields; this module is
the only place a report is persisted.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.bookings.report_parsing import REPORT_UNITS
from backend.app.db.base import as_utc, utcnow
from backend.app.db.models.booking import Booking, DispatchOffer, Driver
from backend.app.db.models.ops import (
    DriverAvailabilityEvent,
    ServiceReport,
    ServiceReportCorrection,
    ServiceReportLine,
)
from backend.app.errors import Forbidden, InvalidInput, NotFound

AVAILABILITY_STATUSES = ("AVAILABLE", "BUSY", "UNAVAILABLE", "OFF_SHIFT", "SUSPENDED")
REPORT_STATUSES = ("SUBMITTED", "REVIEWED")
MAX_QUANTITY = Decimal("100000")
MAX_NOTE = 2000

_ACTIVE = ("PENDING_DISPATCH", "OFFERED", "AWAITING_CUSTOMER", "CONFIRMED", "RESCHEDULE_REQUESTED")
_CLOSED = ("CANCELLED", "COMPLETED")


def _today() -> date:
    return utcnow().date()


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidInput("Dates must use YYYY-MM-DD") from exc


# ------------------------------------------------------------------ availability


def set_availability(
    db: Session,
    driver: Driver,
    status: str,
    *,
    note: str = "",
    actor_type: str = "driver",
    actor_id: str = "",
) -> dict[str, Any]:
    status = status.strip().upper()
    if status not in AVAILABILITY_STATUSES:
        raise InvalidInput("Unknown availability status")

    upcoming = db.scalar(
        select(Booking)
        .where(
            Booking.driver_id == driver.id,
            Booking.status == "CONFIRMED",
            Booking.event_date >= _today().isoformat(),
        )
        .limit(1)
    )
    if upcoming is not None and status in {"UNAVAILABLE", "OFF_SHIFT"}:
        # Do not let a driver silently abandon a confirmed job.
        raise InvalidInput(
            "You have a confirmed job coming up. Ask the Oasis team to reassign it "
            "before going unavailable."
        )

    previous = driver.availability_status
    driver.availability_status = status
    driver.availability_updated_at = utcnow()
    db.add(
        DriverAvailabilityEvent(
            driver_id=driver.id,
            status=status,
            previous_status=previous,
            note=note[:MAX_NOTE],
            actor_type=actor_type,
            actor_id=actor_id[:128],
        )
    )
    db.commit()
    db.refresh(driver)
    return availability_out(driver)


def availability_out(driver: Driver) -> dict[str, Any]:
    return {
        "status": driver.availability_status,
        "updated_at": (
            driver.availability_updated_at.isoformat()
            if driver.availability_updated_at
            else None
        ),
        "last_location": (
            {
                "lat": driver.last_location_lat,
                "lng": driver.last_location_lng,
                "at": driver.last_location_at.isoformat() if driver.last_location_at else None,
            }
            if driver.last_location_lat is not None and driver.last_location_lng is not None
            else None
        ),
    }


def availability_history(db: Session, driver_id: str, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(DriverAvailabilityEvent)
        .where(DriverAvailabilityEvent.driver_id == driver_id)
        .order_by(DriverAvailabilityEvent.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "status": row.status,
            "previous_status": row.previous_status,
            "note": row.note,
            "actor_type": row.actor_type,
            "actor_id": row.actor_id,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


# --------------------------------------------------------------- service reports


def _clean_lines(lines: Any) -> list[dict[str, Any]]:
    if not isinstance(lines, list) or not lines:
        raise InvalidInput("Add at least one quantity and unit")
    if len(lines) > 20:
        raise InvalidInput("Too many report lines")

    cleaned: list[dict[str, Any]] = []
    for raw in lines:
        if not isinstance(raw, dict):
            raise InvalidInput("Each report line must be an object")
        unit = str(raw.get("unit") or "").strip().lower()
        if unit not in REPORT_UNITS:
            raise InvalidInput(
                "Unsupported unit. Use one of: " + ", ".join(REPORT_UNITS)
            )
        try:
            quantity = Decimal(str(raw.get("quantity")))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise InvalidInput("Quantities must be numbers") from exc
        if quantity <= 0:
            raise InvalidInput("Quantities must be greater than zero")
        if quantity > MAX_QUANTITY:
            raise InvalidInput("Quantity is too large")
        cleaned.append(
            {
                "label": str(raw.get("label") or "").strip()[:120],
                "quantity": quantity.quantize(Decimal("0.01")),
                "unit": unit,
            }
        )
    return cleaned


def report_lines(db: Session, report: ServiceReport) -> list[ServiceReportLine]:
    return list(
        db.scalars(
            select(ServiceReportLine)
            .where(ServiceReportLine.report_id == report.id)
            .order_by(ServiceReportLine.created_at.asc())
        ).all()
    )


def report_out(db: Session, report: ServiceReport, *, booking: Booking | None = None) -> dict[str, Any]:
    booking = booking or db.get(Booking, report.booking_id)
    driver = db.get(Driver, report.driver_id)
    return {
        "id": report.id,
        "booking_id": report.booking_id,
        "booking_reference": booking.reference if booking else None,
        "driver_id": report.driver_id,
        "driver_name": driver.name if driver else None,
        "status": report.status,
        "notes": report.notes,
        "exception_note": report.exception_note,
        "service_started_at": (
            report.service_started_at.isoformat() if report.service_started_at else None
        ),
        "service_completed_at": (
            report.service_completed_at.isoformat() if report.service_completed_at else None
        ),
        "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
        "reviewed_at": report.reviewed_at.isoformat() if report.reviewed_at else None,
        "reviewed_by": report.reviewed_by,
        "version": report.version,
        "voice_transcript": report.voice_transcript,
        "voice_provider": report.voice_provider,
        "lines": [
            {
                "id": line.id,
                "label": line.label,
                "quantity": float(line.quantity),
                "unit": line.unit,
            }
            for line in report_lines(db, report)
        ],
    }


def report_for_booking(db: Session, booking_id: str) -> ServiceReport | None:
    return db.scalar(
        select(ServiceReport).where(ServiceReport.booking_id == booking_id)
    )


def submit_service_report(
    db: Session,
    driver: Driver,
    booking_id: str,
    payload: dict[str, Any],
    *,
    voice_transcript: str = "",
    voice_provider: str = "",
) -> ServiceReport:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise NotFound("Booking not found")
    if booking.driver_id != driver.id:
        raise Forbidden("This booking is not assigned to you")
    if booking.status != "CONFIRMED":
        raise InvalidInput("Only a confirmed job can be reported as completed")
    if not bool(payload.get("confirm")):
        raise InvalidInput("Confirm the report before submitting")
    if report_for_booking(db, booking_id) is not None:
        raise InvalidInput("A report already exists for this job")

    lines = _clean_lines(payload.get("lines"))
    report = ServiceReport(
        booking_id=booking.id,
        driver_id=driver.id,
        status="SUBMITTED",
        notes=str(payload.get("notes") or "")[:MAX_NOTE],
        exception_note=str(payload.get("exception_note") or "")[:MAX_NOTE],
        service_started_at=_coerce_dt(payload.get("service_started_at")),
        service_completed_at=_coerce_dt(payload.get("service_completed_at")),
        submitted_at=utcnow(),
        voice_transcript=voice_transcript[:5000],
        voice_provider=voice_provider[:32],
    )
    db.add(report)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise InvalidInput("A report already exists for this job") from exc

    for line in lines:
        db.add(
            ServiceReportLine(
                report_id=report.id,
                label=line["label"],
                quantity=line["quantity"],
                unit=line["unit"],
            )
        )

    booking.status = "COMPLETED"
    booking.completed_at = utcnow()
    if driver.availability_status == "BUSY":
        driver.availability_status = "AVAILABLE"
        driver.availability_updated_at = utcnow()
        db.add(
            DriverAvailabilityEvent(
                driver_id=driver.id,
                status="AVAILABLE",
                previous_status="BUSY",
                note="Service completed",
                actor_type="system",
                actor_id="",
            )
        )
    db.add(
        _booking_event(
            booking.id,
            "service_reported",
            actor_type="driver",
            actor_id=driver.id,
            details={
                "report_id": report.id,
                "lines": [
                    {"quantity": float(line["quantity"]), "unit": line["unit"]}
                    for line in lines
                ],
            },
        )
    )
    db.commit()
    db.refresh(report)
    return report


def correct_service_report(
    db: Session,
    report: ServiceReport,
    payload: dict[str, Any],
    *,
    actor_type: str,
    actor_id: str,
) -> ServiceReport:
    if report.status == "REVIEWED" and actor_type != "admin":
        raise InvalidInput("A reviewed report can only be corrected by an administrator")
    if not str(payload.get("reason") or "").strip():
        raise InvalidInput("Give a short reason for the correction")

    previous = report_out(db, report)
    lines = _clean_lines(payload.get("lines"))
    for existing_line in report_lines(db, report):
        db.delete(existing_line)
    db.flush()
    for new_line in lines:
        db.add(
            ServiceReportLine(
                report_id=report.id,
                label=new_line["label"],
                quantity=new_line["quantity"],
                unit=new_line["unit"],
            )
        )
    db.flush()
    report.notes = str(payload.get("notes") or report.notes)[:MAX_NOTE]
    report.exception_note = str(payload.get("exception_note") or report.exception_note)[:MAX_NOTE]
    if payload.get("service_started_at") is not None:
        report.service_started_at = _coerce_dt(payload.get("service_started_at"))
    if payload.get("service_completed_at") is not None:
        report.service_completed_at = _coerce_dt(payload.get("service_completed_at"))
    report.version += 1
    new = report_out(db, report)
    db.add(
        ServiceReportCorrection(
            report_id=report.id,
            actor_type=actor_type,
            actor_id=actor_id[:128],
            reason=str(payload.get("reason"))[:MAX_NOTE],
            previous=previous,
            new=new,
        )
    )
    db.add(
        _booking_event(
            report.booking_id,
            "service_report_corrected",
            actor_type=actor_type,
            actor_id=actor_id,
            details={"report_id": report.id, "version": report.version},
        )
    )
    db.commit()
    db.refresh(report)
    return report


def review_service_report(
    db: Session, report: ServiceReport, *, admin_id: str, note: str = ""
) -> ServiceReport:
    report.status = "REVIEWED"
    report.reviewed_at = utcnow()
    report.reviewed_by = admin_id[:128]
    if note:
        report.notes = (report.notes + "\n\nAdmin review: " + note)[:MAX_NOTE]
    db.add(
        _booking_event(
            report.booking_id,
            "service_report_reviewed",
            actor_type="admin",
            actor_id=admin_id,
            details={"report_id": report.id},
        )
    )
    db.commit()
    db.refresh(report)
    return report


def corrections_for(db: Session, report_id: str) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ServiceReportCorrection)
        .where(ServiceReportCorrection.report_id == report_id)
        .order_by(ServiceReportCorrection.created_at.asc())
    ).all()
    return [
        {
            "id": row.id,
            "actor_type": row.actor_type,
            "actor_id": row.actor_id,
            "reason": row.reason,
            "previous": row.previous,
            "new": row.new,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def _coerce_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return as_utc(value)
    try:
        return as_utc(datetime.fromisoformat(str(value)))
    except ValueError as exc:
        raise InvalidInput("Use ISO-8601 timestamps for service times") from exc


def _booking_event(
    booking_id: str,
    event_type: str,
    *,
    actor_type: str,
    actor_id: str,
    details: dict[str, Any],
) -> Any:
    from backend.app.db.models.booking import BookingEvent

    return BookingEvent(
        booking_id=booking_id,
        event_type=event_type,
        actor_type=actor_type,
        actor_id=actor_id[:128],
        details=details,
        created_at=utcnow(),
    )


# -------------------------------------------------------------------- analytics


def _range_filter(column: Any, date_from: date | None, date_to: date | None) -> Any:
    clauses = []
    if date_from is not None:
        clauses.append(column >= datetime(date_from.year, date_from.month, date_from.day, tzinfo=UTC))
    if date_to is not None:
        clauses.append(
            column
            < datetime(date_to.year, date_to.month, date_to.day, 23, 59, 59, 999999, tzinfo=UTC)
        )
    return clauses


def driver_stats(
    db: Session,
    driver_id: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    start, end = _date(date_from), _date(date_to)
    offer_query = select(DispatchOffer).where(DispatchOffer.driver_id == driver_id)
    for clause in _range_filter(DispatchOffer.created_at, start, end):
        offer_query = offer_query.where(clause)
    offers = list(db.scalars(offer_query).all())

    accepted = [o for o in offers if o.status == "ACCEPTED"]
    rejected = [o for o in offers if o.status == "REJECTED"]
    expired = [o for o in offers if o.status == "EXPIRED"]
    pending = [o for o in offers if o.status == "PENDING"]
    decided = accepted + rejected

    response_seconds = [
        (as_utc(o.responded_at) - as_utc(o.created_at)).total_seconds()
        for o in offers
        if o.responded_at is not None
    ]

    completed_query = select(Booking).where(
        Booking.driver_id == driver_id, Booking.status == "COMPLETED"
    )
    for clause in _range_filter(Booking.completed_at, start, end):
        completed_query = completed_query.where(clause)
    completed = list(db.scalars(completed_query).all())

    report_query = select(ServiceReport).where(ServiceReport.driver_id == driver_id)
    for clause in _range_filter(ServiceReport.submitted_at, start, end):
        report_query = report_query.where(clause)
    reports = list(db.scalars(report_query).all())
    reported_booking_ids = {r.booking_id for r in reports}

    missing = [b for b in completed if b.id not in reported_booking_ids]
    reviewed = [r for r in reports if r.status == "REVIEWED"]

    return {
        "driver_id": driver_id,
        "range": {"from": date_from, "to": date_to},
        "offers": len(offers),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "expired": len(expired),
        "pending": len(pending),
        "decided": len(decided),
        "acceptance_rate": (len(accepted) / len(decided)) if decided else None,
        "rejection_rate": (len(rejected) / len(decided)) if decided else None,
        "response_rate": (len(decided) / len(offers)) if offers else None,
        "average_response_seconds": (
            round(sum(response_seconds) / len(response_seconds), 1)
            if response_seconds
            else None
        ),
        "completed_services": len(completed),
        "reports_submitted": len(reports),
        "reports_reviewed": len(reviewed),
        "reports_missing": len(missing),
        "report_rate": (len(reports) / len(completed)) if completed else None,
        "small_sample": len(decided) < 5,
    }


def all_driver_stats(
    db: Session, *, date_from: str | None = None, date_to: str | None = None
) -> list[dict[str, Any]]:
    drivers = list(db.scalars(select(Driver).order_by(Driver.name.asc())).all())
    return [
        {"name": driver.name, **driver_stats(db, driver.id, date_from=date_from, date_to=date_to)}
        for driver in drivers
    ]


def dispatch_tower(db: Session) -> dict[str, Any]:
    today = _today().isoformat()
    counts: dict[str, int] = {}

    def count_bookings(*clauses: Any) -> int:
        query = select(func.count()).select_from(Booking)
        for clause in clauses:
            query = query.where(clause)
        return int(db.scalar(query) or 0)

    counts["upcoming"] = count_bookings(
        Booking.status.in_(_ACTIVE), Booking.event_date >= today
    )
    counts["unassigned"] = count_bookings(
        Booking.status.in_(("PENDING_DISPATCH", "RESCHEDULE_REQUESTED"))
    )
    counts["awaiting_driver"] = count_bookings(Booking.status == "OFFERED")
    counts["awaiting_customer"] = count_bookings(Booking.status == "AWAITING_CUSTOMER")
    counts["confirmed"] = count_bookings(Booking.status == "CONFIRMED")
    counts["active_services_today"] = count_bookings(
        Booking.status == "CONFIRMED", Booking.event_date == today
    )
    counts["needs_intervention"] = count_bookings(Booking.needs_intervention.is_(True))
    counts["completed"] = count_bookings(Booking.status == "COMPLETED")
    counts["cancelled"] = count_bookings(Booking.status == "CANCELLED")
    counts["rejected_offers"] = int(
        db.scalar(
            select(func.count())
            .select_from(DispatchOffer)
            .where(DispatchOffer.status == "REJECTED")
        )
        or 0
    )
    counts["expired_offers"] = int(
        db.scalar(
            select(func.count())
            .select_from(DispatchOffer)
            .where(DispatchOffer.status == "EXPIRED")
        )
        or 0
    )
    counts["reports_submitted"] = int(
        db.scalar(select(func.count()).select_from(ServiceReport)) or 0
    )
    counts["reports_awaiting_review"] = int(
        db.scalar(
            select(func.count())
            .select_from(ServiceReport)
            .where(ServiceReport.status == "SUBMITTED")
        )
        or 0
    )
    counts["missing_reports"] = int(
        db.scalar(
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.status == "COMPLETED",
                ~select(ServiceReport.id)
                .where(ServiceReport.booking_id == Booking.id)
                .exists(),
            )
        )
        or 0
    )
    counts["drivers_available"] = int(
        db.scalar(
            select(func.count())
            .select_from(Driver)
            .where(Driver.active.is_(True), Driver.availability_status == "AVAILABLE")
        )
        or 0
    )
    counts["drivers_busy"] = int(
        db.scalar(
            select(func.count())
            .select_from(Driver)
            .where(Driver.active.is_(True), Driver.availability_status == "BUSY")
        )
        or 0
    )
    return {"counts": counts, "as_of": utcnow().isoformat()}


def zone_analytics(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    start, end = _date(date_from), _date(date_to)
    query = select(
        Booking.area,
        func.count().label("requests"),
    ).group_by(Booking.area)
    for clause in _range_filter(Booking.created_at, start, end):
        query = query.where(clause)
    rows = db.execute(query).all()

    drivers = list(db.scalars(select(Driver).where(Driver.active.is_(True))).all())
    today = _today().isoformat()
    results: list[dict[str, Any]] = []
    for area, requests in rows:
        area = area or ""
        base = select(func.count()).select_from(Booking).where(
            Booking.area == area, Booking.status == "COMPLETED"
        )
        for clause in _range_filter(Booking.created_at, start, end):
            base = base.where(clause)
        completed = int(db.scalar(base) or 0)
        cancelled_query = (
            select(func.count())
            .select_from(Booking)
            .where(Booking.area == area, Booking.status == "CANCELLED")
        )
        for clause in _range_filter(Booking.created_at, start, end):
            cancelled_query = cancelled_query.where(clause)
        cancelled = int(db.scalar(cancelled_query) or 0)
        unassigned_query = (
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.area == area,
                Booking.status.in_(("PENDING_DISPATCH", "RESCHEDULE_REQUESTED")),
            )
        )
        for clause in _range_filter(Booking.created_at, start, end):
            unassigned_query = unassigned_query.where(clause)
        unassigned = int(db.scalar(unassigned_query) or 0)
        upcoming_query = (
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.area == area,
                Booking.status.in_(_ACTIVE),
                Booking.event_date >= today,
            )
        )
        for clause in _range_filter(Booking.created_at, start, end):
            upcoming_query = upcoming_query.where(clause)
        upcoming = int(db.scalar(upcoming_query) or 0)
        rejected_query = (
            select(func.count())
            .select_from(DispatchOffer)
            .join(Booking, Booking.id == DispatchOffer.booking_id)
            .where(Booking.area == area, DispatchOffer.status == "REJECTED")
        )
        for clause in _range_filter(DispatchOffer.created_at, start, end):
            rejected_query = rejected_query.where(clause)
        rejected = int(db.scalar(rejected_query) or 0)
        covering = [d for d in drivers if area and _covers(d, area)]
        results.append(
            {
                "zone": area or "(unassigned)",
                "requests": int(requests),
                "completed": completed,
                "cancelled": cancelled,
                "unassigned": unassigned,
                "upcoming": upcoming,
                "rejected_offers": rejected,
                "drivers_covering": len(covering),
                "drivers_available": len(
                    [d for d in covering if d.availability_status == "AVAILABLE"]
                ),
            }
        )
    results.sort(key=lambda row: row["requests"], reverse=True)
    return results


def _covers(driver: Driver, area: str) -> bool:
    wanted = _normalise(area)
    if not wanted:
        return False
    for covered in driver.service_areas or []:
        if _normalise(str(covered)) == wanted:
            return True
    return False


def _normalise(value: str) -> str:
    return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in value).split())


def consumption_analytics(
    db: Session,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    start, end = _date(date_from), _date(date_to)
    line_query = (
        select(
            ServiceReportLine.unit,
            func.sum(ServiceReportLine.quantity),
            func.count(ServiceReportLine.id),
        )
        .join(ServiceReport, ServiceReport.id == ServiceReportLine.report_id)
        .group_by(ServiceReportLine.unit)
    )
    for clause in _range_filter(ServiceReport.submitted_at, start, end):
        line_query = line_query.where(clause)
    by_unit = [
        {"unit": unit, "quantity": float(total or 0), "lines": int(lines)}
        for unit, total, lines in db.execute(line_query).all()
    ]

    by_driver_query = (
        select(
            Driver.name,
            ServiceReportLine.unit,
            func.sum(ServiceReportLine.quantity),
        )
        .join(ServiceReport, ServiceReport.id == ServiceReportLine.report_id)
        .join(Driver, Driver.id == ServiceReport.driver_id)
        .group_by(Driver.name, ServiceReportLine.unit)
    )
    for clause in _range_filter(ServiceReport.submitted_at, start, end):
        by_driver_query = by_driver_query.where(clause)
    by_driver = [
        {"driver": name, "unit": unit, "quantity": float(total or 0)}
        for name, unit, total in db.execute(by_driver_query).all()
    ]

    by_zone_query = (
        select(
            Booking.area,
            ServiceReportLine.unit,
            func.sum(ServiceReportLine.quantity),
        )
        .join(ServiceReport, ServiceReport.id == ServiceReportLine.report_id)
        .join(Booking, Booking.id == ServiceReport.booking_id)
        .group_by(Booking.area, ServiceReportLine.unit)
    )
    for clause in _range_filter(ServiceReport.submitted_at, start, end):
        by_zone_query = by_zone_query.where(clause)
    by_zone = [
        {"zone": area or "(unassigned)", "unit": unit, "quantity": float(total or 0)}
        for area, unit, total in db.execute(by_zone_query).all()
    ]

    status_rows = db.execute(
        select(ServiceReport.status, func.count()).group_by(ServiceReport.status)
    ).all()
    by_status = {str(status): int(count) for status, count in status_rows}

    return {
        "by_unit": sorted(by_unit, key=lambda row: row["unit"]),
        "by_driver": by_driver,
        "by_zone": by_zone,
        "by_status": by_status,
    }