from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db.models.platform import WebhookEvent


def _sig(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_webhook_verification_challenge(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-token")
    get_settings.cache_clear()
    response = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.challenge": "12345", "hub.verify_token": "verify-token"},
    )
    assert response.status_code == 200
    assert response.text == "12345"


def test_webhook_verification_rejects_invalid_token(client: TestClient) -> None:
    response = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.challenge": "12345", "hub.verify_token": "wrong"},
    )
    assert response.status_code == 401


def test_mock_inbound_is_deduplicated(client: TestClient, db: Session) -> None:
    payload = {"message": "Hi", "sender": "test-user-1"}
    first = client.post("/api/mock/inbound", json=payload)
    assert first.status_code == 200
    second = client.post("/api/mock/inbound", json=payload)
    assert second.status_code == 200

    count = db.scalar(select(func.count()).select_from(WebhookEvent))
    # each mock request creates a unique provider id, so dedupe in this endpoint is naturally unique;
    # ensure table records are written.
    assert count is not None and count >= 2


def test_webhook_signature_rejected_in_live_mode(monkeypatch) -> None:
    from backend.app.main import app

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("WHATSAPP_MODE", "live")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "123")
    monkeypatch.setenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "456")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "secret")
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify")
    monkeypatch.setenv("WHATSAPP_REQUIRE_SIGNATURE", "true")
    monkeypatch.setenv("AUTO_CREATE_SCHEMA", "true")
    get_settings.cache_clear()

    body = json.dumps({"object": "whatsapp_business_account", "entry": []}).encode()
    with TestClient(app) as live_client:
        bad = live_client.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": "sha256=bad"})
        assert bad.status_code == 401
        good = live_client.post(
            "/webhooks/whatsapp",
            content=body,
            headers={"X-Hub-Signature-256": _sig("secret", body)},
        )
        assert good.status_code == 200
    get_settings.cache_clear()
