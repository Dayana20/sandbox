import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.auth.deps import CurrentUser, get_current_user
from app.auth.errors import ProviderNotConnected, Unauthenticated
from app.core.config import settings
from app.main import create_app


def test_dev_identity(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    assert get_current_user("Bearer dev:alice_1-x") == CurrentUser("alice_1-x")


@pytest.mark.parametrize(
    "header",
    [None, "Basic dev:alice", "bearer dev:alice", "Bearer dev:", "Bearer dev:Alice",
     "Bearer dev:1alice", "Bearer dev:a.b", "Bearer dev:" + "a" * 33,
     "Bearer dev:alice ", "Bearer  dev:alice"],
)
def test_invalid_identity(monkeypatch, header):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    with pytest.raises(Unauthenticated):
        get_current_user(header)


def test_session_rejects_dev_identity(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")
    with pytest.raises(Unauthenticated):
        get_current_user("Bearer dev:alice")


def test_dependency_reads_authorization_header(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    app = create_app()

    @app.get("/test-current-user")
    def current_user(user: CurrentUser = Depends(get_current_user)):
        return {"id": user.id}

    client = TestClient(app)
    assert client.get(
        "/test-current-user", headers={"Authorization": "Bearer dev:alice"}
    ).json() == {"id": "alice"}
    response = client.get("/test-current-user")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_production_rejects_dev_mode(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError, match="production"):
        create_app()


def test_auth_error_handler():
    app = create_app()

    @app.get("/test-auth-error")
    def fail():
        raise ProviderNotConnected()

    response = TestClient(app).get("/test-auth-error")
    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "provider_not_connected", "message": "Connect this provider first."}
    }
    assert response.headers["X-Request-ID"]
