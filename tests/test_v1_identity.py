"""GET /v1/whoami: the agent service learns who the caller is from the API, never from a body."""

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


def test_whoami_returns_the_signed_in_user(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")

    response = client.get("/v1/whoami", headers={"Authorization": "Bearer dev:alice"})

    assert response.status_code == 200
    assert response.json() == {"id": "alice"}


def test_whoami_without_sign_in_is_401(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")

    assert client.get("/v1/whoami").status_code == 401
    assert client.get("/v1/whoami", headers={"Authorization": "Bearer someone-else"}).status_code == 401
