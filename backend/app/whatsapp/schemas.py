"""Provider-neutral messaging types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class InboundMessage:
    provider_message_id: str
    wa_id: str | None
    bsuid: str | None
    display_name: str | None
    phone_number: str | None
    text: str
    message_type: str
    timestamp: str
    phone_number_id: str | None = None
    interactive_id: str | None = None
    interactive_title: str | None = None
    location: dict[str, Any] | None = None
    location_name: str | None = None


@dataclass(frozen=True)
class MessageStatus:
    provider_message_id: str
    status: str
    recipient_id: str | None
    timestamp: str
    errors: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ParsedWebhook:
    messages: tuple[InboundMessage, ...] = ()
    statuses: tuple[MessageStatus, ...] = ()
    errors: tuple[dict[str, Any], ...] = ()
    unknown_event_types: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.messages or self.statuses or self.errors)


@dataclass(frozen=True)
class OutboundResult:
    accepted: bool
    provider_message_id: str | None
    simulated: bool
    status: str
    error: str = ""

    @property
    def delivery_status(self) -> str:
        """Accepted by provider is not the same thing as delivered to the customer."""
        return "SUBMITTED" if self.accepted else "FAILED"


@dataclass(frozen=True)
class ReplyButton:
    id: str
    title: str


@dataclass
class OutboundMessage:
    recipient: str
    text: str
    message_type: str = "text"
    buttons: list[ReplyButton] = field(default_factory=list)
    template_name: str | None = None
    template_language: str | None = None
    template_variables: tuple[str, ...] = ()
    conversation_id: str | None = None
