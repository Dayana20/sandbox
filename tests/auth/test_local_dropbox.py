from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from dropbox.files import FileMetadata, WriteMode
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app
from app.providers.dropbox import local_oauth


@pytest.fixture
def local_app(monkeypatch):
    monkeypatch.setattr(settings, "local_dropbox_oauth", True)
    monkeypatch.setattr(settings, "env", "development")
    monkeypatch.setattr(settings, "dropbox_app_key", "test-key")
    monkeypatch.setattr(settings, "redis_url", None)
    return create_app()


@pytest.fixture
def service(local_app):
    with TestClient(local_app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        yield client


@pytest.fixture
def provider(monkeypatch):
    flow = Mock()
    flow.start.return_value = "https://dropbox.example/authorize"
    flow.finish.return_value = SimpleNamespace(
        refresh_token="secret", account_id="account-a", scope=" ".join(local_oauth.SCOPES)
    )
    make_flow = Mock(return_value=flow)
    monkeypatch.setattr(local_oauth.dropbox, "DropboxOAuth2FlowNoRedirect", make_flow)
    dbx = Mock()
    dbx.users_get_current_account.return_value = SimpleNamespace(
        account_id="account-a", name=SimpleNamespace(display_name="Alice")
    )
    dbx.files_upload.return_value = FileMetadata(
        id="id:abc123", name="test.txt", path_display="/test.txt", size=5,
        server_modified=datetime(2026, 10, 5), client_modified=datetime(2026, 10, 5),
        rev="015abcdef",
    )
    make_client = Mock(return_value=dbx)
    monkeypatch.setattr(local_oauth.dropbox, "Dropbox", make_client)
    return flow, make_flow, dbx, make_client


def test_connect_and_use_existing_write_route(service, provider):
    flow, make_flow, dbx, make_client = provider
    assert service.get("/health/provider").status_code == 503
    start = service.post("/local/dropbox/start")
    assert start.status_code == 200
    make_flow.assert_called_once_with(
        "test-key", token_access_type="offline", scope=list(local_oauth.SCOPES),
        use_pkce=True, timeout=15,
    )
    transaction = start.json()["transaction"]
    result = service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "code"})
    assert result.status_code == 200
    assert result.json() == {"status": "connected", "name": "Alice"}
    assert "secret" not in result.text
    flow.finish.assert_called_once_with("code")
    make_client.assert_called_once_with(
        oauth2_refresh_token="secret", app_key="test-key", timeout=15,
        max_retries_on_error=0, max_retries_on_rate_limit=0,
    )
    assert service.get("/health/provider").json() == {"status": "ok"}
    upload = service.post("/files", data={"path": "/test.txt"}, files={"file": ("test.txt", b"hello")})
    assert upload.status_code == 201
    dbx.files_upload.assert_called_once_with(
        b"hello", "/test.txt", mode=WriteMode.add, autorename=False,
        mute=True, strict_conflict=True,
    )
    assert service.post("/local/dropbox/start").status_code == 409
    assert service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "code"}).status_code == 400


def test_invalid_transaction_and_missing_permissions(service, provider):
    flow, _, dbx, _ = provider
    transaction = service.post("/local/dropbox/start").json()["transaction"]
    assert service.post("/local/dropbox/finish", json={"transaction": "wrong", "code": "code"}).status_code == 400
    flow.finish.return_value.scope = "account_info.read"
    assert service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "code"}).status_code == 403
    assert service.get("/health/provider").status_code == 503
    dbx.users_get_current_account.assert_not_called()
    assert service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "code"}).status_code == 400


def test_failure_does_not_disclose_code_and_allows_retry(service, provider):
    flow, _, _, _ = provider
    transaction = service.post("/local/dropbox/start").json()["transaction"]
    flow.finish.side_effect = requests.HTTPError("sensitive-code")
    response = service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "sensitive-code"})
    assert response.status_code == 400
    assert "sensitive-code" not in response.text
    assert service.post("/local/dropbox/start").status_code == 200


def test_expired_transaction(service, provider, monkeypatch):
    transaction = service.post("/local/dropbox/start").json()["transaction"]
    monkeypatch.setattr(local_oauth.time, "monotonic", lambda: float("inf"))
    assert service.post("/local/dropbox/finish", json={"transaction": transaction, "code": "code"}).status_code == 400
    provider[0].finish.assert_not_called()


@pytest.mark.parametrize("headers", [
    {"origin": "http://evil.example"}, {"host": "evil.example"},
    {"sec-fetch-site": "cross-site"},
])
def test_cross_origin_denied(service, headers):
    assert service.post("/local/dropbox/start", headers=headers).status_code == 403
    assert service.get("/health", headers=headers).status_code == 403


def test_nonlocal_client_denied(local_app):
    with TestClient(local_app, base_url="http://localhost", client=("192.0.2.1", 1234)) as client:
        assert client.get("/health").status_code == 403


def test_local_mode_rejects_production_and_redis(monkeypatch):
    monkeypatch.setattr(settings, "local_dropbox_oauth", True)
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError, match="no Redis"):
        create_app()
    monkeypatch.setattr(settings, "env", "development")
    monkeypatch.setattr(settings, "redis_url", "redis://localhost")
    with pytest.raises(RuntimeError, match="no Redis"):
        create_app()
