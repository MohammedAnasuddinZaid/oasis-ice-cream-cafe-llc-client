"""Meta WhatsApp Cloud API webhook endpoints."""

from __future__ import annotations

import hmac
import json
import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db.session import get_db
from backend.app.errors import InvalidWebhookPayload, WebhookSignatureError
from backend.app.whatsapp.processor import process_webhook
from backend.app.whatsapp.signature import enforce_signature
from backend.app.whatsapp.webhook_parser import parse_webhook

router = APIRouter(tags=["webhooks"])
logger = logging.getLogger(__name__)


@router.get("/webhooks/whatsapp")
def verify_webhook(request: Request, settings: Settings = Depends(get_settings)):
    params = request.query_params
    mode = params.get("hub.mode")
    challenge = params.get("hub.challenge", "")
    supplied = params.get("hub.verify_token", "")
    configured = (
        settings.whatsapp_verify_token.get_secret_value() if settings.whatsapp_verify_token else ""
    )
    if mode != "subscribe" or not configured or not hmac.compare_digest(supplied, configured):
        raise WebhookSignatureError("Webhook verification failed")
    if not challenge.isdigit():
        raise InvalidWebhookPayload("Webhook challenge must be an integer")
    logger.info("webhook_verified", extra={"extra_fields": {"mode": mode}})
    return int(challenge)


@router.post("/webhooks/whatsapp")
async def receive_webhook(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    raw = await request.body()
    if len(raw) > settings.max_request_bytes:
        raise InvalidWebhookPayload("Webhook payload is too large")
    enforce_signature(raw, request.headers.get("X-Hub-Signature-256"), settings)
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidWebhookPayload("Webhook body is not valid JSON") from exc
    parsed = parse_webhook(payload)
    logger.info(
        "webhook_received",
        extra={
            "extra_fields": {
                "messages": len(parsed.messages),
                "statuses": len(parsed.statuses),
                "unknown": len(parsed.unknown_event_types),
            }
        },
    )
    result = process_webhook(db, parsed, settings=settings)
    return {"status": "ok", **result.__dict__}
