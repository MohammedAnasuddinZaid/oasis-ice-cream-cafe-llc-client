"""Parse official Meta Cloud API webhook payloads into provider-neutral events."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.app.errors import InvalidWebhookPayload
from backend.app.whatsapp.schemas import InboundMessage, MessageStatus, ParsedWebhook


class _Value(BaseModel):
    model_config = ConfigDict(extra="allow")

    messaging_product: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    contacts: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    statuses: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)


class _Change(BaseModel):
    value: _Value
    field: str = "messages"


class _Entry(BaseModel):
    id: str | None = None
    changes: list[_Change] = Field(default_factory=list)


class WebhookEnvelope(BaseModel):
    object: str
    entry: list[_Entry] = Field(default_factory=list)


def _first_contact_text(value: _Value, message: dict[str, Any]) -> str:
    """Extract text from text or interactive replies only; never infer from arbitrary fields."""
    msg_type = str(message.get("type", ""))
    if msg_type == "text":
        return str(message.get("text", {}).get("body", ""))
    if msg_type == "interactive":
        interactive = message.get("interactive", {}) or {}
        if interactive.get("type") == "button_reply":
            return str((interactive.get("button_reply") or {}).get("title", ""))
        if interactive.get("type") == "list_reply":
            return str((interactive.get("list_reply") or {}).get("title", ""))
    return ""


def _location_payload(message: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Read a native WhatsApp live-location or pin payload (latitude/longitude)."""
    location = message.get("location")
    if not isinstance(location, dict):
        return None, None
    lat = location.get("latitude")
    lng = location.get("longitude")
    if lat is None or lng is None:
        return None, None
    return {"latitude": lat, "longitude": lng}, str(location.get("name") or "") or None


def _interactive_id(message: dict[str, Any]) -> str | None:
    interactive = message.get("interactive", {}) or {}
    if interactive.get("type") == "button_reply":
        return str((interactive.get("button_reply") or {}).get("id", "")) or None
    if interactive.get("type") == "list_reply":
        return str((interactive.get("list_reply") or {}).get("id", "")) or None
    return None


def parse_webhook(payload: Any) -> ParsedWebhook:
    """Validate and flatten a Meta webhook. Raises InvalidWebhookPayload on malformed input."""
    if not isinstance(payload, dict):
        raise InvalidWebhookPayload("Webhook body must be a JSON object")
    try:
        envelope = WebhookEnvelope.model_validate(payload)
    except Exception as exc:  # pydantic validation errors must not leak internals
        raise InvalidWebhookPayload("Webhook body does not match the expected structure") from exc
    if envelope.object != "whatsapp_business_account":
        raise InvalidWebhookPayload("Unsupported webhook object type")

    messages: list[InboundMessage] = []
    statuses: list[MessageStatus] = []
    errors: list[dict[str, Any]] = []
    unknown: list[str] = []

    for entry in envelope.entry:
        for change in entry.changes:
            value = change.value
            if change.field not in {"messages", "security", "account_alerts"}:
                unknown.append(change.field)
                continue
            if change.field != "messages":
                unknown.append(change.field)
                continue
            phone_number_id = value.metadata.get("phone_number_id")
            contacts_by_id = {str(c.get("wa_id") or c.get("user_id")): c for c in value.contacts}
            errors.extend(value.errors)
            for raw in value.messages:
                message_id = str(raw.get("id", ""))
                if not message_id:
                    raise InvalidWebhookPayload("Inbound message is missing its provider ID")
                wa_id = str(raw.get("from") or "")
                bsuid = raw.get("from_user_id")
                contact = contacts_by_id.get(wa_id) or contacts_by_id.get(str(bsuid or ""))
                profile = (contact or {}).get("profile", {}) or {}
                msg_type = str(raw.get("type", "unknown"))
                if msg_type not in {"text", "interactive", "button"} and msg_type not in unknown:
                    unknown.append(msg_type)
                location, location_name = _location_payload(raw)
                messages.append(
                    InboundMessage(
                        provider_message_id=message_id,
                        wa_id=wa_id or None,
                        bsuid=str(bsuid) if bsuid else None,
                        display_name=profile.get("name"),
                        phone_number=wa_id or None,
                        text=_first_contact_text(value, raw),
                        message_type=msg_type,
                        timestamp=str(raw.get("timestamp", "")),
                        phone_number_id=str(phone_number_id) if phone_number_id else None,
                        interactive_id=_interactive_id(raw),
                        interactive_title=(raw.get("interactive", {}) or {})
                        .get("button_reply", {})
                        .get("title")
                        if msg_type == "interactive"
                        else None,
                        location=location,
                        location_name=location_name,
                    )
                )
            for raw in value.statuses:
                statuses.append(
                    MessageStatus(
                        provider_message_id=str(raw.get("id", "")),
                        status=str(raw.get("status", "")),
                        recipient_id=str(raw.get("recipient_id") or "") or None,
                        timestamp=str(raw.get("timestamp", "")),
                        errors=tuple(e for e in raw.get("errors", []) if isinstance(e, dict)),
                    )
                )
    return ParsedWebhook(
        messages=tuple(messages),
        statuses=tuple(statuses),
        errors=tuple(errors),
        unknown_event_types=tuple(unknown),
    )
