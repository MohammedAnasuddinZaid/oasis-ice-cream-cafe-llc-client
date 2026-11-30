from __future__ import annotations

from fastapi.testclient import TestClient


def test_admin_bootstrap_login_and_product_update(client: TestClient, monkeypatch) -> None:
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

    products = client.get("/api/admin/products")
    assert products.status_code == 200
    product = products.json()["items"][0]
    variant = product["variants"][0]
    patch = client.patch(
        f"/api/admin/variants/{variant['id']}",
        json={"price_minor": variant["price_minor"] + 100},
        headers={"X-CSRF-Token": csrf},
    )
    assert patch.status_code == 200
