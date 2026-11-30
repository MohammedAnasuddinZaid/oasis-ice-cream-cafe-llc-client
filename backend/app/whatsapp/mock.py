"""Deterministic mock provider: no network calls, always labelled SIMULATED."""

from __future__ import annotations

from uuid import uuid4

from backend.app.whatsapp.client import MessagingProvider
from backend.app.whatsapp.schemas import OutboundMessage, OutboundResult


class MockMessagingProvider(MessagingProvider):
    name = "mock"

    def __init__(self) -> None:
        self.sent: list[OutboundMessage] = []

    def _send(self, message: OutboundMessage) -> OutboundResult:
        if not message.recipient:
            return OutboundResult(False, None, True, "FAILED", error="Missing recipient")
        self.sent.append(message)
        return OutboundResult(
            accepted=True,
            provider_message_id=f"mock-{uuid4().hex}",
            simulated=True,
            status="SIMULATED_ACCEPTED",
        )

    def send_text_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)

    def send_interactive_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)

    def send_template_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)

    def reset(self) -> None:
        self.sent.clear()
