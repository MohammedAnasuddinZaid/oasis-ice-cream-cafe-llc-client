"""Permanent regressions for the problematic WhatsApp transcript.

Each case asserts the visible reply *and* the stored booking/dispatch state:
an HTTP 200 with a wrong answer is exactly the bug we are guarding against.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.providers.mock import OfflineProvider
from backend.app.bookings import service as bookings
from backend.app.bookings.agent import BookingAgent
from backend.app.bookings.parsing import (
    is_social_acknowledgement,
    parse_clock_label,
    wants_resend,
)
from backend.app.catalog.service import get_business
from backend.app.config import get_settings
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer
from backend.app.db.models.booking import Booking, DispatchOffer

FUTURE_DATE = (date.today() + timedelta(days=30)).isoformat()


def _agent(db: Session, wa_id: str) -> tuple[BookingAgent, object]:
    settings = get_settings()
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id=wa_id, bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    conversation.workflow_data = {}
    db.commit()
    return BookingAgent(db, OfflineProvider(), settings), conversation


def _drive_to_booking(agent: BookingAgent, conversation) -> str:
    reply = ""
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
        reply = agent.handle(conversation, message).text
    return reply


def _latest_booking(db: Session) -> Booking:
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    return booking


# ------------------------------------------------------------------ parsing


def test_social_acknowledgements_are_not_locations() -> None:
    for message in (
        "ohh thank you",
        "thank you so much",
        "thanks!",
        "ok perfect",
        "great, thanks",
        "bye",
        "شكرا",
        "شکر یہ",
        "धन्यवाद",
        "നന്ദി",
        "நன்றி",
        "ধন্যবাদ",
        "salamat",
    ):
        assert is_social_acknowledgement(message), message

    # Anything carrying real booking data must stay in the normal flow.
    for message in (
        "thanks, make it 30 people",
        "ok what time?",
        "yes 25 people",
        "Al Falah, Abu Dhabi",
        "6 pm",
        "thank you 2026",
        "no thanks, cancel it",
    ):
        assert not is_social_acknowledgement(message), message


def test_resend_intent_is_recognised_across_languages() -> None:
    for message in (
        "can you send the request again?",
        "please resend it",
        "send it again",
        "أرسل الطلب مرة أخرى",
        "دوبارہ بھیج دیں",
        "फिर से भेज दें",
        "വീണ്ടും അയക്കൂ",
        "மீண்டும் அனுப்புங்கள்",
        "আবার পাঠান",
        "ipadala muli",
    ):
        assert wants_resend(message), message
    for message in ("send me the menu", "where is my booking?", "hello again"):
        assert not wants_resend(message), message


def test_clock_label_keeps_what_the_customer_said() -> None:
    assert parse_clock_label("9pm") == "9:00 pm"
    assert parse_clock_label("make it 9:00 pm") == "9:00 pm"
    assert parse_clock_label("at 21:00") == "21:00"
    assert parse_clock_label("evening") is None


# ------------------------------------------------------- transcript regressions


def test_thank_you_after_booking_never_rewrites_the_address(db: Session) -> None:
    agent, conversation = _agent(db, "regression-thanks")
    _drive_to_booking(agent, conversation)

    booking = _latest_booking(db)
    address = booking.address_text
    status = booking.status
    offers_before = len(bookings.offers_for(db, booking))
    events_before = len(bookings.events_for(db, booking))
    assert status == bookings.OFFERED
    assert address == "Al Falah, Abu Dhabi"

    reply = agent.handle(conversation, "ohh thank you")

    db.refresh(booking)
    assert "changed the location" not in reply.text.lower()
    assert "location" not in reply.text.lower()
    assert booking.address_text == address
    assert booking.status == status
    assert len(bookings.offers_for(db, booking)) == offers_before
    assert len(bookings.events_for(db, booking)) == events_before

    flow = conversation.workflow_data["booking"]
    assert (flow.get("location") or {}).get("address_text") == address


def test_resend_request_does_a_real_lookup_and_resend(db: Session) -> None:
    agent, conversation = _agent(db, "regression-resend")
    _drive_to_booking(agent, conversation)

    booking = _latest_booking(db)
    notifications_before = len(bookings.notifications_for(db, booking))

    reply = agent.handle(conversation, "can you send the request again?")
    db.refresh(booking)

    assert "guess about that one" not in reply.text.lower()
    assert "again" in reply.text.lower()
    assert "driver" in reply.text.lower()

    event_types = [event.event_type for event in bookings.events_for(db, booking)]
    assert "request_resent" in event_types
    assert len(bookings.notifications_for(db, booking)) > notifications_before

    # A resend must not create a second booking or move the plan.
    assert booking.address_text == "Al Falah, Abu Dhabi"
    assert booking.status == bookings.OFFERED


def test_requested_clock_is_shown_and_kept_with_the_window(db: Session) -> None:
    agent, conversation = _agent(db, "regression-clock")
    for message in (
        "hi",
        "English",
        "My name is Asha",
        "Al Falah, Abu Dhabi",
        "yes",
        "25 people",
        FUTURE_DATE,
    ):
        agent.handle(conversation, message)

    review = agent.handle(conversation, "9pm").text
    assert "night" in review.lower()
    assert "9:00 pm" in review.lower()

    flow = conversation.workflow_data["booking"]
    assert flow["time"] == "20:00-22:00"
    assert flow["requested_time"] == "9:00 pm"

    agent.handle(conversation, "yes")
    booking = _latest_booking(db)
    assert "Requested time: 9:00 pm" in (booking.customer_note or "")


def test_location_stage_never_accepts_an_affirmation_as_an_address(db: Session) -> None:
    """A bare yes/no or window number is not an address.

    Previously a rejected map pin followed by "yes" was stored verbatim as the
    address ("we'll bring the van to: yes") and the conversation stuck.
    """
    agent, conversation = _agent(db, "regression-location-guard")
    for message in ("hi", "English", "My name is Asha"):
        agent.handle(conversation, message)

    for message in ("yes", "no", "1"):
        reply = agent.handle(conversation, message).text
        flow = conversation.workflow_data["booking"]
        assert flow.get("location") in (None, {}), message
        assert "where" in reply.lower() or "location" in reply.lower() or "address" in reply.lower()

    reply = agent.handle(conversation, "Villa 12, Al Falah, Abu Dhabi").text
    flow = conversation.workflow_data["booking"]
    assert "Villa 12" in flow["location"]["address_text"]
    assert "yes" not in flow["location"]["address_text"].lower()


def test_language_can_change_mid_chat_and_keeps_the_draft(db: Session) -> None:
    agent, conversation = _agent(db, "regression-language-mid")
    for message in (
        "hi",
        "1",
        "My name is Asha",
        "Al Falah, Abu Dhabi",
        "yes",
        "25 people",
    ):
        agent.handle(conversation, message)

    reply = agent.handle(conversation, "change to 2").text
    flow = conversation.workflow_data["booking"]
    assert flow["language"] == "ar"
    assert flow["stage"] == "date"
    assert flow["name"] == "Asha"
    assert flow["headcount"] == 25
    assert flow["location"]["address_text"] == "Al Falah, Abu Dhabi"
    assert any("\u0600" <= ch <= "\u06ff" for ch in reply), reply
    assert "didn't quite catch your name" not in reply.lower()


def test_language_change_at_name_stage_does_not_become_a_name(db: Session) -> None:
    agent, conversation = _agent(db, "regression-language-name")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "1")

    reply = agent.handle(conversation, "change to 2").text
    flow = conversation.workflow_data["booking"]
    assert flow["language"] == "ar"
    assert flow["stage"] == "name"
    assert "name" not in flow or not flow.get("name")
    assert any("\u0600" <= ch <= "\u06ff" for ch in reply), reply

    agent.handle(conversation, "Asha")
    flow = conversation.workflow_data["booking"]
    assert flow["name"] == "Asha"
    assert flow["stage"] == "location"


def test_bare_number_at_headcount_is_not_a_language_change(db: Session) -> None:
    agent, conversation = _agent(db, "regression-language-number")
    for message in ("hi", "1", "My name is Asha", "Al Falah, Abu Dhabi", "yes"):
        agent.handle(conversation, message)

    agent.handle(conversation, "1")
    flow = conversation.workflow_data["booking"]
    assert flow["language"] == "en"
    assert flow["headcount"] == 1
    assert flow["stage"] == "date"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("switch to Arabic", "ar"),
        ("reply in Urdu", "ur"),
        ("language 4", "hi"),
        ("speak Tamil", "ta"),
        ("Tagalog", "tl"),
        ("change to 8", "tl"),
        ("please use Malayalam", "ml"),
        ("I want to talk in Bengali", "bn"),
    ],
)
def test_language_change_phrasings_mid_chat(db: Session, message: str, expected: str) -> None:
    agent, conversation = _agent(db, f"regression-language-{expected}-{len(message)}")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "1")

    agent.handle(conversation, message)
    flow = conversation.workflow_data["booking"]
    assert flow["language"] == expected
    assert flow["stage"] == "name"


def test_language_change_at_review_keeps_the_plan_and_still_submits(db: Session) -> None:
    agent, conversation = _agent(db, "regression-language-review")
    for message in (
        "hi",
        "1",
        "My name is Asha",
        "Al Falah, Abu Dhabi",
        "yes",
        "25 people",
        FUTURE_DATE,
        "6 pm",
    ):
        agent.handle(conversation, message)

    reply = agent.handle(conversation, "change to 3").text
    flow = conversation.workflow_data["booking"]
    assert flow["language"] == "ur"
    assert flow["stage"] == "review"
    assert flow["name"] == "Asha"
    assert flow["headcount"] == 25
    assert flow["date"] == FUTURE_DATE
    assert flow["time"] == "18:00-20:00"
    assert flow["location"]["address_text"] == "Al Falah, Abu Dhabi"
    assert any("\u0600" <= ch <= "\u06ff" for ch in reply), reply

    agent.handle(conversation, "yes")
    booking = _latest_booking(db)
    assert booking.status == "OFFERED"


def test_rejection_reason_is_persisted_and_visible_to_admin(
    client: TestClient, db: Session, monkeypatch
) -> None:
    agent, conversation = _agent(db, "regression-reject")
    _drive_to_booking(agent, conversation)
    booking = _latest_booking(db)

    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    driver_id = offer.driver_id

    bookings.driver_reject(
        db,
        get_settings(),
        booking.id,
        driver_id,
        note="Van is in the workshop",
        provider=None,
    )
    db.refresh(offer)
    assert offer.status == "REJECTED"
    assert offer.response_note == "Van is in the workshop"
    assert offer.responded_at is not None

    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "regression@oasis.local")
    monkeypatch.setenv("ADMIN_BOOTSTRAP_PASSWORD", "very-secure-password")
    get_settings.cache_clear()
    assert client.post("/api/admin/bootstrap").status_code == 201
    login = client.post(
        "/api/admin/login",
        json={"email": "regression@oasis.local", "password": "very-secure-password"},
    )
    assert login.status_code == 200

    detail = client.get(f"/api/admin/bookings/{booking.id}")
    assert detail.status_code == 200
    rejected = [
        item
        for item in detail.json()["offers"]
        if item["driver_id"] == driver_id and item["status"] == "REJECTED"
    ]
    assert rejected, detail.json()["offers"]
    assert rejected[0]["response_note"] == "Van is in the workshop"
    assert rejected[0]["driver_name"]
    assert rejected[0]["responded_at"]
