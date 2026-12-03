"""Booking and dispatch business logic.

Deterministic rules own every state change. A driver offer is a real record, an
acceptance is committed before the customer is told, and "no driver" is shown
honestly rather than dressed up as a confirmation.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.bookings.i18n import SLOT_KEYS, format_date_human, normalize_language, t
from backend.app.bookings.location import maps_link
from backend.app.config import Settings
from backend.app.db.base import as_utc, utcnow
from backend.app.db.models.booking import (
    Booking,
    BookingEvent,
    BookingNotification,
    DispatchOffer,
    Driver,
)
from backend.app.db.models.business import Business
from backend.app.db.models.conversation import Conversation
from backend.app.db.models.customer import Customer
from backend.app.errors import InvalidInput, NotFound
from backend.app.whatsapp.client import MessagingProvider, build_messaging_provider
from backend.app.whatsapp.service import dispatch as dispatch_whatsapp

logger = logging.getLogger(__name__)

PENDING_DISPATCH = "PENDING_DISPATCH"
OFFERED = "OFFERED"
AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
CONFIRMED = "CONFIRMED"
CANCELLED = "CANCELLED"
COMPLETED = "COMPLETED"
RESCHEDULE_REQUESTED = "RESCHEDULE_REQUESTED"

ACTIVE_STATUSES = (PENDING_DISPATCH, OFFERED, AWAITING_CUSTOMER, CONFIRMED, RESCHEDULE_REQUESTED)
CLOSED_STATUSES = (CANCELLED, COMPLETED)


@dataclass
class DispatchOutcome:
    booking: Booking
    offered_driver: Driver | None
    intervention_needed: bool


@dataclass
class ResendOutcome:
    booking: Booking
    result: str
    driver: Driver | None = None


@dataclass
class DraftBooking:
    customer_name: str
    language: str = "en"
    phone_number: str = ""
    address_text: str = ""
    location_lat: float | None = None
    location_lng: float | None = None
    maps_url: str | None = None
    location_source: str = "manual"
    area: str = ""
    serviceability: str = "UNKNOWN"
    headcount: int = 0
    event_date: str = ""
    time_slot: str = ""
    customer_note: str = ""


def slot_label(language: str, slot: str) -> str:
    key = SLOT_KEYS.get(slot)
    return t(language, "slot_" + key) if key else slot


def human_date(value: str, language: str) -> str:
    return format_date_human(value, language)


def record_event(
    db: Session,
    booking: Booking,
    event_type: str,
    *,
    actor_type: str = "system",
    actor_id: str = "",
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> BookingEvent:
    event = BookingEvent(
        booking_id=booking.id,
        event_type=event_type,
        actor_type=actor_type,
        actor_id=actor_id[:128],
        details=details or {},
        created_at=utcnow(),
    )
    db.add(event)
    if commit:
        db.commit()
    return event


def _new_reference(db: Session) -> str:
    for _ in range(12):
        reference = "OAS-" + secrets.token_hex(3).upper()
        if db.scalar(select(Booking.id).where(Booking.reference == reference)) is None:
            return reference
    raise InvalidInput("Could not allocate a booking reference; please try again")


def _normalize_area(value: str) -> str:
    return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in value).split())


def driver_covers(driver: Driver, area: str) -> bool:
    areas = [str(item) for item in (driver.service_areas or []) if str(item).strip()]
    if not areas:
        return True
    wanted = _normalize_area(area)
    if not wanted:
        return True
    return any(
        _normalize_area(item) in wanted or wanted in _normalize_area(item) for item in areas
    )


def eligible_drivers(db: Session, business_id: str, area: str) -> list[Driver]:
    drivers = list(
        db.scalars(
            select(Driver)
            .where(Driver.business_id == business_id, Driver.active.is_(True))
            .order_by(Driver.created_at.asc(), Driver.name.asc())
        ).all()
    )
    return [driver for driver in drivers if driver_covers(driver, area)]


def create_booking(
    db: Session,
    *,
    business: Business,
    customer: Customer,
    conversation: Conversation | None,
    draft: DraftBooking,
) -> Booking:
    phone = draft.phone_number or customer.phone_number or customer.whatsapp_id
    booking = Booking(
        reference=_new_reference(db),
        business_id=business.id,
        customer_id=customer.id,
        conversation_id=conversation.id if conversation else None,
        customer_name=draft.customer_name[:150],
        language=normalize_language(draft.language),
        phone_number=(phone or "")[:50],
        address_text=draft.address_text[:2000],
        location_lat=draft.location_lat,
        location_lng=draft.location_lng,
        maps_url=draft.maps_url,
        location_source=draft.location_source,
        area=draft.area[:120],
        serviceability=draft.serviceability,
        headcount=draft.headcount,
        event_date=draft.event_date,
        time_slot=draft.time_slot,
        customer_note=draft.customer_note[:1000],
        status=PENDING_DISPATCH,
        needs_intervention=False,
    )
    db.add(booking)
    db.flush()
    record_event(
        db,
        booking,
        "booking_created",
        actor_type="customer",
        actor_id=customer.id,
        details={
            "headcount": draft.headcount,
            "event_date": draft.event_date,
            "time_slot": draft.time_slot,
            "area": draft.area,
            "serviceability": draft.serviceability,
        },
        commit=False,
    )
    db.commit()
    db.refresh(booking)
    return booking


def submit_booking(
    db: Session,
    settings: Settings,
    *,
    business: Business,
    customer: Customer,
    conversation: Conversation | None,
    draft: DraftBooking,
    notify_customer_immediately: bool = False,
    provider: MessagingProvider | None = None,
) -> DispatchOutcome:
    booking = create_booking(
        db, business=business, customer=customer, conversation=conversation, draft=draft
    )
    driver = offer_next_driver(db, settings, booking, provider=provider)
    if driver is None and notify_customer_immediately:
        notify_customer(
            db,
            settings,
            booking,
            t(
                booking.language,
                "submitted_no_driver",
                name=booking.customer_name,
                date=human_date(booking.event_date, booking.language),
                time=slot_label(booking.language, booking.time_slot),
            ),
            purpose="no_driver",
            provider=provider,
        )
    return DispatchOutcome(
        booking=booking,
        offered_driver=driver,
        intervention_needed=booking.needs_intervention,
    )


def _driver_offer_text(booking: Booking, driver: Driver) -> str:
    language = booking.language
    date_text = human_date(booking.event_date, language or "en")
    time_text = slot_label(language or "en", booking.time_slot)
    address = booking.address_text or booking.area or "the customer address"
    note = f"\nNote: {booking.customer_note}" if booking.customer_note else ""
    return (
        f"New Oasis booking {booking.reference}\n"
        f"Customer: {booking.customer_name}\n"
        f"Date: {date_text}\n"
        f"Time: {time_text}\n"
        f"Guests: {booking.headcount}\n"
        f"Area: {booking.area or 'to be confirmed'}\n"
        f"Address: {address}{note}\n\n"
        f"Please open your driver portal to accept or decline."
    )


def offer_next_driver(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    provider: MessagingProvider | None = None,
    exclude_driver_ids: set[str] | None = None,
    reoffer: bool = False,
) -> Driver | None:
    if booking.status in CLOSED_STATUSES or booking.status == CONFIRMED:
        return None

    # A rejected offer is final for that request. A reschedule or a real change
    # to the plan is a new request, so re-checking the same driver is allowed.
    already_offered = (
        set()
        if reoffer
        else set(
            db.scalars(
                select(DispatchOffer.driver_id).where(DispatchOffer.booking_id == booking.id)
            ).all()
        )
    )
    excluded = set(exclude_driver_ids or set()) | already_offered
    candidates = [
        driver
        for driver in eligible_drivers(db, booking.business_id, booking.area)
        if driver.id not in excluded
    ]
    if not candidates:
        booking.status = PENDING_DISPATCH
        booking.driver_id = None
        booking.needs_intervention = True
        record_event(
            db,
            booking,
            "no_driver_available",
            details={"area": booking.area},
            commit=False,
        )
        _notify_admin(
            db,
            booking,
            purpose="intervention_needed",
            text=(
                f"Booking {booking.reference} needs a driver. "
                f"Area: {booking.area or 'unknown'}, {booking.event_date} {booking.time_slot}, "
                f"{booking.headcount} guests."
            ),
        )
        db.commit()
        db.refresh(booking)
        return None

    driver = candidates[0]
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.driver_id == driver.id,
        )
    )
    if offer is None:
        offer = DispatchOffer(booking_id=booking.id, driver_id=driver.id)
        db.add(offer)
    offer.status = "PENDING"
    offer.channel = "portal"
    offer.message = _driver_offer_text(booking, driver)
    offer.response_note = ""
    offer.responded_at = None
    booking.status = OFFERED
    booking.driver_id = None
    booking.needs_intervention = False
    booking.last_offer_at = utcnow()
    record_event(
        db,
        booking,
        "offer_sent",
        actor_type="system",
        details={"driver_id": driver.id, "driver_name": driver.name},
        commit=False,
    )
    db.flush()
    _notify_driver(db, settings, booking, driver, offer, provider=provider)
    db.commit()
    db.refresh(booking)
    return driver


def _notify_driver(
    db: Session,
    settings: Settings,
    booking: Booking,
    driver: Driver,
    offer: DispatchOffer,
    *,
    provider: MessagingProvider | None = None,
) -> None:
    text = offer.message or _driver_offer_text(booking, driver)
    if driver.phone:
        _send_message(
            db,
            settings,
            booking=booking,
            recipient=driver.phone,
            recipient_type="driver",
            text=text,
            purpose="booking_offer",
            provider=provider,
        )
    else:
        db.add(
            BookingNotification(
                booking_id=booking.id,
                recipient_type="driver",
                recipient=driver.id,
                channel="portal",
                purpose="booking_offer",
                text=text,
                status="SENT",
                simulated=True,
                sent_at=utcnow(),
            )
        )


def _notify_admin(db: Session, booking: Booking, *, purpose: str, text: str) -> None:
    db.add(
        BookingNotification(
            booking_id=booking.id,
            recipient_type="admin",
            recipient="dashboard",
            channel="dashboard",
            purpose=purpose,
            text=text,
            status="QUEUED",
            simulated=True,
        )
    )


def notify_customer(
    db: Session,
    settings: Settings,
    booking: Booking,
    text: str,
    *,
    purpose: str,
    provider: MessagingProvider | None = None,
) -> BookingNotification:
    return _send_message(
        db,
        settings,
        booking=booking,
        recipient=booking.phone_number,
        recipient_type="customer",
        text=text,
        purpose=purpose,
        provider=provider,
    )


def _send_message(
    db: Session,
    settings: Settings,
    *,
    booking: Booking,
    recipient: str,
    recipient_type: str,
    text: str,
    purpose: str,
    provider: MessagingProvider | None = None,
) -> BookingNotification:
    notification = BookingNotification(
        booking_id=booking.id,
        recipient_type=recipient_type,
        recipient=recipient[:128],
        channel="whatsapp",
        purpose=purpose,
        text=text[:4000],
        status="QUEUED",
        simulated=not settings.is_live_whatsapp,
    )
    db.add(notification)
    db.flush()

    if not recipient:
        notification.status = "FAILED"
        notification.error = "No recipient number"
        db.commit()
        db.refresh(notification)
        return notification

    owned_provider = provider is None
    active_provider = provider or build_messaging_provider(settings)
    try:
        result = dispatch_whatsapp(
            db,
            active_provider,
            recipient,
            text,
            # Only customer messages belong to the customer's conversation.
            # Driver/admin traffic must never surface in the customer chat.
            conversation_id=booking.conversation_id if recipient_type == "customer" else None,
        )
        notification.status = "SENT" if result.accepted else "FAILED"
        notification.simulated = result.simulated
        notification.provider_message_id = result.provider_message_id
        notification.error = result.error
        notification.sent_at = utcnow() if result.accepted else None
    except Exception as exc:  # provider failures must not roll back the booking change
        notification.status = "FAILED"
        notification.error = type(exc).__name__
        logger.exception("booking_notification_failed")
    finally:
        if owned_provider and hasattr(active_provider, "close"):
            active_provider.close()
    db.commit()
    db.refresh(notification)
    return notification


def _get_pending_offer(db: Session, booking_id: str, driver_id: str) -> DispatchOffer:
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking_id,
            DispatchOffer.driver_id == driver_id,
            DispatchOffer.status == "PENDING",
        )
    )
    if offer is None:
        raise InvalidInput("That offer is no longer available")
    return offer


def driver_accept(
    db: Session,
    settings: Settings,
    booking_id: str,
    driver_id: str,
    *,
    note: str = "",
    provider: MessagingProvider | None = None,
) -> Booking:
    offer = _get_pending_offer(db, booking_id, driver_id)
    booking = db.get(Booking, booking_id)
    driver = db.get(Driver, driver_id)
    if booking is None or driver is None:
        raise NotFound("Booking or driver not found")
    if booking.status not in {PENDING_DISPATCH, OFFERED, RESCHEDULE_REQUESTED}:
        raise InvalidInput("This booking is not open for acceptance")

    if offer.expires_at is not None and as_utc(offer.expires_at) < utcnow():
        # An offer that was never answered in time is expired, never accepted.
        offer.status = "EXPIRED"
        offer.responded_at = offer.responded_at or utcnow()
        record_event(
            db,
            booking,
            "offer_expired",
            actor_type="system",
            details={"driver_id": driver.id, "driver_name": driver.name},
            commit=False,
        )
        booking.status = PENDING_DISPATCH
        db.commit()
        db.refresh(booking)
        raise InvalidInput("This offer has expired. Please ask the team to send a fresh offer.")

    offer.status = "ACCEPTED"
    offer.response_note = note[:1000]
    offer.responded_at = utcnow()
    for other in db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.id != offer.id,
            DispatchOffer.status == "PENDING",
        )
    ).all():
        other.status = "CANCELLED"

    booking.driver_id = driver.id
    booking.status = CONFIRMED
    booking.confirmed_at = utcnow()
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "driver_accepted",
        actor_type="driver",
        actor_id=driver.id,
        details={"driver_name": driver.name, "note": note[:500]},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    notify_customer(
        db,
        settings,
        booking,
        t(
            booking.language,
            "driver_confirmed",
            name=booking.customer_name,
            driver=driver.name,
            date=human_date(booking.event_date, booking.language),
            time=slot_label(booking.language, booking.time_slot),
            address=booking.address_text or booking.area,
        ),
        purpose="driver_confirmed",
        provider=provider,
    )
    _notify_admin(
        db,
        booking,
        purpose="driver_accepted",
        text=f"Driver {driver.name} accepted {booking.reference}.",
    )
    db.commit()
    return booking


def driver_reject(
    db: Session,
    settings: Settings,
    booking_id: str,
    driver_id: str,
    *,
    note: str = "",
    provider: MessagingProvider | None = None,
) -> DispatchOutcome:
    offer = _get_pending_offer(db, booking_id, driver_id)
    booking = db.get(Booking, booking_id)
    driver = db.get(Driver, driver_id)
    if booking is None or driver is None:
        raise NotFound("Booking or driver not found")

    if offer.expires_at is not None and as_utc(offer.expires_at) < utcnow():
        # An unanswered offer that passed its deadline is expired, not rejected.
        offer.status = "EXPIRED"
        offer.responded_at = offer.responded_at or utcnow()
        record_event(
            db,
            booking,
            "offer_expired",
            actor_type="system",
            details={"driver_id": driver.id, "driver_name": driver.name},
            commit=False,
        )
        booking.status = PENDING_DISPATCH
        db.commit()
        db.refresh(booking)
        raise InvalidInput("This offer has expired. Please ask the team to send a fresh offer.")

    offer.status = "REJECTED"
    offer.response_note = note[:1000]
    offer.responded_at = utcnow()
    booking.status = PENDING_DISPATCH
    record_event(
        db,
        booking,
        "driver_rejected",
        actor_type="driver",
        actor_id=driver.id,
        details={"driver_name": driver.name, "note": note[:500]},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    next_driver = offer_next_driver(db, settings, booking, provider=provider)
    if next_driver is None:
        notify_customer(
            db,
            settings,
            booking,
            t(
                booking.language,
                "driver_reschedule",
                name=booking.customer_name,
                date=human_date(booking.event_date, booking.language),
                time=slot_label(booking.language, booking.time_slot),
            ),
            purpose="driver_rejected",
            provider=provider,
        )
    return DispatchOutcome(
        booking=booking,
        offered_driver=next_driver,
        intervention_needed=booking.needs_intervention,
    )


def resend_booking_request(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    provider: MessagingProvider | None = None,
) -> ResendOutcome:
    """Honestly re-send a pending request, or report the real current state.

    A customer asking "send the request again" gets one of four true outcomes:
    the request is re-sent to the current/next driver, the booking is already
    confirmed, it is closed, or no driver is free. We never fabricate a send.
    """
    if booking.status in CLOSED_STATUSES:
        return ResendOutcome(booking=booking, result="closed")
    if booking.status == CONFIRMED:
        return ResendOutcome(
            booking=booking, result="confirmed", driver=booking_driver(db, booking)
        )
    if booking.status == AWAITING_CUSTOMER:
        return ResendOutcome(
            booking=booking, result="awaiting", driver=booking_driver(db, booking)
        )

    pending = db.scalar(
        select(DispatchOffer)
        .where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.status == "PENDING",
        )
        .order_by(DispatchOffer.created_at.desc())
        .limit(1)
    )
    if pending is not None:
        driver = db.get(Driver, pending.driver_id)
        if driver is not None:
            _notify_driver(db, settings, booking, driver, pending, provider=provider)
            record_event(
                db,
                booking,
                "request_resent",
                actor_type="customer",
                details={"driver_id": driver.id, "driver_name": driver.name},
                commit=False,
            )
            db.commit()
            db.refresh(booking)
            return ResendOutcome(booking=booking, result="offer_resent", driver=driver)

    driver = offer_next_driver(
        db, settings, booking, provider=provider, reoffer=False
    )
    if driver is None:
        return ResendOutcome(booking=booking, result="no_driver")
    db.refresh(booking)
    return ResendOutcome(booking=booking, result="offer_sent", driver=driver)


def admin_assign_driver(
    db: Session,
    settings: Settings,
    booking: Booking,
    driver: Driver,
    *,
    actor_id: str = "",
    provider: MessagingProvider | None = None,
) -> Booking:
    if not driver.active:
        raise InvalidInput("That driver is not active")
    if booking.status in CLOSED_STATUSES:
        raise InvalidInput("This booking is closed")

    for offer in db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
        )
    ).all():
        offer.status = "CANCELLED"

    existing_offer: DispatchOffer | None = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.driver_id == driver.id
        )
    )
    if existing_offer is None:
        existing_offer = DispatchOffer(booking_id=booking.id, driver_id=driver.id, channel="admin")
        db.add(existing_offer)
    existing_offer.status = "ACCEPTED"
    existing_offer.responded_at = utcnow()
    existing_offer.response_note = "Assigned by the Oasis team"

    booking.driver_id = driver.id
    booking.status = CONFIRMED
    booking.confirmed_at = utcnow()
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "admin_assigned_driver",
        actor_type="admin",
        actor_id=actor_id,
        details={"driver_id": driver.id, "driver_name": driver.name},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    _notify_driver(
        db,
        settings,
        booking,
        driver,
        existing_offer,
        provider=provider,
    )
    notify_customer(
        db,
        settings,
        booking,
        t(
            booking.language,
            "driver_confirmed",
            name=booking.customer_name,
            driver=driver.name,
            date=human_date(booking.event_date, booking.language),
            time=slot_label(booking.language, booking.time_slot),
            address=booking.address_text or booking.area,
        ),
        purpose="admin_assigned_driver",
        provider=provider,
    )
    return booking


def send_availability_offer(
    db: Session,
    settings: Settings,
    booking: Booking,
    driver: Driver,
    *,
    actor_id: str = "",
    custom_text: str | None = None,
    provider: MessagingProvider | None = None,
) -> Booking:
    if booking.status in CLOSED_STATUSES or booking.status == CONFIRMED:
        raise InvalidInput("This booking is already closed or confirmed")
    if not driver.active:
        raise InvalidInput("That driver is not active")

    booking.driver_id = driver.id
    booking.status = AWAITING_CUSTOMER
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "availability_offer_sent",
        actor_type="admin",
        actor_id=actor_id,
        details={"driver_id": driver.id, "driver_name": driver.name},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    text = custom_text or t(
        booking.language,
        "availability_offer",
        name=booking.customer_name,
        date=human_date(booking.event_date, booking.language),
        time=slot_label(booking.language, booking.time_slot),
    )
    notify_customer(
        db,
        settings,
        booking,
        text,
        purpose="availability_offer",
        provider=provider,
    )
    return booking


def confirm_availability(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    actor_type: str = "customer",
    actor_id: str = "",
    provider: MessagingProvider | None = None,
    notify: bool = True,
) -> Booking:
    if booking.status != AWAITING_CUSTOMER or not booking.driver_id:
        raise InvalidInput("There is no pending availability offer to confirm")
    driver = db.get(Driver, booking.driver_id)
    if driver is None or not driver.active:
        raise InvalidInput("The offered driver is no longer available")

    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id, DispatchOffer.driver_id == driver.id
        )
    )
    if offer is None:
        offer = DispatchOffer(booking_id=booking.id, driver_id=driver.id, channel="admin")
        db.add(offer)
    offer.status = "ACCEPTED"
    offer.responded_at = utcnow()

    booking.status = CONFIRMED
    booking.confirmed_at = utcnow()
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "availability_confirmed",
        actor_type=actor_type,
        actor_id=actor_id,
        details={"driver_id": driver.id, "driver_name": driver.name},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    if notify:
        notify_customer(
            db,
            settings,
            booking,
            t(
                booking.language,
                "availability_confirmed",
                name=booking.customer_name,
                driver=driver.name,
                date=human_date(booking.event_date, booking.language),
                time=slot_label(booking.language, booking.time_slot),
            ),
            purpose="availability_confirmed",
            provider=provider,
        )
    _notify_driver(db, settings, booking, driver, offer, provider=provider)
    return booking


def cancel_booking(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    actor_type: str = "customer",
    actor_id: str = "",
    reason: str = "",
    provider: MessagingProvider | None = None,
    notify: bool = True,
) -> Booking:
    if booking.status in CLOSED_STATUSES:
        return booking
    previous_driver = db.get(Driver, booking.driver_id) if booking.driver_id else None
    for offer in db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.status.in_(("PENDING", "ACCEPTED")),
        )
    ).all():
        offer.status = "CANCELLED"
        offer.responded_at = utcnow()
    booking.status = CANCELLED
    booking.cancelled_at = utcnow()
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "booking_cancelled",
        actor_type=actor_type,
        actor_id=actor_id,
        details={"reason": reason[:500]},
        commit=False,
    )
    _notify_admin(
        db,
        booking,
        purpose="booking_cancelled",
        text=f"Booking {booking.reference} was cancelled by {actor_type}.",
    )
    db.commit()
    db.refresh(booking)
    if previous_driver and previous_driver.phone:
        _send_message(
            db,
            settings,
            booking=booking,
            recipient=previous_driver.phone,
            recipient_type="driver",
            text=f"Booking {booking.reference} has been cancelled by the {actor_type}.",
            purpose="booking_cancelled",
            provider=provider,
        )
    return booking


def reschedule_booking(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    event_date: str,
    time_slot: str,
    actor_type: str = "customer",
    actor_id: str = "",
    provider: MessagingProvider | None = None,
    notify_customer_after: bool = True,
) -> DispatchOutcome:
    if booking.status in CLOSED_STATUSES:
        raise InvalidInput("This booking is closed")
    previous_driver = db.get(Driver, booking.driver_id) if booking.driver_id else None
    for offer in db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.status.in_(("PENDING", "ACCEPTED")),
        )
    ).all():
        offer.status = "CANCELLED"
        offer.responded_at = utcnow()
    booking.event_date = event_date
    booking.time_slot = time_slot
    booking.status = PENDING_DISPATCH
    booking.driver_id = None
    booking.confirmed_at = None
    booking.needs_intervention = False
    record_event(
        db,
        booking,
        "booking_rescheduled",
        actor_type=actor_type,
        actor_id=actor_id,
        details={"event_date": event_date, "time_slot": time_slot},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    if previous_driver and previous_driver.phone:
        _send_message(
            db,
            settings,
            booking=booking,
            recipient=previous_driver.phone,
            recipient_type="driver",
            text=(
                f"Booking {booking.reference} was moved to {event_date} {time_slot}. "
                "It has been removed from your accepted jobs."
            ),
            purpose="booking_rescheduled",
            provider=provider,
        )

    offered = offer_next_driver(db, settings, booking, provider=provider, reoffer=True)
    if notify_customer_after:
        notify_customer(
            db,
            settings,
            booking,
            t(
                booking.language,
                "reschedule_done",
                name=booking.customer_name,
                ref=booking.reference,
                date=human_date(event_date, booking.language),
                time=slot_label(booking.language, time_slot),
            ),
            purpose="booking_rescheduled",
            provider=provider,
        )
    return DispatchOutcome(
        booking=booking,
        offered_driver=offered,
        intervention_needed=booking.needs_intervention,
    )


def update_booking_details(
    db: Session,
    settings: Settings,
    booking: Booking,
    *,
    customer_name: str | None = None,
    headcount: int | None = None,
    location: dict[str, Any] | None = None,
    event_date: str | None = None,
    time_slot: str | None = None,
    actor_type: str = "customer",
    actor_id: str = "",
    provider: MessagingProvider | None = None,
) -> DispatchOutcome:
    """Change a submitted booking in place, honestly re-checking if needed.

    Name and guest-count edits keep an existing driver promise. Date, time or a
    materially different address invalidate the old acceptance, so the booking
    is reopened and offered again (without pretending a driver is still coming).
    """
    if booking.status in CLOSED_STATUSES:
        raise InvalidInput("This booking is closed")

    changed: list[str] = []
    summary: list[str] = []

    if customer_name and customer_name != booking.customer_name:
        booking.customer_name = customer_name[:150]
        changed.append("name")
        summary.append(f"name {booking.customer_name}")

    if headcount is not None and headcount != booking.headcount:
        booking.headcount = headcount
        changed.append("headcount")
        summary.append(f"{headcount} guests")

    date_changed = bool(event_date and event_date != booking.event_date)
    time_changed = bool(time_slot and time_slot != booking.time_slot)
    if date_changed:
        booking.event_date = str(event_date)
        changed.append("date")
    if time_changed:
        booking.time_slot = str(time_slot)
        changed.append("time")
    if date_changed or time_changed:
        summary.append(f"{booking.event_date} {booking.time_slot}")

    location_changed = False
    if location:
        new_address = str(location.get("address_text") or "")
        new_area = str(location.get("area") or "")
        if new_address and (
            new_address != booking.address_text or new_area != booking.area
        ):
            location_changed = True
            booking.address_text = new_address[:2000]
            booking.location_lat = location.get("lat")
            booking.location_lng = location.get("lng")
            booking.maps_url = location.get("maps_url")
            booking.location_source = str(location.get("source") or "manual")
            booking.area = new_area[:120]
            booking.serviceability = str(location.get("serviceability") or "UNKNOWN")
            changed.append("location")
            summary.append(f"address {booking.address_text}")

    if not changed:
        return DispatchOutcome(
            booking=booking,
            offered_driver=booking_driver(db, booking),
            intervention_needed=booking.needs_intervention,
        )

    record_event(
        db,
        booking,
        "booking_updated",
        actor_type=actor_type,
        actor_id=actor_id,
        details={"fields": changed},
        commit=False,
    )
    db.commit()
    db.refresh(booking)

    needs_redispatch = date_changed or time_changed
    if location_changed and booking.driver_id:
        current = db.get(Driver, booking.driver_id)
        if current is None or not driver_covers(current, booking.area):
            needs_redispatch = True
        elif current.phone:
            _send_message(
                db,
                settings,
                booking=booking,
                recipient=current.phone,
                recipient_type="driver",
                text=(
                    f"Booking {booking.reference} was updated: {', '.join(summary)}. "
                    "The date and time are unchanged."
                ),
                purpose="booking_updated",
                provider=provider,
            )

    if not needs_redispatch:
        current = db.get(Driver, booking.driver_id) if booking.driver_id else None
        if current and current.phone and not location_changed:
            _send_message(
                db,
                settings,
                booking=booking,
                recipient=current.phone,
                recipient_type="driver",
                text=f"Booking {booking.reference} was updated: {', '.join(summary)}.",
                purpose="booking_updated",
                provider=provider,
            )
        return DispatchOutcome(
            booking=booking,
            offered_driver=current,
            intervention_needed=booking.needs_intervention,
        )

    previous_driver = db.get(Driver, booking.driver_id) if booking.driver_id else None
    for offer in db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.booking_id == booking.id,
            DispatchOffer.status.in_(("PENDING", "ACCEPTED")),
        )
    ).all():
        offer.status = "CANCELLED"
        offer.responded_at = utcnow()

    booking.status = PENDING_DISPATCH
    booking.driver_id = None
    booking.confirmed_at = None
    booking.needs_intervention = False
    db.commit()
    db.refresh(booking)

    if previous_driver and previous_driver.phone:
        _send_message(
            db,
            settings,
            booking=booking,
            recipient=previous_driver.phone,
            recipient_type="driver",
            text=(
                f"Booking {booking.reference} was changed to {booking.event_date} "
                f"{slot_label(booking.language, booking.time_slot)}. "
                "Please wait for the re-check before travelling."
            ),
            purpose="booking_updated",
            provider=provider,
        )

    offered = offer_next_driver(db, settings, booking, provider=provider, reoffer=True)
    return DispatchOutcome(
        booking=booking,
        offered_driver=offered,
        intervention_needed=booking.needs_intervention,
    )


def complete_booking(db: Session, booking: Booking, *, actor_id: str = "") -> Booking:
    if booking.status != CONFIRMED:
        raise InvalidInput("Only a confirmed booking can be completed")
    booking.status = COMPLETED
    booking.completed_at = utcnow()
    record_event(
        db,
        booking,
        "booking_completed",
        actor_type="admin",
        actor_id=actor_id,
        commit=False,
    )
    db.commit()
    db.refresh(booking)
    return booking


def latest_booking_for_conversation(db: Session, conversation_id: str) -> Booking | None:
    return db.scalar(
        select(Booking)
        .where(Booking.conversation_id == conversation_id)
        .order_by(Booking.created_at.desc())
        .limit(1)
    )


def latest_active_booking(db: Session, conversation_id: str) -> Booking | None:
    return db.scalar(
        select(Booking)
        .where(
            Booking.conversation_id == conversation_id,
            Booking.status.in_(ACTIVE_STATUSES),
        )
        .order_by(Booking.created_at.desc())
        .limit(1)
    )


def get_booking(db: Session, booking_id: str) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise NotFound("Booking not found")
    return booking


def get_offer(db: Session, offer_id: str) -> DispatchOffer | None:
    return db.get(DispatchOffer, offer_id)


def booking_driver(db: Session, booking: Booking) -> Driver | None:
    return db.get(Driver, booking.driver_id) if booking.driver_id else None


def offers_for(db: Session, booking: Booking) -> list[DispatchOffer]:
    return list(
        db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.booking_id == booking.id)
            .order_by(DispatchOffer.created_at.asc())
        ).all()
    )


def events_for(db: Session, booking: Booking) -> list[BookingEvent]:
    return list(
        db.scalars(
            select(BookingEvent)
            .where(BookingEvent.booking_id == booking.id)
            .order_by(BookingEvent.created_at.asc())
        ).all()
    )


def notifications_for(db: Session, booking: Booking) -> list[BookingNotification]:
    return list(
        db.scalars(
            select(BookingNotification)
            .where(BookingNotification.booking_id == booking.id)
            .order_by(BookingNotification.created_at.asc())
        ).all()
    )


def booking_out(db: Session, booking: Booking) -> dict[str, Any]:
    driver = booking_driver(db, booking)
    pending_offer = db.scalar(
        select(DispatchOffer)
        .where(DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING")
        .order_by(DispatchOffer.created_at.desc())
        .limit(1)
    )
    offered_driver = db.get(Driver, pending_offer.driver_id) if pending_offer else None
    return {
        "id": booking.id,
        "reference": booking.reference,
        "customer_name": booking.customer_name,
        "language": booking.language,
        "phone_number": booking.phone_number,
        "address_text": booking.address_text,
        "area": booking.area,
        "serviceability": booking.serviceability,
        "location_lat": booking.location_lat,
        "location_lng": booking.location_lng,
        "maps_url": booking.maps_url or maps_link(booking.location_lat, booking.location_lng),
        "location_source": booking.location_source,
        "headcount": booking.headcount,
        "event_date": booking.event_date,
        "time_slot": booking.time_slot,
        "date_label": human_date(booking.event_date, "en"),
        "slot_label": slot_label("en", booking.time_slot),
        "status": booking.status,
        "driver_id": booking.driver_id,
        "driver_name": driver.name if driver else None,
        "offered_driver_id": offered_driver.id if offered_driver else None,
        "offered_driver_name": offered_driver.name if offered_driver else None,
        "needs_intervention": booking.needs_intervention,
        "admin_note": booking.admin_note,
        "customer_note": booking.customer_note,
        "created_at": booking.created_at.isoformat(),
        "confirmed_at": booking.confirmed_at.isoformat() if booking.confirmed_at else None,
        "cancelled_at": booking.cancelled_at.isoformat() if booking.cancelled_at else None,
        "completed_at": booking.completed_at.isoformat() if booking.completed_at else None,
    }


def driver_out(driver: Driver) -> dict[str, Any]:
    return {
        "id": driver.id,
        "name": driver.name,
        "phone": driver.phone,
        "email": driver.email,
        "vehicle_label": driver.vehicle_label,
        "service_areas": list(driver.service_areas or []),
        "active": driver.active,
        "notes": driver.notes,
        "availability_status": driver.availability_status,
        "availability_updated_at": (
            driver.availability_updated_at.isoformat()
            if driver.availability_updated_at
            else None
        ),
        "last_login_at": driver.last_login_at.isoformat() if driver.last_login_at else None,
    }


def driver_detail(db: Session, driver_id: str) -> dict[str, Any]:
    """Driver 360 snapshot: profile, offer history and honest performance stats."""

    driver = db.get(Driver, driver_id)
    if driver is None:
        raise NotFound("Driver not found")

    offers = list(
        db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.driver_id == driver_id)
            .order_by(DispatchOffer.created_at.asc())
        ).all()
    )

    history: list[dict[str, Any]] = []
    for offer in offers:
        booking = db.get(Booking, offer.booking_id)
        history.append(
            {
                "offer": offer_out(offer),
                "booking_reference": booking.reference if booking else None,
                "booking_status": booking.status if booking else None,
                "event_date": booking.event_date if booking else None,
                "time_slot": booking.time_slot if booking else None,
                "area": booking.area if booking else None,
                "headcount": booking.headcount if booking else None,
                "address_text": booking.address_text if booking else None,
                "rejection_reason": (
                    offer.response_note if offer.status == "REJECTED" else ""
                ),
            }
        )

    from backend.app.bookings import ops as ops_service

    upcoming = db.scalar(
        select(Booking)
        .where(Booking.driver_id == driver_id, Booking.status == CONFIRMED)
        .order_by(Booking.event_date.asc())
        .limit(1)
    )
    reports = list(
        db.scalars(
            select(ops_service.ServiceReport)
            .where(ops_service.ServiceReport.driver_id == driver_id)
            .order_by(ops_service.ServiceReport.created_at.desc())
        ).all()
    )
    timeline: list[dict[str, Any]] = []
    for offer in offers:
        booking = db.get(Booking, offer.booking_id)
        timeline.append(
            {
                "at": offer.created_at.isoformat(),
                "type": "offer_sent",
                "actor": "system",
                "detail": booking.reference if booking else offer.booking_id,
            }
        )
        if offer.responded_at is not None:
            timeline.append(
                {
                    "at": offer.responded_at.isoformat(),
                    "type": "offer_" + offer.status.lower(),
                    "actor": "driver",
                    "detail": offer.response_note or offer.status,
                }
            )
    for event in ops_service.availability_history(db, driver_id):
        timeline.append(
            {
                "at": event["created_at"],
                "type": "availability_" + event["status"].lower(),
                "actor": event["actor_type"],
                "detail": event["note"],
            }
        )
    timeline.sort(key=lambda row: row["at"])

    return {
        "driver": driver_out(driver),
        "availability": ops_service.availability_out(driver),
        "availability_history": ops_service.availability_history(db, driver_id),
        "upcoming": booking_out(db, upcoming) if upcoming else None,
        "performance": ops_service.driver_stats(db, driver_id),
        "reports": [ops_service.report_out(db, report) for report in reports],
        "history": history,
        "timeline": timeline,
    }


def offer_out(offer: DispatchOffer) -> dict[str, Any]:
    return {
        "id": offer.id,
        "booking_id": offer.booking_id,
        "driver_id": offer.driver_id,
        "channel": offer.channel,
        "status": offer.status,
        "message": offer.message,
        "response_note": offer.response_note,
        "created_at": offer.created_at.isoformat(),
        "responded_at": offer.responded_at.isoformat() if offer.responded_at else None,
    }


def assignable_drivers(db: Session, business_id: str, area: str = "") -> list[Driver]:
    return eligible_drivers(db, business_id, area)


def driver_jobs(db: Session, driver_id: str) -> list[dict[str, Any]]:
    offers = list(
        db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.driver_id == driver_id)
            .order_by(DispatchOffer.created_at.desc())
        ).all()
    )
    jobs: list[dict[str, Any]] = []
    for offer in offers:
        booking = db.get(Booking, offer.booking_id)
        if booking is None:
            continue
        jobs.append(
            {
                **booking_out(db, booking),
                "offer_id": offer.id,
                "offer_status": offer.status,
                "offer_message": offer.message,
                "response_note": offer.response_note,
                "offered_at": offer.created_at.isoformat(),
                "responded_at": offer.responded_at.isoformat() if offer.responded_at else None,
            }
        )
    return jobs


def dashboard_counts(db: Session) -> dict[str, int]:
    rows = db.execute(select(Booking.status, func.count()).group_by(Booking.status)).all()
    counts = {str(status): int(count) for status, count in rows}
    counts["needs_intervention"] = int(
        db.scalar(
            select(func.count())
            .select_from(Booking)
            .where(Booking.needs_intervention.is_(True))
        )
        or 0
    )
    counts["drivers_active"] = int(
        db.scalar(select(func.count()).select_from(Driver).where(Driver.active.is_(True))) or 0
    )
    return counts


def as_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
