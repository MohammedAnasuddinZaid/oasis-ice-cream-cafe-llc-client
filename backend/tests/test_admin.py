from __future__ import annotations

from fastapi.testclient import TestClient


def test_admin_bootstrap_login_and_dispatch_overview(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "owner@example.com")
    monkeypatch.setenv("ADMIN_BOOTSTRAP_PASSWORD", "very-secure-password")
    from backend.app.config import get_settings

    get_settings.cache_clear()

    bootstrap = client.post("/api/admin/bootstrap")
    assert bootstrap.status_code == 201

    login = client.post(
        "/api/admin/login",
        json={"email": "owner@example.com", "password": "very-secure-password"},
    )
    assert login.status_code == 200
    csrf = login.cookies.get("frosty_csrf")
    assert csrf

    overview = client.get("/api/admin/dispatch")
    assert overview.status_code == 200
    body = overview.json()
    assert "counts" in body
    assert isinstance(body["drivers"], list)

    bookings = client.get("/api/admin/bookings")
    assert bookings.status_code == 200
    assert "items" in bookings.json()
