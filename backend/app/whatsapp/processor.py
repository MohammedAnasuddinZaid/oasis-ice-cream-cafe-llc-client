"""Webhook processing boundary: durable acceptance, dedupe, agent dispatch.

MVP limitation: processing is in-process and synchronous. Meta receives a 200 only
after the event has been durably accepted and handled. A durable queue is the
documented upgrade path for higher volume.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.ai.factory import build_ai_provider
from backend.app.bookings.agent import BookingAgent
from backend.app.config import Settings
from backend.app.conversations.service import get_or_create_conversation
from backend.app.customers.service import get_or_create_customer
from backend.app.db.base import utcnow
from backend.app.db.models.conversation import Message
from backend.app.db.models.platform import OutboundMessage, WebhookEvent
from backend.app.errors import AppError
from backend.app.whatsapp.client import MessagingProvider
from backend.app.whatsapp.schemas import ParsedWebhook
from backend.app.whatsapp.service import dispatch

logger = logging.getLogger(__name__)

_STATUS_MAP = {"sent": "SUBMITTED", "delivered": "DELIVERED", "read": "READ", "failed": "FAILED"}


@dataclass
class ProcessingResult:
    accepted: int = 0
    duplicates: int = 0
    failed: int = 0
    statuses: int = 0


def _record_status(db: Session, status) -> None:
    record = db.scalar(
        select(OutboundMessage).where(
            OutboundMessage.provider_message_id == status.provider_message_id
        )
    )
    if record:
        record.status = _STATUS_MAP.get(status.status, status.status.upper())
        if status.errors:
            record.error = str(status.errors)[:500]
        db.commit()


def process_webhook(
    db: Session,
    parsed: ParsedWebhook,
    *,
    settings: Settings,
    messaging_provider: MessagingProvider | None = None,
) -> ProcessingResult:
    from backend.app.whatsapp.client import build_messaging_provider

    result = ProcessingResult()
    provider = messaging_provider or build_messaging_provider(settings)
    ai_provider = build_ai_provider(settings)
    try:
        for status in parsed.statuses:
            _record_status(db, status)
            result.statuses += 1

        for inbound in parsed.messages:
            event_id = inbound.provider_message_id
            event = WebhookEvent(
                provider_message_id=event_id,
                provider="meta" if settings.is_live_whatsapp else "mock",
                payload_hash=event_id,
                event_type=inbound.message_type,
                status="PROCESSING",
                received_at=utcnow(),
            )
            db.add(event)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                result.duplicates += 1
                logger.info(
                    "duplicate_webhook",
                    extra={"extra_fields": {"event_type": inbound.message_type}},
                )
                continue

            try:
                from backend.app.catalog.service import get_business

                business = get_business(db)
                assert business is not None
                if (
                    settings.is_live_whatsapp
                    and inbound.phone_number_id != settings.whatsapp_phone_number_id
                ):
                    raise AppError("Message was addressed to a different phone number")
                customer, _ = get_or_create_customer(
                    db,
                    business.id,
                    wa_id=inbound.wa_id,
                    bsuid=inbound.bsuid,
                    display_name=inbound.display_name,
                )
                conversation = get_or_create_conversation(db, customer.id, business.id)
                db.add(
                    Message(
                        conversation_id=conversation.id,
                        provider_message_id=event_id,
                        direction="INBOUND",
                        message_type=inbound.message_type,
                        text_preview=(inbound.text or inbound.message_type)[:500],
                        processing_status="RECEIVED",
                        safe_metadata={
                            "interactive_id": inbound.interactive_id or "",
                            "location": (
                                f"{inbound.location.get('latitude')},{inbound.location.get('longitude')}"
                                if inbound.location
                                else ""
                            ),
                            "location_name": inbound.location_name or "",
                        },
                    )
                )
                db.commit()
                agent = BookingAgent(db, ai_provider, settings)
                reply = agent.handle(
                    conversation,
                    inbound.text,
                    interactive_id=inbound.interactive_id,
                    location=inbound.location,
                )
                recipient = inbound.wa_id or inbound.bsuid or ""
                outbound = dispatch(
                    db,
                    provider,
                    recipient,
                    reply.text,
                    conversation_id=conversation.id,
                    buttons=reply.buttons,
                )
                event.status = "PROCESSED" if outbound.accepted else "FAILED"
                event.error = outbound.error
                event.processed_at = utcnow()
                result.accepted += 1
            except AppError as exc:
                db.rollback()
                event.status = "FAILED"
                event.error = exc.message[:500]
                result.failed += 1
                logger.warning(
                    "webhook_processing_failed", extra={"extra_fields": {"reason": exc.message}}
                )
            except Exception as exc:
                db.rollback()
                event.status = "FAILED"
                event.error = type(exc).__name__
                result.failed += 1
                logger.exception("webhook_processing_error")
            db.commit()
    finally:
        if messaging_provider is None and hasattr(provider, "close"):
            provider.close()
        if hasattr(ai_provider, "close"):
            ai_provider.close()
    return result
