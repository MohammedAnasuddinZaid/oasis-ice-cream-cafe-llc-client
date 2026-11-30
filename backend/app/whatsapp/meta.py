"""Official Meta WhatsApp Cloud API adapter.

All requests use the Graph API version from configuration. No tokens or full
provider error bodies are logged or exposed to callers.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from backend.app.config import Settings
from backend.app.errors import ConfigurationError, ProviderError
from backend.app.whatsapp.client import MessagingProvider
from backend.app.whatsapp.schemas import OutboundMessage, OutboundResult

logger = logging.getLogger(__name__)

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class MetaCloudProvider(MessagingProvider):
    name = "meta"

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        if not settings.whatsapp_phone_number_id:
            raise ConfigurationError("WHATSAPP_PHONE_NUMBER_ID is required in live mode")
        token = (
            settings.whatsapp_access_token.get_secret_value()
            if settings.whatsapp_access_token
            else ""
        )
        if not token:
            raise ConfigurationError("WHATSAPP_ACCESS_TOKEN is required in live mode")
        self.settings = settings
        self.token = token
        self.base_url = f"https://graph.facebook.com/{settings.whatsapp_graph_api_version}/{settings.whatsapp_phone_number_id}/messages"
        self._client = client or httpx.Client(
            timeout=settings.whatsapp_http_timeout_seconds,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _payload(self, message: OutboundMessage) -> dict[str, Any]:
        base: dict[str, Any] = {"messaging_product": "whatsapp", "to": message.recipient}
        if message.message_type == "text":
            base.update(type="text", text={"body": message.text[:4096], "preview_url": False})
        elif message.message_type == "interactive" and message.buttons:
            if len(message.buttons) > 3:
                raise ProviderError("A maximum of three reply buttons is supported")
            base.update(
                type="interactive",
                interactive={
                    "type": "button",
                    "body": {"text": message.text[:1024]},
                    "action": {
                        "buttons": [
                            {"type": "reply", "reply": {"id": b.id[:256], "title": b.title[:20]}}
                            for b in message.buttons[:3]
                        ]
                    },
                },
            )
        elif message.message_type == "template":
            if not message.template_name:
                raise ProviderError("A configured template name is required")
            base.update(
                type="template",
                template={
                    "name": message.template_name,
                    "language": {
                        "code": message.template_language or self.settings.whatsapp_default_locale
                    },
                    "components": (
                        [
                            {
                                "type": "body",
                                "parameters": [
                                    {"type": "text", "text": str(v)[:1024]}
                                    for v in message.template_variables
                                ],
                            }
                        ]
                        if message.template_variables
                        else []
                    ),
                },
            )
        else:
            raise ProviderError("Unsupported outbound message type")
        return base

    def _send(self, message: OutboundMessage) -> OutboundResult:
        payload = self._payload(message)
        attempts = max(1, self.settings.whatsapp_max_retries + 1)
        for attempt in range(attempts):
            try:
                response = self._client.post(self.base_url, json=payload)
            except httpx.TimeoutException as exc:
                if attempt + 1 >= attempts:
                    raise ProviderError("WhatsApp API request timed out", retryable=True) from exc
            except httpx.RequestError as exc:
                raise ProviderError("WhatsApp API is unreachable", retryable=True) from exc
            else:
                if response.status_code < 400:
                    try:
                        data = response.json()
                        provider_id = (data.get("messages") or [{}])[0].get("id")
                    except (ValueError, IndexError, AttributeError) as exc:
                        raise ProviderError("WhatsApp API returned an unexpected response") from exc
                    return OutboundResult(
                        accepted=True,
                        provider_message_id=str(provider_id) if provider_id else None,
                        simulated=False,
                        status="SUBMITTED",
                    )
                if response.status_code in _RETRYABLE_STATUSES and attempt + 1 < attempts:
                    retry_after = response.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.isdigit()
                        else (self.settings.whatsapp_retry_backoff_seconds * (2**attempt))
                    )
                    time.sleep(min(delay, 30.0))
                    continue
                code = response.status_code
                # Do not include response body: it may echo tokens or customer details.
                logger.warning(
                    "whatsapp_send_failed", extra={"extra_fields": {"status_code": code}}
                )
                if code in {400, 401, 403, 404, 422}:
                    raise ProviderError(
                        f"WhatsApp API rejected the message (HTTP {code})", status_code=code
                    )
                raise ProviderError(
                    f"WhatsApp API failed (HTTP {code})", retryable=True, status_code=code
                )
        raise ProviderError("WhatsApp API request failed after bounded retries", retryable=True)

    def send_text_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)

    def send_interactive_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)

    def send_template_message(self, message: OutboundMessage) -> OutboundResult:
        return self._send(message)
