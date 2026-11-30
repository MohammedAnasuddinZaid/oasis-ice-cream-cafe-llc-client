from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_alias_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_live_returns_ok(client: TestClient) -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ready_returns_ok_when_db_available(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"] == "ok"
    assert "whatsapp" in body["mode"]
    assert "ai" in body["mode"]


def test_health_ready_returns_503_when_db_unavailable(client: TestClient) -> None:
    class BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise RuntimeError("db down")

        def close(self):
            pass

    from backend.app.db.session import get_db
    from backend.app.main import app

    def _broken_db():
        db = BrokenSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _broken_db
    try:
        response = client.get("/health/ready")
    finally:
        # conftest will clear overrides; restore normal override for safety
        from backend.tests.conftest import db as _db_fixture  # noqa: F401
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"] == "unavailable"
