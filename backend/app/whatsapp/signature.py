"""Meta webhook signature verification (X-Hub-Signature-256)."""

from __future__ import annotations

import hashlib
import hmac

from backend.app.config import Settings
from backend.app.errors import WebhookSignatureError


def compute_signature(raw_body: bytes, app_secret: str) -> str:
    digest = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    if not signature_header or not app_secret:
        return False
    expected = compute_signature(raw_body, app_secret)
    return hmac.compare_digest(expected, signature_header.strip())


def enforce_signature(raw_body: bytes, signature_header: str | None, settings: Settings) -> None:
    """Reject unsigned/invalid events in live mode; allow explicit test exceptions in dev."""
    if settings.is_live_whatsapp or settings.whatsapp_require_signature:
        secret = (
            settings.whatsapp_app_secret.get_secret_value() if settings.whatsapp_app_secret else ""
        )
        if not verify_signature(raw_body, signature_header, secret):
            raise WebhookSignatureError("Webhook signature is missing or invalid")
        return
    if not settings.whatsapp_allow_unsigned_test_events:
        raise WebhookSignatureError("Webhook signature verification is enabled")
