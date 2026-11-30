"""Typed messaging-provider interface and factory."""

from __future__ import annotations

from abc import ABC, abstractmethod

from backend.app.config import Settings
from backend.app.whatsapp.schemas import OutboundMessage, OutboundResult


class MessagingProvider(ABC):
    """Business logic depends on this interface, never on Meta request objects."""

    name: str = "base"

    @abstractmethod
    def send_text_message(self, message: OutboundMessage) -> OutboundResult: ...

    @abstractmethod
    def send_interactive_message(self, message: OutboundMessage) -> OutboundResult: ...

    @abstractmethod
    def send_template_message(self, message: OutboundMessage) -> OutboundResult: ...

    def close(self) -> None:
        """Optional cleanup hook for providers holding an HTTP client."""
        return None


def build_messaging_provider(settings: Settings) -> MessagingProvider:
    if settings.whatsapp_mode == "live":
        from backend.app.whatsapp.meta import MetaCloudProvider

        return MetaCloudProvider(settings)
    from backend.app.whatsapp.mock import MockMessagingProvider

    return MockMessagingProvider()
