"""The Connect buttons page (GET /v1/connections)."""

import re

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth.slack import SESSION_COOKIE
from app.core.config import settings
from app.main import create_app


def make_client(monkeypatch, **flags):
    for key, value in {
        "env": "development", "local_slack_sign_in": True, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": False, "local_user_calendar_oauth": False,
        "local_user_trello_oauth": False,
        "slack_client_id": "slack-client", "slack_client_secret": "slack-secret",
        "slack_session_secret": "s" * 40,
        "slack_redirect_uri": "https://localhost:8000/v1/auth/slack/callback",
        "dropbox_user_redirect_uri": "https://localhost:8000/v1/auth/dropbox/callback",
        "dropbox_app_key": "dropbox-key",
        "token_encryption_key": Fernet.generate_key().decode(),
        **flags,
    }.items():
        monkeypatch.setattr(settings, key, value)
    return TestClient(create_app(), base_url="https://localhost:8000", client=("127.0.0.1", 1))


def sign_in(client, name="alice"):
    token, session = client.app.state.local_slack_store.create_session("team", name)
    client.cookies.set(SESSION_COOKIE, token)
    return session


@pytest.fixture
def client(monkeypatch):
    with make_client(monkeypatch, local_user_dropbox_oauth=True) as c:
        yield c


def test_the_page_needs_a_signed_in_browser(client):
    assert client.get("/v1/connections").status_code == 401


def test_the_page_offers_a_button_for_each_provider(client):
    sign_in(client)
    page = client.get("/v1/connections")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    for name in ("Dropbox", "Google Calendar", "Trello"):
        assert name in page.text
    # It drives the existing endpoints only, with the session's CSRF token.
    assert 'fetch("/v1/me"' in page.text
    assert '"/v1/connections/" + provider + "/start"' in page.text
    assert '"X-CSRF-Token"' in page.text


def test_the_page_is_locked_down_like_the_other_browser_pages(client):
    sign_in(client)
    page = client.get("/v1/connections")
    policy = page.headers["content-security-policy"]
    nonce = re.search(r"script-src 'nonce-([^']+)'", policy).group(1)
    assert f'<script nonce="{nonce}">' in page.text
    assert f'<style nonce="{nonce}">' in page.text
    assert "default-src 'none'" in policy
    assert "connect-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"
    # A fresh nonce on every load.
    assert client.get("/v1/connections").headers["content-security-policy"] != policy


def test_the_buttons_use_the_endpoints_the_page_calls(client):
    session = sign_in(client)
    assert client.get("/v1/connections/dropbox").json() == {"status": "not_connected"}
    started = client.post("/v1/connections/dropbox/start", headers={"X-CSRF-Token": session.csrf_token})
    assert started.status_code == 200
    assert started.json()["authorization_url"].startswith("https://")


def test_no_page_when_no_provider_can_be_connected(monkeypatch):
    with make_client(monkeypatch) as c:
        sign_in(c)
        assert c.get("/v1/connections").status_code == 404
