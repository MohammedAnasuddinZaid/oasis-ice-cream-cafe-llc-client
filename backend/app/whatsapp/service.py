"""Outbound dispatch with persistent, honest delivery-state records."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from backend.app.db.base import utcnow
from backend.app.db.models.platform import OutboundMessage as OutboundMessageRecord
from backend.app.errors import ProviderError
from backend.app.whatsapp.client import MessagingProvider
from backend.app.whatsapp.schemas import OutboundMessage, OutboundResult, ReplyButton

logger = logging.getLogger(__name__)


def dispatch(
    db: Session,
    provider: MessagingProvider,
    recipient: str,
    text: str,
    *,
    conversation_id: str | None = None,
    buttons: list[ReplyButton] | None = None,
    template_name: str | None = None,
    template_language: str | None = None,
    template_variables: tuple[str, ...] = (),
) -> OutboundResult:
    message = OutboundMessage(
        recipient=recipient,
        text=text,
        message_type="template" if template_name else ("interactive" if buttons else "text"),
        buttons=buttons or [],
        template_name=template_name,
        template_language=template_language,
        template_variables=template_variables,
        conversation_id=conversation_id,
    )
    try:
        if template_name:
            result = provider.send_template_message(message)
        elif buttons:
            result = provider.send_interactive_message(message)
        else:
            result = provider.send_text_message(message)
    except ProviderError as exc:
        record = OutboundMessageRecord(
            conversation_id=conversation_id,
            provider=provider.name,
            simulated=False,
            message_type=message.message_type,
            recipient=recipient,
            text_preview=text[:500],
            status="FAILED",
            error=exc.message,
        )
        db.add(record)
        db.commit()
        logger.warning(
            "whatsapp_outbound_failed", extra={"extra_fields": {"provider": provider.name}}
        )
        return OutboundResult(False, None, False, "FAILED", error=exc.message)

    record = OutboundMessageRecord(
        conversation_id=conversation_id,
        provider=provider.name,
        simulated=result.simulated,
        message_type=message.message_type,
        recipient=recipient,
        text_preview=text[:500],
        provider_message_id=result.provider_message_id,
        status=result.delivery_status,
        error=result.error,
        created_at=utcnow(),
    )
    db.add(record)
    db.commit()
    logger.info(
        "whatsapp_outbound",
        extra={
            "extra_fields": {
                "provider": provider.name,
                "simulated": result.simulated,
                "status": result.delivery_status,
            }
        },
    )
    return result
