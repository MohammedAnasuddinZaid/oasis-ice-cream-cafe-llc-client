"""Booking, dispatch and driver-portal behaviour for Oasis Ice Cream Cafe.

These replace the legacy product/cart/order tests: the product is now a van
booking, so the tests drive the conversational flow, the deterministic dispatch
rules and the three connected views (customer, admin, driver).
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.provider import AgentDecision, AIProvider
from backend.app.ai.providers.mock import OfflineProvider
from backend.app.bookings import service as bookings
from backend.app.bookings.agent import BookingAgent
from backend.app.bookings.i18n import LANGUAGE_MENU, LANGUAGE_NAMES, SUPPORTED_LANGUAGES
from backend.app.bookings.location import assess_location
from backend.app.bookings.parsing import (
    detect_language,
    parse_date_detail,
    parse_headcount,
    parse_name,
    parse_time_slot,
    wants_human,
)
from backend.app.catalog.service import get_business
from backend.app.config import get_settings
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer
from backend.app.db.base import utcnow
from backend.app.db.models.booking import Booking, DispatchOffer, Driver
from backend.app.db.models.conversation import Message
from backend.app.errors import InvalidInput
from backend.app.security.auth import create_admin

FUTURE_DATE = (date.today() + timedelta(days=30)).isoformat()


def _agent(db: Session, wa_id: str = "booking-user") -> tuple[BookingAgent, object]:
    settings = get_settings()
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id=wa_id, bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    conversation.workflow_data = {}
    db.commit()
    return BookingAgent(db, OfflineProvider(), settings), conversation


def _drive_to_booking(
    agent: BookingAgent,
    conversation,
    *,
    area: str = "Al Falah, Abu Dhabi",
    headcount: str = "25 people",
) -> str:
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    agent.handle(conversation, "My name is Asha")
    agent.handle(conversation, area)
    agent.handle(conversation, "yes")
    agent.handle(conversation, headcount)
    agent.handle(conversation, FUTURE_DATE)
    agent.handle(conversation, "6 pm")
    reply = agent.handle(conversation, "yes")
    return reply.text


# --------------------------------------------------------------------- parsing


def test_language_menu_covers_every_supported_language() -> None:
    assert len(SUPPORTED_LANGUAGES) == 8
    for code in SUPPORTED_LANGUAGES:
        assert LANGUAGE_NAMES[code] in LANGUAGE_MENU


def test_language_detection_for_names_and_numbers() -> None:
    assert detect_language("English") == "en"
    assert detect_language("العربية") == "ar"
    assert detect_language("2") == SUPPORTED_LANGUAGES[1]
    assert detect_language("8") == "tl"
    assert detect_language("മലയാളം") == "ml"
    assert detect_language("nonsense-word") is None


def test_headcount_and_time_parsing() -> None:
    assert parse_headcount("25 people") == 25
    assert parse_headcount("about forty guests") == 40
    assert parse_headcount("6pm") is None
    assert parse_time_slot("6 pm") == "18:00-20:00"
    assert parse_time_slot("evening") == "18:00-20:00"
    # Numbered window-menu selection must be honoured ("5" -> evening window).
    assert parse_time_slot("5") == "18:00-20:00"
    assert parse_time_slot("no idea") is None


# ---------------------------------------------------------------- serviceability


def test_serviceability_inside_uae_matches_a_zone(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    from backend.app.catalog.service import get_business_settings

    zones = get_business_settings(db, business.id).delivery_zones
    result = assess_location(text="Al Falah, Abu Dhabi", zones=zones, allow_network=False)
    assert result.is_serviceable
    assert result.area == "AL FALAH"


def test_serviceability_rejects_a_legacy_hyderabad_address(db: Session) -> None:
    business = get_business(db)
    assert business is not None
    from backend.app.catalog.service import get_business_settings

    zones = get_business_settings(db, business.id).delivery_zones
    result = assess_location(text="Banjara Hills, Hyderabad, India", zones=zones, allow_network=False)
    assert result.is_outside_uae


# ----------------------------------------------------------------- conversation


def test_agent_creates_a_booking_and_offers_a_driver(db: Session) -> None:
    agent, conversation = _agent(db, "happy-user")
    reply = _drive_to_booking(agent, conversation)
    assert "sent it to our drivers" in reply.lower() or "request is in" in reply.lower()

    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    assert booking.status == bookings.OFFERED
    assert booking.headcount == 25
    assert booking.event_date == FUTURE_DATE
    assert booking.area == "AL FALAH"
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None


def test_agent_respects_a_chosen_language(db: Session) -> None:
    agent, conversation = _agent(db, "arabic-user")
    menu = agent.handle(conversation, "hi").text
    assert "English" in menu and "العربية" in menu
    arabic_reply = agent.handle(conversation, "2").text
    assert "بالعربية" in arabic_reply
    # The next step is asked in Arabic too (the location question uses "أين").
    next_reply = agent.handle(conversation, "أنا سارة").text
    assert "أين" in next_reply


def test_no_driver_available_flags_intervention(db: Session) -> None:
    for driver in db.scalars(select(Driver)).all():
        driver.active = False
    db.commit()

    agent, conversation = _agent(db, "no-driver-user")
    reply = _drive_to_booking(agent, conversation)
    assert "honest" in reply.lower() or "none of our drivers" in reply.lower()

    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    assert booking.status == bookings.PENDING_DISPATCH
    assert booking.needs_intervention is True


# -------------------------------------------------------------------- dispatch


def test_driver_accept_confirms_and_notifies(db: Session) -> None:
    settings = get_settings()
    agent, conversation = _agent(db, "accept-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None

    accepted = bookings.driver_accept(
        db, settings, booking.id, offer.driver_id, note="on my way", provider=None
    )
    assert accepted.status == bookings.CONFIRMED
    assert accepted.driver_id == offer.driver_id
    notifications = bookings.notifications_for(db, accepted)
    assert any(n.purpose == "driver_confirmed" for n in notifications)


def test_driver_reject_offers_the_next_driver(db: Session) -> None:
    settings = get_settings()
    agent, conversation = _agent(db, "reject-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    first_offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert first_offer is not None

    outcome = bookings.driver_reject(
        db, settings, booking.id, first_offer.driver_id, note="busy", provider=None
    )
    assert outcome.booking.status in {bookings.OFFERED, bookings.PENDING_DISPATCH}
    # The rejecting driver must not be offered the same job twice.
    second = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.status == "PENDING",
            DispatchOffer.driver_id != first_offer.driver_id,
        )
    )
    if outcome.booking.status == bookings.OFFERED:
        assert second is not None


def test_admin_can_assign_a_driver_to_a_stranded_booking(db: Session) -> None:
    settings = get_settings()
    for driver in db.scalars(select(Driver)).all():
        driver.active = False
    db.commit()

    agent, conversation = _agent(db, "stranded-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    assert booking.needs_intervention is True

    rashid = db.scalar(select(Driver).where(Driver.name == "Rashid"))
    assert rashid is not None
    rashid.active = True
    db.commit()
    confirmed = bookings.admin_assign_driver(db, settings, booking, rashid)
    assert confirmed.status == bookings.CONFIRMED
    assert confirmed.needs_intervention is False


def test_reschedule_then_cancel_a_booking(db: Session) -> None:
    settings = get_settings()
    agent, conversation = _agent(db, "change-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None

    new_date = (date.today() + timedelta(days=45)).isoformat()
    outcome = bookings.reschedule_booking(
        db, settings, booking, event_date=new_date, time_slot="12:00-14:00", provider=None
    )
    assert outcome.booking.event_date == new_date
    assert outcome.booking.time_slot == "12:00-14:00"

    cancelled = bookings.cancel_booking(
        db, settings, outcome.booking, actor_type="customer", reason="plans changed"
    )
    assert cancelled.status == bookings.CANCELLED


# ------------------------------------------------------------------- admin API


def _login_admin(client: TestClient, db: Session) -> str:
    create_admin(db, email="oasis-admin@test.local", password="DispatchPass123!", full_name="Test")
    response = client.post(
        "/api/admin/login",
        json={"email": "oasis-admin@test.local", "password": "DispatchPass123!"},
    )
    assert response.status_code == 200
    csrf = response.cookies.get("frosty_csrf")
    assert csrf
    return csrf


def test_admin_dashboard_lists_and_manages_bookings(client: TestClient, db: Session) -> None:
    csrf = _login_admin(client, db)
    agent, conversation = _agent(db, "admin-api-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None

    overview = client.get("/api/admin/dispatch")
    assert overview.status_code == 200
    body = overview.json()
    assert "counts" in body and "drivers" in body

    listing = client.get("/api/admin/bookings")
    assert listing.status_code == 200
    references = {item["reference"] for item in listing.json()["items"]}
    assert booking.reference in references

    detail = client.get(f"/api/admin/bookings/{booking.id}").json()
    assert detail["offers"]

    completed = client.post(
        f"/api/admin/bookings/{booking.id}/complete",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    # Completing an offered (not yet confirmed) booking is refused; confirm it first.
    assert completed.status_code in (200, 400)

    driver_id = detail["offers"][0]["driver_id"]
    assigned = client.post(
        f"/api/admin/bookings/{booking.id}/driver/assign",
        json={"driver_id": driver_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert assigned.status_code == 200
    assert assigned.json()["status"] == bookings.CONFIRMED


def test_admin_can_create_a_driver(client: TestClient, db: Session) -> None:
    csrf = _login_admin(client, db)
    created = client.post(
        "/api/admin/drivers",
        json={
            "name": "New Driver",
            "phone": "+971500000099",
            "password": "BrandNewPass1!",
            "vehicle_label": "Van 9",
            "service_areas": ["Dubai"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    assert created.json()["phone"] == "+971500000099"


def test_admin_driver_detail_returns_360_snapshot(client: TestClient, db: Session) -> None:
    _login_admin(client, db)
    agent, conversation = _agent(db, "driver360-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    driver = db.get(Driver, offer.driver_id)
    assert driver is not None

    detail = client.get(f"/api/admin/drivers/{driver.id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["driver"]["id"] == driver.id
    assert body["driver"]["name"] == driver.name
    assert body["performance"]["offers"] >= 1
    assert body["history"]
    assert body["history"][0]["offer"]["status"] == "PENDING"
    assert body["history"][0]["booking_status"] == booking.status
    assert body["availability"]["status"]
    assert "timeline" in body


def test_admin_driver_detail_unknown_driver_is_404(client: TestClient, db: Session) -> None:
    _login_admin(client, db)
    response = client.get(f"/api/admin/drivers/{uuid4().hex}")
    assert response.status_code == 404


# ------------------------------------------------------------------ driver API


def test_driver_portal_accepts_a_job(client: TestClient, db: Session) -> None:
    agent, conversation = _agent(db, "driver-api-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    driver = db.get(Driver, offer.driver_id)
    assert driver is not None

    login = client.post(
        "/api/driver/login",
        json={"phone": driver.phone, "password": "OasisDriver2026!"},
    )
    assert login.status_code == 200
    me = client.get("/api/driver/me").json()
    csrf = me["csrf"]

    jobs = client.get("/api/driver/jobs").json()
    assert any(job["reference"] == booking.reference for job in jobs["offers"])

    accept = client.post(
        f"/api/driver/jobs/{offer.id}/accept",
        json={"note": "see you then"},
        headers={"X-CSRF-Token": csrf},
    )
    assert accept.status_code == 200
    assert accept.json()["booking"]["status"] == bookings.CONFIRMED


def test_expired_offer_is_refused_and_booking_returns_to_dispatch(db: Session) -> None:
    agent, conversation = _agent(db, "expired-user")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    offer.expires_at = utcnow() - timedelta(seconds=60)
    db.commit()

    with pytest.raises(InvalidInput):
        bookings.driver_accept(db, get_settings(), booking.id, offer.driver_id, provider=None)

    db.expire_all()
    booking = db.get(Booking, booking.id)
    offer = db.get(DispatchOffer, offer.id)
    assert booking is not None and offer is not None
    assert offer.status == "EXPIRED"
    assert booking.status == bookings.PENDING_DISPATCH


# ------------------------------------------------- conversational regressions


def test_parse_name_strips_conversational_lead_ins() -> None:
    # From the real transcript: the bot used to re-ask for the name forever.
    assert parse_name("You Can call me Anas") == "Anas"
    assert parse_name("you can call me anas") == "Anas"
    assert parse_name("please call me Asha") == "Asha"
    assert parse_name("My name is Asha") == "Asha"
    assert parse_name("I'm Sara") == "Sara"
    assert parse_name("just Anas") == "Anas"
    assert parse_name("Anas") == "Anas"
    assert parse_name("what should I call you?") is None
    # From the reported transcript: the "call me" idiom after an unrelated
    # leading word must still strip the idiom, not store the raw sentence.
    assert parse_name("humm call me sad") == "Sad"
    assert parse_name("Humm Call Me Sad") == "Sad"


def test_headcount_understands_natural_phrases() -> None:
    assert parse_headcount("we'll be 40") == 40
    assert parse_headcount("40 now") == 40
    assert parse_headcount("party of 12") == 12
    assert parse_headcount("make it 30") == 30
    # A date or a time must never be read as a guest count.
    assert parse_headcount("25 December") is None
    assert parse_headcount("8pm") is None


def test_fuzzy_month_typo_is_tolerated() -> None:
    result = parse_date_detail("25 decmeber", date.today())
    assert result.value is not None
    assert result.value.endswith("-12-25")


def test_question_shaped_location_is_not_hijacked(db: Session) -> None:
    agent, conversation = _agent(db, "jumeirah-question-user")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    agent.handle(conversation, "You Can call me Anas")
    reply = agent.handle(conversation, "Jumeirah Burj Al Arab works?")

    flow = conversation.workflow_data["booking"]
    # The place answer advanced the flow instead of falling into the AI fallback.
    assert flow["stage"] == "confirm_location"
    assert flow["location"]["address_text"].startswith("Jumeirah Burj Al Arab")
    assert "Jumeirah Burj Al Arab" in reply.text


def test_name_invalid_message_instead_of_repeating_question(db: Session) -> None:
    agent, conversation = _agent(db, "bad-name-user")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    reply = agent.handle(conversation, "12345")
    assert "name" in reply.text.lower()
    assert conversation.workflow_data["booking"]["stage"] == "name"


def test_post_confirmation_time_change_redispatches(db: Session) -> None:
    settings = get_settings()
    agent, conversation = _agent(db, "post-confirm-time")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    bookings.driver_accept(db, settings, booking.id, offer.driver_id, provider=None)
    db.refresh(booking)
    assert booking.status == bookings.CONFIRMED

    reply = agent.handle(conversation, "Actually can we change the time to 12 pm?")
    db.refresh(booking)
    assert booking.time_slot == "12:00-14:00"
    # The old acceptance is void, so the job is honestly re-offered.
    assert booking.status in {bookings.OFFERED, bookings.PENDING_DISPATCH}
    assert "checking with our drivers" in reply.text.lower() or "drivers" in reply.text.lower()


def test_post_confirmation_name_change_keeps_driver(db: Session) -> None:
    settings = get_settings()
    agent, conversation = _agent(db, "post-confirm-name")
    _drive_to_booking(agent, conversation)
    booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
    assert booking is not None
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    )
    assert offer is not None
    bookings.driver_accept(db, settings, booking.id, offer.driver_id, provider=None)

    agent.handle(conversation, "change my name to Noura")
    db.refresh(booking)
    assert booking.customer_name == "Noura"
    # A name edit does not invalidate the driver's promise.
    assert booking.status == bookings.CONFIRMED


def test_a_guest_count_is_never_read_as_a_clock_time() -> None:
    assert parse_headcount("can we do 7 instead") == 7
    assert parse_headcount("7 instead") == 7
    assert parse_headcount("make it 20") == 20
    # The number in a guest count must not become a 20:00 or 12:00 booking.
    assert parse_time_slot("20 guests") is None
    assert parse_time_slot("make it 20") is None
    assert parse_time_slot("12 people") is None
    assert parse_time_slot("6 pm") == "18:00-20:00"
    # An explicit clock marker after "make it" is still a real time.
    assert parse_time_slot("actually make it 8pm") == "20:00-22:00"
    assert parse_time_slot("make it 9:00 pm") == "20:00-22:00"


def test_multi_field_change_applies_location_and_guests(db: Session) -> None:
    agent, conversation = _agent(db, "multi-field-user")
    _drive_to_booking(agent, conversation)

    reply = agent.handle(
        conversation, "change the address to Al Shamkha and make it 30 guests"
    )
    flow = conversation.workflow_data["booking"]
    assert flow["headcount"] == 30
    assert "Al Shamkha" in flow["location"]["address_text"]
    # The guest count must not have hijacked the time window.
    assert flow["time"] == "18:00-20:00"
    assert "night" not in reply.text.lower()


def test_address_request_without_a_new_address_keeps_guests(db: Session) -> None:
    agent, conversation = _agent(db, "address-guests-user")
    _drive_to_booking(agent, conversation)

    reply = agent.handle(conversation, "change the address and make it 20 guests")
    flow = conversation.workflow_data["booking"]
    assert flow["headcount"] == 20
    # No address was given, so the old one is kept and we ask for the new one.
    assert flow["location"]["address_text"].startswith("Al Falah")
    assert "make it 20 guests" not in flow["location"]["address_text"]
    assert flow.get("change_pending") == "location"
    assert "where is the celebration" in reply.text.lower()


def test_make_it_a_clock_time_at_review_is_not_read_as_a_guest_count(db: Session) -> None:
    agent, conversation = _agent(db, "review-clock-user")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    agent.handle(conversation, "My name is Asha")
    agent.handle(conversation, "Al Falah, Abu Dhabi")
    agent.handle(conversation, "yes")
    agent.handle(conversation, "20")
    agent.handle(conversation, FUTURE_DATE)
    agent.handle(conversation, "6 pm")
    assert conversation.workflow_data["booking"]["stage"] == "review"

    reply = agent.handle(conversation, "actually make it 8pm")
    flow = conversation.workflow_data["booking"]
    assert flow["time"] == "20:00-22:00"
    assert flow["headcount"] == 20
    assert "night" in reply.text.lower()


def test_human_request_detection_is_not_overeager() -> None:
    assert wants_human("can a real person help me?")
    assert wants_human("I want to talk to a human")
    assert wants_human("can I speak to an agent please")
    assert wants_human("أريد التحدث مع شخص حقيقي")
    # Ordinary booking questions must not be mistaken for an escalation.
    assert not wants_human("do you have staff to serve 50 people?")
    assert not wants_human("what time can the van arrive?")
    assert not wants_human("20 guests")


def test_human_handoff_request_is_recorded_and_pauses_bot(db: Session) -> None:
    agent, conversation = _agent(db, "handoff-user")
    _drive_to_booking(agent, conversation)

    ack = agent.handle(conversation, "can a real person help me?")
    assert conversation.handoff_status == "PENDING"
    assert "team" in ack.text.lower()

    # While a human is pending the bot must not keep answering the booking flow.
    hold = agent.handle(conversation, "what time is my booking?")
    assert "team" in hold.text.lower()

    resumed = agent.handle(conversation, "cancel")
    assert conversation.handoff_status == "RESOLVED"
    assert "back" in resumed.text.lower()


def test_past_date_is_reported_honestly(db: Session) -> None:
    agent, conversation = _agent(db, "past-date-user")
    agent.handle(conversation, "hi")
    agent.handle(conversation, "English")
    agent.handle(conversation, "My name is Asha")
    agent.handle(conversation, "Al Falah, Abu Dhabi")
    agent.handle(conversation, "yes")
    agent.handle(conversation, "20")

    reply = agent.handle(conversation, "1 January 2020")
    assert "passed" in reply.text.lower()
    assert conversation.workflow_data["booking"]["stage"] == "date"


class _CapturingProvider(AIProvider):
    name = "capturing"

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    def generate_decision(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tools,
        model,
        timeout_seconds,
        max_output_tokens,
    ) -> AgentDecision:
        self.calls.append({"system": system_prompt, "user": user_prompt})
        return AgentDecision(
            tool="answer_question", arguments={"answer": "Yes, there is parking."}
        )


def test_ai_answer_receives_booking_context_and_language(db: Session) -> None:
    settings = get_settings().model_copy(
        update={"ai_enabled": True, "ai_provider": "openai_compatible"}
    )
    business = get_business(db)
    assert business is not None
    customer, _ = get_or_create_customer(db, business.id, wa_id="ai-context-user", bsuid=None)
    conversation = get_or_create_conversation(db, customer.id, business.id)
    conversation.workflow_data = {
        "booking": {
            "stage": "done",
            "language": "en",
            "name": "Asha",
            "location": {"address_text": "Al Falah, Abu Dhabi"},
            "headcount": 25,
            "date": FUTURE_DATE,
            "time": "18:00-20:00",
        }
    }
    db.commit()
    db.add(
        Message(
            conversation_id=conversation.id,
            direction="INBOUND",
            message_type="text",
            text_preview="we will have a bouncy castle too",
        )
    )
    db.commit()

    provider = _CapturingProvider()
    agent = BookingAgent(db, provider, settings)
    answer = agent._ai_answer(
        conversation, conversation.workflow_data["booking"], "is there parking?", "en"
    )

    assert answer == "Yes, there is parking."
    assert provider.calls, "the AI provider should have been called"
    prompt = provider.calls[0]["user"]
    assert "Al Falah, Abu Dhabi" in prompt
    assert "we will have a bouncy castle too" in prompt
    assert "English" in provider.calls[0]["system"]


def test_driver_offer_never_leaks_into_customer_chat(client: TestClient, db: Session) -> None:
    sender = "leak-check-user"

    def send(message: str) -> None:
        response = client.post(
            "/api/mock/inbound", json={"message": message, "sender": sender}
        )
        assert response.status_code == 200

    send("hi")
    send("English")
    send("My name is Asha")
    send("Al Falah, Abu Dhabi")
    send("yes")
    send("25 people")
    send(FUTURE_DATE)
    send("6 pm")
    send("yes")

    history = client.get(f"/api/mock/conversations/{sender}").json()
    assert history["exists"] is True
    transcript = " ".join(item["text"] for item in history["messages"]).lower()
    # The driver offer text must never appear in the customer's conversation.
    assert "new oasis booking" not in transcript
    assert "oas-" not in transcript

