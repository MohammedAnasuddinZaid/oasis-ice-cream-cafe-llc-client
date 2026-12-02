"""Persistent conversation state machine."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.base import utcnow
from backend.app.db.models.conversation import Conversation
from backend.app.errors import InvalidStateTransition, NotFound

IDLE = "IDLE"
BROWSING = "BROWSING"
REGISTRATION = "REGISTRATION"
COLLECTING_ORDER_ITEMS = "COLLECTING_ORDER_ITEMS"
COLLECTING_DELIVERY_METHOD = "COLLECTING_DELIVERY_METHOD"
COLLECTING_ADDRESS = "COLLECTING_ADDRESS"
REVIEWING_CART = "REVIEWING_CART"
AWAITING_ORDER_CONFIRMATION = "AWAITING_ORDER_CONFIRMATION"
ORDER_CONFIRMED = "ORDER_CONFIRMED"
HUMAN_HANDOFF = "HUMAN_HANDOFF"
BOOKING = "BOOKING"

STATES = {
    IDLE,
    BROWSING,
    REGISTRATION,
    COLLECTING_ORDER_ITEMS,
    COLLECTING_DELIVERY_METHOD,
    COLLECTING_ADDRESS,
    REVIEWING_CART,
    AWAITING_ORDER_CONFIRMATION,
    ORDER_CONFIRMED,
    HUMAN_HANDOFF,
    BOOKING,
}

# Explicitly permitted transitions. Any state may be reset to IDLE or HUMAN_HANDOFF.
_LEGACY_TRANSITIONS: dict[str, set[str]] = {
    IDLE: {
        BROWSING,
        REGISTRATION,
        COLLECTING_ORDER_ITEMS,
        COLLECTING_DELIVERY_METHOD,
        HUMAN_HANDOFF,
    },
    BROWSING: {
        COLLECTING_ORDER_ITEMS,
        REGISTRATION,
        COLLECTING_DELIVERY_METHOD,
        REVIEWING_CART,
        HUMAN_HANDOFF,
    },
    REGISTRATION: {
        IDLE,
        BROWSING,
        COLLECTING_ORDER_ITEMS,
        COLLECTING_DELIVERY_METHOD,
        HUMAN_HANDOFF,
    },
    COLLECTING_ORDER_ITEMS: {
        COLLECTING_DELIVERY_METHOD,
        REVIEWING_CART,
        BROWSING,
        REGISTRATION,
        HUMAN_HANDOFF,
    },
    COLLECTING_DELIVERY_METHOD: {
        COLLECTING_ADDRESS,
        REVIEWING_CART,
        COLLECTING_ORDER_ITEMS,
        HUMAN_HANDOFF,
    },
    COLLECTING_ADDRESS: {REVIEWING_CART, COLLECTING_DELIVERY_METHOD, HUMAN_HANDOFF},
    REVIEWING_CART: {
        AWAITING_ORDER_CONFIRMATION,
        COLLECTING_ORDER_ITEMS,
        COLLECTING_DELIVERY_METHOD,
        HUMAN_HANDOFF,
    },
    AWAITING_ORDER_CONFIRMATION: {
        ORDER_CONFIRMED,
        REVIEWING_CART,
        COLLECTING_ORDER_ITEMS,
        HUMAN_HANDOFF,
    },
    ORDER_CONFIRMED: {IDLE, BROWSING, HUMAN_HANDOFF},
    HUMAN_HANDOFF: {IDLE, HUMAN_HANDOFF},
}

_BOOKING_TARGETS = {
    IDLE,
    BROWSING,
    REGISTRATION,
    COLLECTING_ORDER_ITEMS,
    COLLECTING_DELIVERY_METHOD,
    COLLECTING_ADDRESS,
    REVIEWING_CART,
    AWAITING_ORDER_CONFIRMATION,
    ORDER_CONFIRMED,
    HUMAN_HANDOFF,
}

_ALLOWED: dict[str, set[str]] = {
    state: set(targets) | {BOOKING}
    for state, targets in _LEGACY_TRANSITIONS.items()
}
_ALLOWED[BOOKING] = set(_BOOKING_TARGETS) | {IDLE, HUMAN_HANDOFF}


def get_or_create_conversation(db: Session, customer_id: str, business_id: str) -> Conversation:
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.customer_id == customer_id, Conversation.channel == "whatsapp"
        )
    )
    if conversation:
        return conversation
    conversation = Conversation(
        customer_id=customer_id,
        business_id=business_id,
        channel="whatsapp",
        state=IDLE,
        workflow_data={},
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


def get_conversation(db: Session, conversation_id: str) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise NotFound("Conversation not found")
    return conversation


def can_transition(current: str, new: str) -> bool:
    if current == new:
        return True
    if new in {IDLE, HUMAN_HANDOFF}:
        return True
    return new in _ALLOWED.get(current, set())


def transition(
    db: Session, conversation: Conversation, new_state: str, *, force: bool = False
) -> None:
    if new_state not in STATES:
        raise InvalidStateTransition(f"Unknown conversation state: {new_state}")
    if not force and not can_transition(conversation.state, new_state):
        raise InvalidStateTransition(
            f"Cannot move from {conversation.state} to {new_state}. Ask to cancel to restart."
        )
    conversation.state = new_state
    conversation.last_interaction_at = utcnow()
    db.commit()


def update_workflow_data(db: Session, conversation: Conversation, updates: dict) -> None:
    data = dict(conversation.workflow_data or {})
    data.update(updates)
    conversation.workflow_data = data
    conversation.last_interaction_at = utcnow()
    db.commit()


def start_handoff(db: Session, conversation: Conversation, reason: str) -> None:
    conversation.handoff_status = "PENDING"
    conversation.handoff_reason = reason[:500]
    transition(db, conversation, HUMAN_HANDOFF)
    db.commit()


def resolve_handoff(db: Session, conversation: Conversation) -> None:
    conversation.handoff_status = "RESOLVED"
    transition(db, conversation, IDLE, force=True)
    db.commit()
