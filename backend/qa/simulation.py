"""Reusable conversation-simulation harness for Oasis Ice Cream Cafe.

Run the full suite with::

    .\\.venv\\Scripts\\python.exe -m backend.qa.simulation

Each scenario gets its own isolated SQLite database, seeded business and unique
sender IDs, then drives the real FastAPI mock-WhatsApp endpoint. Every check
asserts both the visible reply and the stored customer/booking/dispatch state.

Artifacts (JSON results, readable summary, replayable failures) are written to
``D:\\oasis-qa\\simulations`` when D: exists, otherwise a temp directory.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# Deterministic local environment. ``setdefault`` keeps pytest's conftest values.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("WHATSAPP_MODE", "mock")
os.environ.setdefault("AI_PROVIDER", "mock")
os.environ.setdefault("AI_ENABLED", "false")
os.environ.setdefault("AUTO_CREATE_SCHEMA", "false")
os.environ.setdefault("SECRET_KEY", "simulation-secret-key-change-me-1234567890")
os.environ.setdefault("LOG_LEVEL", "WARNING")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event, select  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from backend.app.ai.provider import AgentDecision, AIProvider  # noqa: E402
from backend.app.bookings import service as bookings  # noqa: E402
from backend.app.bookings.agent import BookingAgent  # noqa: E402
from backend.app.config import Settings, get_settings  # noqa: E402
from backend.app.db.base import Base  # noqa: E402
from backend.app.db.models.booking import Booking, DispatchOffer, Driver  # noqa: E402
from backend.app.db.models.conversation import Conversation  # noqa: E402
from backend.app.db.models.customer import Customer  # noqa: E402
from backend.app.db.session import get_db  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.security.auth import create_admin  # noqa: E402
from backend.app.seed import load_seed  # noqa: E402
from backend.app.whatsapp.processor import process_webhook  # noqa: E402
from backend.app.whatsapp.schemas import InboundMessage, ParsedWebhook  # noqa: E402

FUTURE_DATE = (date.today() + timedelta(days=30)).isoformat()
DRIVER_PASSWORD = "OasisDriver2026!"
ADMIN_PASSWORD = "simulation-password-1234567890"


class SimulationFailure(AssertionError):
    """Raised when a scenario check fails; the runner records the transcript."""


class FailingProvider(AIProvider):
    """A provider that is down, to prove the bot never invents an answer."""

    name = "simulation-failing"

    def generate_decision(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tools: list[dict[str, Any]],
        model: str | None,
        timeout_seconds: float,
        max_output_tokens: int,
    ) -> AgentDecision:
        raise RuntimeError("simulated provider outage")


@dataclass
class Scenario:
    name: str
    fn: Callable[[Sim], None]
    tags: tuple[str, ...] = ()
    seed: int = 0
    description: str = ""


@dataclass
class ScenarioResult:
    scenario: str
    ok: bool
    seed: int
    duration_ms: int
    checks: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    traceback: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "ok": self.ok,
            "seed": self.seed,
            "duration_ms": self.duration_ms,
            "checks": self.checks,
            "transcript": self.transcript,
            "error": self.error,
            "traceback": self.traceback,
        }


SCENARIOS: list[Scenario] = []


def scenario(
    name: str, *, tags: tuple[str, ...] = (), seed: int = 0, description: str = ""
) -> Callable[[Callable[[Sim], None]], Callable[[Sim], None]]:
    def decorate(fn: Callable[[Sim], None]) -> Callable[[Sim], None]:
        SCENARIOS.append(
            Scenario(name=name, fn=fn, tags=tags, seed=seed, description=description)
        )
        return fn

    return decorate


@contextmanager
def isolated_app(db_path: Path) -> Iterator[tuple[TestClient, Session]]:
    """Fresh database + app override so scenarios cannot leak into each other."""
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, class_=Session
    )
    seed_session = SessionLocal()
    load_seed(seed_session, force=True)
    seed_session.close()

    def _override() -> Iterator[Session]:
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    query_session = SessionLocal()
    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app) as client:
            yield client, query_session
    finally:
        app.dependency_overrides.pop(get_db, None)
        query_session.close()
        engine.dispose()


class Sim:
    """One isolated simulation: send messages, inspect real state, record checks."""

    def __init__(
        self,
        client: TestClient,
        db: Session,
        *,
        scenario_name: str,
        seed: int,
    ) -> None:
        self.client = client
        self.db = db
        self.scenario_name = scenario_name
        self.seed = seed
        self.checks: list[dict[str, Any]] = []
        self.transcript: list[dict[str, Any]] = []
        from backend.app.catalog.service import get_business

        business = get_business(db)
        assert business is not None, "seed must create a business"
        self.business_id = business.id

    # ------------------------------------------------------------- assertions

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        self.checks.append({"name": name, "ok": bool(condition), "detail": detail})
        if not condition:
            raise SimulationFailure(f"{name}: {detail or 'assertion failed'}")

    def check_http(self, name: str, response: Any, expected: int) -> None:
        body = response.text[:400]
        self.check(
            name,
            response.status_code == expected,
            f"HTTP {response.status_code} (expected {expected}): {body}",
        )

    def check_contains(self, name: str, haystack: str, needle: str) -> None:
        self.check(name, needle.lower() in haystack.lower(), f"missing {needle!r} in {haystack!r}")

    def check_not_contains(self, name: str, haystack: str, needle: str) -> None:
        self.check(
            name,
            needle.lower() not in haystack.lower(),
            f"unexpected {needle!r} in {haystack!r}",
        )

    # ------------------------------------------------------------------ send

    def sender(self, suffix: str) -> str:
        return f"sim-{self.scenario_name}-{self.seed}-{suffix}"

    def send(self, sender: str, message: str) -> str:
        response = self.client.post(
            "/api/mock/inbound", json={"message": message, "sender": sender}
        )
        self.check_http(f"inbound {message!r}", response, 200)
        data = response.json()
        text = "\n".join(item.get("text", "") for item in data.get("replies", []))
        self.transcript.append({"sender": sender, "message": message, "reply": text})
        return text

    def history(self, sender: str) -> dict[str, Any]:
        response = self.client.get(f"/api/mock/conversations/{sender}")
        self.check_http(f"history {sender}", response, 200)
        payload: dict[str, Any] = response.json()
        return payload

    # ----------------------------------------------------------------- state

    def _conversation(self, sender: str) -> Conversation | None:
        self.db.expire_all()
        customer = self.db.scalar(
            select(Customer).where(
                Customer.business_id == self.business_id,
                Customer.whatsapp_id == sender,
            )
        )
        if customer is None:
            return None
        return self.db.scalar(
            select(Conversation).where(Conversation.customer_id == customer.id)
        )

    def workflow(self, sender: str) -> dict[str, Any]:
        conversation = self._conversation(sender)
        if conversation is None:
            return {}
        data = conversation.workflow_data or {}
        booking = data.get("booking") or {}
        return booking if isinstance(booking, dict) else {}

    def booking(self, sender: str) -> Booking | None:
        conversation = self._conversation(sender)
        if conversation is None:
            return None
        return bookings.latest_booking_for_conversation(self.db, conversation.id)

    def booking_count(self, sender: str) -> int:
        conversation = self._conversation(sender)
        if conversation is None:
            return 0
        rows = self.db.scalars(
            select(Booking).where(Booking.conversation_id == conversation.id)
        ).all()
        return len(rows)

    def offers(self, sender: str) -> list[DispatchOffer]:
        booking = self.booking(sender)
        if booking is None:
            return []
        return bookings.offers_for(self.db, booking)

    def events(self, sender: str) -> list[Any]:
        booking = self.booking(sender)
        if booking is None:
            return []
        return bookings.events_for(self.db, booking)

    def notifications(self, sender: str) -> list[Any]:
        booking = self.booking(sender)
        if booking is None:
            return []
        return bookings.notifications_for(self.db, booking)

    def driver(self, driver_id: str) -> Driver | None:
        self.db.expire_all()
        return self.db.get(Driver, driver_id)

    def agent(
        self,
        sender: str,
        *,
        provider: AIProvider,
        settings: Settings | None = None,
    ) -> tuple[BookingAgent, Conversation]:
        conversation = self._conversation(sender)
        assert conversation is not None, f"no conversation for {sender}"
        return (
            BookingAgent(self.db, provider, settings or get_settings()),
            conversation,
        )

    # -------------------------------------------------------------- auth / ui

    def admin_csrf(self) -> str:
        email = "owner@simulation.local"
        create_admin(self.db, email=email, password=ADMIN_PASSWORD)
        response = self.client.post(
            "/api/admin/login", json={"email": email, "password": ADMIN_PASSWORD}
        )
        self.check_http("admin login", response, 200)
        token = self.client.cookies.get("frosty_csrf") or ""
        self.check("admin csrf issued", bool(token))
        return token

    def driver_csrf(self, phone: str) -> str:
        response = self.client.post(
            "/api/driver/login", json={"phone": phone, "password": DRIVER_PASSWORD}
        )
        self.check_http("driver login", response, 200)
        token = self.client.cookies.get("oasis_driver_csrf") or ""
        self.check("driver csrf issued", bool(token))
        return token


# --------------------------------------------------------------------- helpers


def _start(sim: Sim, sender: str) -> None:
    sim.send(sender, "hi")
    sim.send(sender, "English")


def book(
    sim: Sim,
    sender: str,
    *,
    name: str = "Asha",
    area: str = "Al Falah, Abu Dhabi",
    headcount: str = "25 people",
    clock: str = "6 pm",
) -> str:
    _start(sim, sender)
    for message in (f"My name is {name}", area, "yes", headcount, FUTURE_DATE, clock, "yes"):
        reply = sim.send(sender, message)
    return reply


def drive_to_review(sim: Sim, sender: str, *, name: str = "Asha") -> None:
    _start(sim, sender)
    for message in (
        f"My name is {name}",
        "Al Falah, Abu Dhabi",
        "yes",
        "25 people",
        FUTURE_DATE,
        "6 pm",
    ):
        sim.send(sender, message)


# ------------------------------------------------------------------- scenarios


@scenario(
    "happy_path_booking",
    tags=("core", "fast"),
    description="A clean booking creates one booking and one pending driver offer.",
)
def happy_path_booking(sim: Sim) -> None:
    sender = sim.sender("happy")
    reply = book(sim, sender)
    booking = sim.booking(sender)
    sim.check("booking created", booking is not None)
    assert booking is not None
    sim.check("status offered", booking.status == bookings.OFFERED, booking.status)
    sim.check("name stored", booking.customer_name == "Asha", booking.customer_name)
    sim.check("headcount stored", booking.headcount == 25, str(booking.headcount))
    sim.check("date stored", booking.event_date == FUTURE_DATE, booking.event_date)
    sim.check("area stored", booking.area == "AL FALAH", booking.area)
    pending = [offer for offer in sim.offers(sender) if offer.status == "PENDING"]
    sim.check("one pending offer", len(pending) == 1, str(len(pending)))
    sim.check_contains("reply promises driver check", reply, "driver")


@scenario(
    "language_change_mid_chat",
    tags=("transcript", "fast", "core"),
    description="'change to 2' switches to Arabic mid-draft and keeps the current step and fields.",
)
def language_change_mid_chat(sim: Sim) -> None:
    sender = sim.sender("langmid")
    _start(sim, sender)
    for message in ("My name is Asha", "Al Falah, Abu Dhabi", "yes", "25 people"):
        sim.send(sender, message)

    reply = sim.send(sender, "change to 2")
    flow = sim.workflow(sender)
    sim.check("switched to Arabic", flow.get("language") == "ar", str(flow.get("language")))
    sim.check("still at the date step", flow.get("stage") == "date", str(flow.get("stage")))
    sim.check("name kept", flow.get("name") == "Asha", str(flow.get("name")))
    sim.check("headcount kept", flow.get("headcount") == 25, str(flow.get("headcount")))
    sim.check(
        "prompt is translated",
        any("\u0600" <= ch <= "\u06ff" for ch in reply),
        reply,
    )
    sim.check("no booking created", sim.booking(sender) is None)


@scenario(
    "service_report_completes_job",
    tags=("phase2", "core"),
    description="A driver accepts, reports served quantities, the job completes and totals appear.",
)
def service_report_completes_job(sim: Sim) -> None:
    sender = sim.sender("report")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    pending = [offer for offer in sim.offers(sender) if offer.status == "PENDING"]
    assert pending, "no pending offer"
    offer = pending[0]
    driver = sim.driver(offer.driver_id)
    assert driver is not None
    csrf = sim.driver_csrf(driver.phone)

    accepted = sim.client.post(
        f"/api/driver/jobs/{offer.id}/accept",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    sim.check_http("driver accepts", accepted, 200)

    report = sim.client.post(
        f"/api/driver/bookings/{booking.id}/report",
        json={
            "confirm": True,
            "lines": [
                {"label": "vanilla", "quantity": 85, "unit": "cups"},
                {"label": "chocolate", "quantity": 20, "unit": "cones"},
            ],
            "notes": "Busy but smooth.",
        },
        headers={"X-CSRF-Token": csrf},
    )
    sim.check_http("report accepted", report, 200)
    refreshed = sim.booking(sender)
    assert refreshed is not None
    sim.check("booking completed", refreshed.status == "COMPLETED", refreshed.status)

    duplicate = sim.client.post(
        f"/api/driver/bookings/{booking.id}/report",
        json={"confirm": True, "lines": [{"quantity": 1, "unit": "cups"}]},
        headers={"X-CSRF-Token": csrf},
    )
    sim.check_http("duplicate refused", duplicate, 400)

    sim.admin_csrf()
    consumption = sim.client.get("/api/admin/analytics/consumption")
    sim.check_http("consumption", consumption, 200)
    totals = {
        row["unit"]: row["quantity"] for row in consumption.json().get("by_unit", [])
    }
    sim.check("cups total", totals.get("cups") == 85.0, str(totals))
    sim.check("cones total", totals.get("cones") == 20.0, str(totals))


@scenario(
    "transcript_thank_you_keeps_booking",
    tags=("transcript", "fast", "core"),
    description="'ohh thank you' must never become a location change.",
)
def transcript_thank_you_keeps_booking(sim: Sim) -> None:
    sender = sim.sender("thanks")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    address = booking.address_text
    status = booking.status
    offers_before = len(sim.offers(sender))
    events_before = len(sim.events(sender))

    reply = sim.send(sender, "ohh thank you")

    booking = sim.booking(sender)
    assert booking is not None
    sim.check_not_contains("no location claim", reply, "changed the location")
    sim.check("address unchanged", booking.address_text == address, booking.address_text)
    sim.check("status unchanged", booking.status == status, booking.status)
    sim.check("no new offers", len(sim.offers(sender)) == offers_before)
    sim.check("no booking_updated event", len(sim.events(sender)) == events_before)
    sim.check(
        "draft address unchanged",
        (sim.workflow(sender).get("location") or {}).get("address_text") == address,
    )


@scenario(
    "location_stage_rejects_affirmation",
    tags=("transcript", "fast", "core"),
    description="A bare yes/no or number at the location step re-asks instead of becoming the address.",
)
def location_stage_rejects_affirmation(sim: Sim) -> None:
    sender = sim.sender("locguard")
    _start(sim, sender)
    sim.send(sender, "My name is Asha")
    reply = sim.send(sender, "yes")
    flow = sim.workflow(sender)
    sim.check("no address stored", not (flow.get("location") or {}).get("address_text"), str(flow))
    sim.check(
        "asks where again",
        "where" in reply.lower() or "location" in reply.lower(),
        reply,
    )
    sim.send(sender, "Villa 12, Al Falah, Abu Dhabi")
    location = sim.workflow(sender).get("location") or {}
    sim.check(
        "real address stored",
        "Villa 12" in (location.get("address_text") or ""),
        str(location),
    )
    sim.check("no booking yet", sim.booking(sender) is None)


@scenario(
    "transcript_resend_is_real",
    tags=("transcript", "fast", "core"),
    description="'send the request again' performs a real lookup and resend.",
)
def transcript_resend_is_real(sim: Sim) -> None:
    sender = sim.sender("resend")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    notifications_before = len(sim.notifications(sender))

    reply = sim.send(sender, "can you send the request again?")

    sim.check_not_contains("no AI guess", reply, "guess about that one")
    sim.check_contains("reply says again", reply, "again")
    sim.check_contains("reply mentions drivers", reply, "driver")
    sim.check(
        "request_resent event recorded",
        "request_resent" in {event.event_type for event in sim.events(sender)},
    )
    sim.check(
        "driver notified again",
        len(sim.notifications(sender)) > notifications_before,
        f"{len(sim.notifications(sender))} <= {notifications_before}",
    )
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("address still intact", booking.address_text == "Al Falah, Abu Dhabi")
    sim.check("still one booking", sim.booking_count(sender) == 1)


@scenario(
    "driver_rejection_reason_persisted",
    tags=("dispatch", "fast", "core"),
    description="A driver rejection note is stored, shown to the driver and the admin.",
)
def driver_rejection_reason_persisted(sim: Sim) -> None:
    sender = sim.sender("reject")
    book(sim, sender)
    offer = next(
        (item for item in sim.offers(sender) if item.status == "PENDING"), None
    )
    sim.check("pending offer exists", offer is not None)
    assert offer is not None
    driver = sim.driver(offer.driver_id)
    assert driver is not None and driver.phone
    note = "Van is in the workshop today"

    csrf = sim.driver_csrf(driver.phone)
    response = sim.client.post(
        f"/api/driver/jobs/{offer.id}/reject",
        json={"note": note},
        headers={"X-CSRF-Token": csrf},
    )
    sim.check_http("driver rejects", response, 200)

    sim.db.expire_all()
    rejected = sim.db.get(DispatchOffer, offer.id)
    assert rejected is not None
    sim.check("offer rejected", rejected.status == "REJECTED", rejected.status)
    sim.check("reason stored", rejected.response_note == note, rejected.response_note)
    sim.check("responded_at stored", rejected.responded_at is not None)

    jobs = sim.client.get("/api/driver/jobs")
    sim.check_http("driver jobs", jobs, 200)
    history = [job for job in jobs.json()["history"] if job["offer_id"] == offer.id]
    sim.check("reason on driver history", bool(history), "missing offer history")
    if history:
        sim.check(
            "driver history note",
            history[0].get("response_note") == note,
            str(history[0].get("response_note")),
        )

    sim.admin_csrf()
    booking = sim.booking(sender)
    assert booking is not None
    detail = sim.client.get(f"/api/admin/bookings/{booking.id}")
    sim.check_http("admin booking detail", detail, 200)
    offers = detail.json()["offers"]
    match = [item for item in offers if item["driver_id"] == offer.driver_id]
    sim.check("reason on admin detail", bool(match), str(offers))
    if match:
        sim.check("admin note", match[-1]["response_note"] == note, str(match[-1]))
        sim.check("admin driver name", bool(match[-1].get("driver_name")))
        sim.check("admin responded_at", bool(match[-1].get("responded_at")))

    listing = sim.client.get("/api/admin/bookings?limit=100")
    sim.check_http("admin booking list", listing, 200)
    items = listing.json()["items"]
    sim.check(
        "real booking listed",
        any(item.get("id") == booking.id for item in items),
        str([item.get("id") for item in items]),
    )


@scenario(
    "driver_rejection_offers_next_driver",
    tags=("dispatch", "state", "fast"),
    description="A rejection records the reason and moves dispatch to the next real driver.",
)
def driver_rejection_offers_next_driver(sim: Sim) -> None:
    sender = sim.sender("rejectnext")
    book(sim, sender)
    first = next(
        (item for item in sim.offers(sender) if item.status == "PENDING"), None
    )
    sim.check("first pending offer", first is not None)
    assert first is not None
    driver = sim.driver(first.driver_id)
    assert driver is not None and driver.phone

    csrf = sim.driver_csrf(driver.phone)
    response = sim.client.post(
        f"/api/driver/jobs/{first.id}/reject",
        json={"note": "Van already booked that evening"},
        headers={"X-CSRF-Token": csrf},
    )
    sim.check_http("driver rejects", response, 200)

    sim.db.expire_all()
    booking = sim.booking(sender)
    assert booking is not None
    offers = sim.offers(sender)
    rejected = [offer for offer in offers if offer.status == "REJECTED"]
    pending = [offer for offer in offers if offer.status == "PENDING"]
    sim.check("rejection recorded", len(rejected) == 1, str([o.status for o in offers]))
    sim.check(
        "rejection reason kept",
        bool(rejected) and rejected[0].response_note == "Van already booked that evening",
    )
    sim.check(
        "dispatch moved forward",
        booking.status in {bookings.OFFERED, bookings.PENDING_DISPATCH},
        booking.status,
    )
    if pending:
        sim.check(
            "next driver is different",
            pending[0].driver_id != first.driver_id,
            f"{pending[0].driver_id} == {first.driver_id}",
        )
    else:
        # No other driver: the booking must be flagged, never silently dropped.
        sim.check(
            "no-driver case flagged",
            booking.needs_intervention or booking.status == bookings.PENDING_DISPATCH,
            booking.status,
        )
    sim.check(
        "rejection event stored",
        "driver_rejected" in {event.event_type for event in sim.events(sender)},
    )


@scenario(
    "corrections_preserve_other_fields",
    tags=("corrections", "fast", "core"),
    description="Changing one field never silently rewrites the others.",
)
def corrections_preserve_other_fields(sim: Sim) -> None:
    sender = sim.sender("corrections")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    original = (
        booking.customer_name,
        booking.address_text,
        booking.event_date,
        booking.time_slot,
        booking.headcount,
    )

    sim.send(sender, "actually make it 30 people")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("headcount updated", booking.headcount == 30, str(booking.headcount))
    sim.check("name preserved", booking.customer_name == original[0])
    sim.check("address preserved", booking.address_text == original[1])
    sim.check("date preserved", booking.event_date == original[2])
    sim.check("time preserved", booking.time_slot == original[3])

    sim.send(sender, "can we change the time to 12 pm")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("time updated", booking.time_slot == "12:00-14:00", booking.time_slot)
    sim.check("headcount still 30", booking.headcount == 30, str(booking.headcount))
    sim.check("address still preserved", booking.address_text == original[1])


@scenario(
    "status_request_reports_real_state",
    tags=("status", "fast"),
    description="A status request returns the real reference and dispatch state.",
)
def status_request_reports_real_state(sim: Sim) -> None:
    sender = sim.sender("status")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    reply = sim.send(sender, "what's the status of my booking?")
    sim.check_contains("reference shown", reply, booking.reference)
    sim.check_contains("driver check shown", reply, "driver")


@scenario(
    "duplicate_submission_creates_one_booking",
    tags=("duplicates", "fast"),
    description="Saying yes twice after review must not create a second booking.",
)
def duplicate_submission_creates_one_booking(sim: Sim) -> None:
    sender = sim.sender("duplicate")
    drive_to_review(sim, sender)
    sim.send(sender, "yes")
    booking = sim.booking(sender)
    assert booking is not None
    second = sim.send(sender, "yes")
    sim.check("still one booking", sim.booking_count(sender) == 1)
    sim.check_contains("real state in reply", second, booking.reference)


@scenario(
    "unrelated_question_does_not_mutate",
    tags=("adversarial", "fast"),
    description="An unrelated question is answered honestly without touching the booking.",
)
def unrelated_question_does_not_mutate(sim: Sim) -> None:
    sender = sim.sender("question")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    snapshot = (booking.address_text, booking.event_date, booking.time_slot, booking.headcount)
    events_before = len(sim.events(sender))
    reply = sim.send(sender, "is there parking at the venue?")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("reply is not empty", bool(reply.strip()))
    sim.check(
        "booking unchanged",
        (booking.address_text, booking.event_date, booking.time_slot, booking.headcount)
        == snapshot,
    )
    sim.check("no booking_updated event", len(sim.events(sender)) == events_before)


@scenario(
    "ambiguous_reply_does_not_mutate",
    tags=("adversarial",),
    description="A vague reply leaves the booking exactly as it was.",
)
def ambiguous_reply_does_not_mutate(sim: Sim) -> None:
    sender = sim.sender("ambiguous")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    reference = booking.reference
    reply = sim.send(sender, "hmm not sure maybe later")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("booking reference unchanged", booking.reference == reference)
    sim.check("status unchanged", booking.status == bookings.OFFERED, booking.status)
    sim.check("reply is not empty", bool(reply.strip()))


@scenario(
    "past_date_is_refused_honestly",
    tags=("edges",),
    description="A past date is refused with a reason and the flow stays on date.",
)
def past_date_is_refused_honestly(sim: Sim) -> None:
    sender = sim.sender("past")
    _start(sim, sender)
    for message in ("My name is Asha", "Al Falah, Abu Dhabi", "yes", "25 people"):
        sim.send(sender, message)
    reply = sim.send(sender, "1 January 2020")
    sim.check_contains("past date explained", reply, "passed")
    sim.check("stage stays on date", sim.workflow(sender).get("stage") == "date")
    sim.check("no booking created", sim.booking(sender) is None)


@scenario(
    "outside_uae_location_is_refused",
    tags=("edges",),
    description="An address outside the UAE is refused instead of being booked.",
)
def outside_uae_location_is_refused(sim: Sim) -> None:
    sender = sim.sender("outside")
    _start(sim, sender)
    sim.send(sender, "My name is Asha")
    reply = sim.send(sender, "Banjara Hills, Hyderabad, India")
    sim.check_contains("outside UAE explained", reply, "outside the UAE")
    sim.check("no booking created", sim.booking(sender) is None)


@scenario(
    "clock_label_shown_with_window",
    tags=("edges", "fast"),
    description="An exact clock is shown next to the fixed dispatch window and kept as a note.",
)
def clock_label_shown_with_window(sim: Sim) -> None:
    sender = sim.sender("clock")
    _start(sim, sender)
    for message in ("My name is Asha", "Al Falah, Abu Dhabi", "yes", "25 people", FUTURE_DATE):
        sim.send(sender, message)
    review = sim.send(sender, "9pm")
    sim.check_contains("window label", review, "night")
    sim.check_contains("exact clock", review, "9:00 pm")
    flow = sim.workflow(sender)
    sim.check("window stored", flow.get("time") == "20:00-22:00", str(flow.get("time")))
    sim.check(
        "clock stored",
        flow.get("requested_time") == "9:00 pm",
        str(flow.get("requested_time")),
    )
    sim.send(sender, "yes")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check_contains(
        "clock kept in booking note",
        booking.customer_note or "",
        "Requested time: 9:00 pm",
    )


@scenario(
    "unknown_location_asks_again",
    tags=("edges",),
    description="An unusable location asks again instead of guessing an area.",
)
def unknown_location_asks_again(sim: Sim) -> None:
    sender = sim.sender("unknown")
    _start(sim, sender)
    sim.send(sender, "My name is Asha")
    # Exact placeholder phrasing from the reported transcript must never be
    # accepted as a real pin or address.
    reply = sim.send(sender, "Here is my location pin")
    sim.check_contains("asks for location again", reply, "location")
    sim.check("no booking created", sim.booking(sender) is None)


@scenario(
    "cancellation_requires_confirmation",
    tags=("state",),
    description="Cancel asks first, then closes the real booking.",
)
def cancellation_requires_confirmation(sim: Sim) -> None:
    sender = sim.sender("cancel")
    book(sim, sender)
    first = sim.send(sender, "cancel")
    sim.check_contains("cancellation asks to confirm", first, "cancel")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("booking still open before confirmation", booking.status != bookings.CANCELLED)
    reply = sim.send(sender, "yes")
    booking = sim.booking(sender)
    assert booking is not None
    sim.check("booking cancelled", booking.status == bookings.CANCELLED, booking.status)
    sim.check_contains("customer told it is cancelled", reply, "cancelled")


@scenario(
    "language_persists_across_turns",
    tags=("i18n",),
    description="Choosing Arabic keeps Arabic replies and persists the language.",
)
def language_persists_across_turns(sim: Sim) -> None:
    sender = sim.sender("arabic")
    sim.send(sender, "hi")
    reply = sim.send(sender, "العربية")
    sim.check("arabic reply", any("\u0600" <= char <= "\u06ff" for char in reply), reply)
    sim.check("language stored", sim.workflow(sender).get("language") == "ar")
    reply = sim.send(sender, "My name is Asha")
    sim.check("arabic still used", any("\u0600" <= char <= "\u06ff" for char in reply), reply)
    sim.check("language still stored", sim.workflow(sender).get("language") == "ar")


@scenario(
    "parallel_customers_stay_isolated",
    tags=("concurrency",),
    description="Three customers booking at once get three distinct, correct bookings.",
)
def parallel_customers_stay_isolated(sim: Sim) -> None:
    senders = [sim.sender(f"parallel-{index}") for index in range(3)]

    def worker(sender: str) -> None:
        with TestClient(app) as client:
            for message in (
                "hi",
                "English",
                "My name is Asha",
                "Al Falah, Abu Dhabi",
                "yes",
                "25 people",
                FUTURE_DATE,
                "6 pm",
                "yes",
            ):
                response = client.post(
                    "/api/mock/inbound", json={"message": message, "sender": sender}
                )
                if response.status_code != 200:
                    raise RuntimeError(f"{sender}: HTTP {response.status_code}")

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(worker, senders))

    references: set[str] = set()
    for sender in senders:
        booking = sim.booking(sender)
        sim.check(f"booking for {sender}", booking is not None)
        if booking is not None:
            references.add(booking.reference)
            sim.check("one booking each", sim.booking_count(sender) == 1)
    sim.check("references are distinct", len(references) == 3, str(references))


@scenario(
    "duplicate_webhook_is_idempotent",
    tags=("concurrency", "duplicates"),
    description="The same webhook event delivered twice creates only one booking.",
)
def duplicate_webhook_is_idempotent(sim: Sim) -> None:
    sender = sim.sender("webhook")
    drive_to_review(sim, sender)
    settings = get_settings()
    inbound = InboundMessage(
        provider_message_id="sim-duplicate-webhook-1",
        wa_id=sender,
        bsuid=None,
        display_name=None,
        phone_number=sender,
        text="yes",
        message_type="text",
        timestamp="0",
        interactive_id=None,
        location=None,
        location_name=None,
    )
    first = process_webhook(sim.db, ParsedWebhook(messages=(inbound,)), settings=settings)
    second = process_webhook(sim.db, ParsedWebhook(messages=(inbound,)), settings=settings)
    sim.check("first accepted", first.accepted == 1, str(first))
    sim.check("second deduplicated", second.duplicates == 1, str(second))
    sim.check("one booking only", sim.booking_count(sender) == 1)


@scenario(
    "provider_failure_is_honest",
    tags=("failures",),
    description="A dead AI provider never invents an answer or mutates the booking.",
)
def provider_failure_is_honest(sim: Sim) -> None:
    sender = sim.sender("provider")
    book(sim, sender)
    booking = sim.booking(sender)
    assert booking is not None
    snapshot = (booking.address_text, booking.event_date, booking.time_slot, booking.headcount)
    settings = get_settings().model_copy(
        update={"ai_enabled": True, "ai_provider": "openai_compatible"}
    )
    agent, conversation = sim.agent(sender, provider=FailingProvider(), settings=settings)
    reply = agent.handle(conversation, "is there parking at the venue?").text
    sim.check("reply is not empty", bool(reply.strip()))
    booking = sim.booking(sender)
    assert booking is not None
    sim.check(
        "booking unchanged",
        (booking.address_text, booking.event_date, booking.time_slot, booking.headcount)
        == snapshot,
    )


@scenario(
    "admin_and_driver_auth_isolation",
    tags=("security", "fast"),
    description="Protected endpoints reject anonymous calls and customers stay separated.",
)
def admin_and_driver_auth_isolation(sim: Sim) -> None:
    admin = sim.client.get("/api/admin/bookings")
    sim.check("admin requires auth", admin.status_code in (401, 403), str(admin.status_code))
    driver = sim.client.get("/api/driver/jobs")
    sim.check("driver requires auth", driver.status_code in (401, 403), str(driver.status_code))
    unknown = sim.history(sim.sender("nobody"))
    sim.check("unknown sender has no history", unknown.get("exists") is False)

    first_sender = sim.sender("isolation-a")
    second_sender = sim.sender("isolation-b")
    book(sim, first_sender, name="Asha")
    book(sim, second_sender, name="Bilal")
    first = sim.booking(first_sender)
    second = sim.booking(second_sender)
    assert first is not None and second is not None
    sim.check("different bookings", first.id != second.id)
    sim.check("first customer only", first.customer_name == "Asha", first.customer_name)
    sim.check("second customer only", second.customer_name == "Bilal", second.customer_name)
    sim.check("different references", first.reference != second.reference)
    history = sim.history(first_sender)
    booking_data = (history.get("workflow_data") or {}).get("booking") or {}
    sim.check("history points at own booking", booking_data.get("booking_id") == first.id)
    transcript = " ".join(message.get("text", "") for message in history.get("messages", []))
    sim.check("no other reference leaked", second.reference not in transcript)


@scenario(
    "ui_history_persists",
    tags=("ui", "fast"),
    description="The local chat UI replay keeps the real conversation and hides driver offers.",
)
def ui_history_persists(sim: Sim) -> None:
    sender = sim.sender("ui")
    book(sim, sender)
    history = sim.history(sender)
    sim.check("history exists", history.get("exists") is True)
    messages = history.get("messages", [])
    sim.check("history has messages", len(messages) >= 2, str(len(messages)))
    outbound = " ".join(
        item.get("text", "") for item in messages if item.get("direction") == "OUTBOUND"
    )
    sim.check("driver offer hidden", "new oasis booking" not in outbound.lower())
    sim.check("reference hidden from customer", "oas-" not in outbound.lower())
    booking_data = (history.get("workflow_data") or {}).get("booking") or {}
    sim.check("workflow kept", booking_data.get("stage") == "done", str(booking_data.get("stage")))
    sim.check("language kept", booking_data.get("language") == "en")


# ---------------------------------------------------------------------- runner


def default_outdir() -> Path:
    if Path("D:/").exists():
        return Path("D:/oasis-qa/simulations")
    return Path(tempfile.gettempdir()) / "oasis-qa" / "simulations"


def run_one(spec: Scenario, seed: int, outdir: Path, keep_db: bool) -> ScenarioResult:
    started = time.perf_counter()
    result = ScenarioResult(
        scenario=spec.name, ok=False, seed=seed, duration_ms=0
    )
    db_path = outdir / f"{spec.name}.db"
    try:
        with isolated_app(db_path) as (client, db):
            sim = Sim(client, db, scenario_name=spec.name, seed=seed)
            spec.fn(sim)
            result.checks = sim.checks
            result.transcript = sim.transcript
        result.ok = True
    except SimulationFailure as exc:
        result.error = str(exc)
        result.traceback = traceback.format_exc(limit=8)
    except Exception as exc:  # noqa: BLE001 - a harness must capture everything
        result.error = f"{type(exc).__name__}: {exc}"
        result.traceback = traceback.format_exc(limit=12)
    finally:
        result.duration_ms = int((time.perf_counter() - started) * 1000)
        if not keep_db:
            for suffix in ("", "-wal", "-shm"):
                try:
                    Path(str(db_path) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
    if not result.ok:
        failure_path = outdir / f"failure-{spec.name}.json"
        failure_path.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
        result.error = f"{result.error} (replay: --only {spec.name} --seed {seed})"
    return result


def run(
    *,
    outdir: Path | None = None,
    only: str | None = None,
    tags: set[str] | None = None,
    seed: int | None = None,
    keep_db: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """Run selected scenarios and return a JSON-serialisable summary."""
    target = outdir or default_outdir()
    target.mkdir(parents=True, exist_ok=True)
    selected = [
        spec
        for spec in SCENARIOS
        if (not only or spec.name == only)
        and (not tags or bool(tags.intersection(spec.tags)))
    ]
    if not selected:
        raise SystemExit("No scenarios matched the selection.")

    results: list[ScenarioResult] = []
    for spec in selected:
        scenario_seed = seed if seed is not None else spec.seed
        result = run_one(spec, scenario_seed, target, keep_db)
        results.append(result)
        if not quiet:
            status = "PASS" if result.ok else "FAIL"
            print(
                f"[{status}] {spec.name} "
                f"({len(result.checks)} checks, {result.duration_ms}ms, seed {result.seed})"
            )
            if not result.ok:
                print(f"       {result.error}")

    passed = sum(1 for result in results if result.ok)
    summary = {
        "generated_at": date.today().isoformat(),
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "outdir": str(target),
        "scenarios": [result.to_dict() for result in results],
    }
    (target / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    lines = [
        f"Conversation simulation: {len(results)} scenarios, "
        f"{passed} passed, {len(results) - passed} failed",
        f"Artifacts: {target}",
        "",
    ]
    for result in results:
        marker = "PASS" if result.ok else "FAIL"
        lines.append(
            f"[{marker}] {result.scenario} "
            f"- {len(result.checks)} checks, {result.duration_ms}ms, seed {result.seed}"
        )
        if not result.ok:
            lines.append(f"       {result.error}")
    (target / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not quiet:
        print()
        print("\n".join(lines))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Oasis conversation simulation harness")
    parser.add_argument("--out", type=Path, default=None, help="artifact directory")
    parser.add_argument("--only", default=None, help="run one scenario by name")
    parser.add_argument("--tag", action="append", default=[], help="run scenarios with a tag")
    parser.add_argument("--seed", type=int, default=None, help="override the scenario seed")
    parser.add_argument("--keep-db", action="store_true", help="keep scenario databases")
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.list:
        for spec in SCENARIOS:
            tags = ", ".join(spec.tags) or "-"
            print(f"{spec.name:40s} [{tags}] {spec.description}")
        return 0

    summary = run(
        outdir=args.out,
        only=args.only,
        tags=set(args.tag) or None,
        seed=args.seed,
        keep_db=args.keep_db,
        quiet=args.quiet,
    )
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
