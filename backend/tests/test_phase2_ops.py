"""Phase 2: availability, service reports, voice parsing and operations analytics."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.providers.mock import OfflineProvider
from backend.app.bookings import ops
from backend.app.bookings import service as bookings
from backend.app.bookings.agent import BookingAgent
from backend.app.bookings.report_parsing import parse_report_transcript
from backend.app.catalog.service import get_business
from backend.app.config import get_settings
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer
from backend.app.db.base import utcnow
from backend.app.db.models.booking import Booking, DispatchOffer, Driver
from backend.app.errors import Forbidden, InvalidInput
from backend.app.security.auth import create_admin

FUTURE_DATE = (date.today() + timedelta(days=21)).isoformat()


# --------------------------------------------------------------------- helpers


def _agent(db: Session, wa_id: str) -> tuple[BookingAgent, object]:
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id=wa_id, bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    conversation.workflow_data = {}
    db.commit()
    return BookingAgent(db, OfflineProvider(), get_settings()), conversation


def _confirmed_booking(db: Session, wa_id: str) -> tuple[Booking, Driver]:
    agent, conversation = _agent(db, wa_id)
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    agent.handle(conversation, "My name is Asha")
    agent.handle(conversation, "Al Falah, Abu Dhabi")
    agent.handle(conversation, "yes")
    agent.handle(conversation, "25 people")
    agent.handle(conversation, FUTURE_DATE)
    agent.handle(conversation, "6 pm")
    agent.handle(conversation, "yes")
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    confirmed = bookings.driver_accept(
        db, get_settings(), booking.id, offer.driver_id, provider=None
    )
    driver = db.get(Driver, offer.driver_id)
    assert driver is not None
    return confirmed, driver


def _login_driver(client: TestClient, phone: str) -> str:
    response = client.post(
        "/api/driver/login", json={"phone": phone, "password": "OasisDriver2026!"}
    )
    assert response.status_code == 200, response.text
    csrf = response.cookies.get("oasis_driver_csrf")
    assert csrf
    return csrf


def _login_admin(client: TestClient, db: Session) -> str:
    create_admin(db, email="ops-admin@test.local", password="OpsPass123!456", full_name="Ops")
    response = client.post(
        "/api/admin/login",
        json={"email": "ops-admin@test.local", "password": "OpsPass123!456"},
    )
    assert response.status_code == 200, response.text
    csrf = response.cookies.get("frosty_csrf")
    assert csrf
    return csrf


def _report_payload(**overrides) -> dict:
    payload = {
        "confirm": True,
        "lines": [
            {"label": "vanilla", "quantity": 85, "unit": "cups"},
            {"label": "chocolate", "quantity": 20, "unit": "cones"},
        ],
        "notes": "Busy but smooth.",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------- availability


def test_availability_change_is_recorded(db: Session) -> None:
    _, driver = _confirmed_booking(db, "avail-user")
    result = ops.set_availability(db, driver, "BUSY", note="on the road", actor_id=driver.id)
    assert result["status"] == "BUSY"
    history = ops.availability_history(db, driver.id)
    assert history[0]["status"] == "BUSY"
    assert history[0]["previous_status"] == "AVAILABLE"
    assert history[0]["note"] == "on the road"


def test_availability_cannot_abandon_a_confirmed_job(db: Session) -> None:
    _, driver = _confirmed_booking(db, "avail-conflict")
    with pytest.raises(InvalidInput):
        ops.set_availability(db, driver, "UNAVAILABLE")
    db.expire_all()
    assert db.get(Driver, driver.id).availability_status == "AVAILABLE"


def test_driver_cannot_suspend_their_own_account(client: TestClient, db: Session) -> None:
    csrf = _login_driver(client, "+971500000001")
    response = client.post(
        "/api/driver/availability",
        json={"status": "SUSPENDED"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403


def test_admin_can_suspend_a_driver(client: TestClient, db: Session) -> None:
    driver = db.scalar(select(Driver).where(Driver.phone == "+971500000003"))
    assert driver is not None
    csrf = _login_admin(client, db)
    response = client.post(
        f"/api/admin/drivers/{driver.id}/availability",
        json={"status": "SUSPENDED"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "SUSPENDED"


# ------------------------------------------------------------- service reports


def test_valid_report_completes_booking_and_stores_lines(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "report-user")
    report = ops.submit_service_report(db, driver, booking.id, _report_payload())
    assert report.status == "SUBMITTED"
    db.expire_all()
    booking = db.get(Booking, booking.id)
    assert booking is not None and booking.status == "COMPLETED"
    payload = ops.report_out(db, report)
    assert {(line["unit"], line["quantity"]) for line in payload["lines"]} == {
        ("cups", 85.0),
        ("cones", 20.0),
    }
    assert payload["driver_id"] == driver.id


@pytest.mark.parametrize(
    "lines",
    [
        [{"quantity": -1, "unit": "cups"}],
        [{"quantity": 0, "unit": "cups"}],
        [{"quantity": 10, "unit": "liters_of_gold"}],
        [{"quantity": "many", "unit": "cups"}],
    ],
)
def test_report_rejects_invalid_lines(db: Session, lines: list[dict]) -> None:
    booking, driver = _confirmed_booking(db, "report-invalid-" + uuid4().hex[:8])
    with pytest.raises(InvalidInput):
        ops.submit_service_report(
            db, driver, booking.id, _report_payload(lines=lines)
        )


def test_report_requires_explicit_confirmation(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "report-unconfirmed")
    with pytest.raises(InvalidInput):
        ops.submit_service_report(
            db, driver, booking.id, _report_payload(confirm=False)
        )


def test_duplicate_report_is_refused(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "report-dup")
    ops.submit_service_report(db, driver, booking.id, _report_payload())
    with pytest.raises(InvalidInput):
        ops.submit_service_report(db, driver, booking.id, _report_payload())


def test_report_is_scoped_to_the_assigned_driver(db: Session) -> None:
    booking, _ = _confirmed_booking(db, "report-owner")
    other = db.scalar(select(Driver).where(Driver.phone == "+971500000003"))
    assert other is not None
    with pytest.raises(Forbidden):
        ops.submit_service_report(db, other, booking.id, _report_payload())


def test_correction_preserves_previous_version(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "report-correct")
    report = ops.submit_service_report(db, driver, booking.id, _report_payload())
    corrected = ops.correct_service_report(
        db,
        report,
        _report_payload(
            reason="Recounted after closing",
            lines=[{"label": "vanilla", "quantity": 90, "unit": "cups"}],
        ),
        actor_type="driver",
        actor_id=driver.id,
    )
    assert corrected.version == 2
    assert [line["quantity"] for line in ops.report_out(db, corrected)["lines"]] == [90.0]
    corrections = ops.corrections_for(db, report.id)
    assert corrections and corrections[0]["previous"]["lines"][0]["quantity"] == 85.0


def test_admin_can_review_report(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "report-review")
    report = ops.submit_service_report(db, driver, booking.id, _report_payload())
    reviewed = ops.review_service_report(db, report, admin_id="admin-1", note="looks right")
    assert reviewed.status == "REVIEWED"
    assert reviewed.reviewed_by == "admin-1"


def test_missing_report_is_counted_and_listed(client: TestClient, db: Session) -> None:
    booking, _ = _confirmed_booking(db, "report-missing")
    bookings.complete_booking(db, booking, actor_id="admin")
    db.commit()

    tower = ops.dispatch_tower(db)
    assert tower["counts"]["missing_reports"] >= 1

    _login_admin(client, db)
    listing = client.get("/api/admin/reports?missing=true")
    assert listing.status_code == 200
    assert any(item["id"] == booking.id for item in listing.json()["items"])


# ------------------------------------------------------------------- analytics


def test_driver_stats_use_explicit_denominators(db: Session) -> None:
    driver = db.scalar(select(Driver).where(Driver.phone == "+971500000001"))
    assert driver is not None
    statuses = ["ACCEPTED", "REJECTED", "EXPIRED", "PENDING"]
    for status in statuses:
        db.add(
            DispatchOffer(
                booking_id=uuid4().hex,
                driver_id=driver.id,
                status=status,
                responded_at=utcnow() if status in {"ACCEPTED", "REJECTED"} else None,
            )
        )
    db.commit()
    stats = ops.driver_stats(db, driver.id)
    assert stats["offers"] == 4
    assert stats["accepted"] == 1
    assert stats["rejected"] == 1
    assert stats["expired"] == 1
    assert stats["decided"] == 2
    assert stats["acceptance_rate"] == 0.5
    assert stats["response_rate"] == 0.5
    assert stats["small_sample"] is True


def test_dispatch_tower_counts_match_records(db: Session) -> None:
    _confirmed_booking(db, "tower-user")
    tower = ops.dispatch_tower(db)
    counts = tower["counts"]
    assert counts["confirmed"] == 1
    assert counts["drivers_available"] >= 1
    for key in ("unassigned", "awaiting_driver", "missing_reports", "reports_submitted"):
        assert key in counts


def test_zone_analytics_and_consumption_keep_units_separate(db: Session) -> None:
    booking, driver = _confirmed_booking(db, "zone-user")
    ops.submit_service_report(db, driver, booking.id, _report_payload())
    zones = ops.zone_analytics(db)
    row = next(zone for zone in zones if zone["zone"] == booking.area)
    assert row["requests"] >= 1
    assert row["completed"] >= 1

    consumption = ops.consumption_analytics(db)
    totals = {item["unit"]: item["quantity"] for item in consumption["by_unit"]}
    assert totals["cups"] == 85.0
    assert totals["cones"] == 20.0
    assert "litres" not in totals


# ----------------------------------------------------------------------- voice


def test_report_transcript_extracts_only_spoken_values() -> None:
    parsed = parse_report_transcript(
        "We served approximately 85 cups today, mostly vanilla and chocolate."
    )
    assert parsed["quantity"] == 85.0
    assert parsed["unit"] == "cups"
    assert parsed["needs_review"] is True


def test_report_transcript_does_not_invent_values() -> None:
    parsed = parse_report_transcript("It went well, no issues.")
    assert parsed["quantity"] is None
    assert parsed["unit"] is None
    assert parsed["warnings"]


def test_mock_transcription_endpoint_proposes_fields(client: TestClient, db: Session) -> None:
    csrf = _login_driver(client, "+971500000001")
    response = client.post(
        "/api/driver/transcribe",
        files={"file": ("report.webm", b"fake-audio-bytes", "audio/webm")},
        data={"hint": "We served 85 cups, mostly vanilla."},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["simulated"] is True
    assert body["provider"] == "mock"
    assert body["suggested"]["quantity"] == 85.0
    assert body["suggested"]["lines"][0]["unit"] == "cups"


def test_transcription_rejects_unsupported_audio(client: TestClient, db: Session) -> None:
    csrf = _login_driver(client, "+971500000001")
    response = client.post(
        "/api/driver/transcribe",
        files={"file": ("report.zip", b"PK\x03\x04", "application/zip")},
        data={"hint": "85 cups"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 415


def test_cross_driver_report_is_forbidden(client: TestClient, db: Session) -> None:
    booking, driver = _confirmed_booking(db, "isolation-user")
    ops.submit_service_report(db, driver, booking.id, _report_payload())
    other = db.scalar(select(Driver).where(Driver.phone == "+971500000002"))
    assert other is not None and other.id != driver.id
    _login_driver(client, other.phone)
    response = client.get(f"/api/driver/bookings/{booking.id}/report")
    assert response.status_code == 403


# ------------------------------------------------------------------ admin APIs


def test_admin_ops_endpoints_require_authentication(client: TestClient) -> None:
    for path in (
        "/api/admin/analytics/drivers",
        "/api/admin/analytics/zones",
        "/api/admin/analytics/consumption",
        "/api/admin/reports",
        "/api/admin/dispatch/assignments",
    ):
        assert client.get(path).status_code == 401


def test_customer_360_returns_profile_bookings_and_conversations(
    client: TestClient, db: Session
) -> None:
    booking, _ = _confirmed_booking(db, "customer-360-user")
    _login_admin(client, db)
    listing = client.get("/api/admin/customers?search=customer-360-user")
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert items, listing.text
    customer_id = items[0]["id"]

    detail = client.get(f"/api/admin/customers/{customer_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["customer"]["id"] == customer_id
    assert body["stats"]["bookings"] >= 1
    assert any(item["id"] == booking.id for item in body["bookings"])
    assert body["conversations"]
    assert "consent" in body


def test_admin_can_list_and_review_reports(client: TestClient, db: Session) -> None:
    booking, driver = _confirmed_booking(db, "admin-report-user")
    report = ops.submit_service_report(db, driver, booking.id, _report_payload())
    csrf = _login_admin(client, db)
    listing = client.get("/api/admin/reports?status=SUBMITTED")
    assert listing.status_code == 200
    assert any(item["id"] == report.id for item in listing.json()["items"])
    reviewed = client.post(
        f"/api/admin/reports/{report.id}/review",
        json={"note": "checked"},
        headers={"X-CSRF-Token": csrf},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "REVIEWED"


def test_csv_export_escapes_formula_injection(client: TestClient, db: Session) -> None:
    booking, driver = _confirmed_booking(db, "csv-user")
    ops.submit_service_report(
        db, driver, booking.id, _report_payload(notes="=cmd|' /C calc'!A0")
    )
    _login_admin(client, db)
    response = client.get("/api/admin/exports/reports.csv")
    assert response.status_code == 200
    assert "'=cmd" in response.text
