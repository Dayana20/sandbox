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


def test_a_signed_out_browser_is_sent_to_sign_in(client):
    response = client.get("/v1/connections", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/v1/auth/slack/start"
    assert response.headers["cache-control"] == "no-store"
    assert "Connect your accounts" not in response.text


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


def test_the_page_is_mounted_and_flagged_with_a_provider(client):
    assert client.app.state.connections_page is True


def test_the_page_guides_a_new_user(client):
    sign_in(client)
    page = client.get("/v1/connections").text
    # Back from a provider: a confirmation, built from a fixed list (never the raw query text).
    assert 'get("connected")' in page and 'id="notice"' in page
    assert "PROVIDERS.find(" in page and "notice.textContent" in page
    # A lapsed sign-in shows a link to sign in again.
    assert 'link.href = "/v1/auth/slack/start"' in page
    # Once all three are connected: how to install and open the terminal client.
    assert 'id="done" hidden' in page
    assert "uv tool install" in page and "documentagent" in page
    assert "releases/download/" in page and "git+" not in page
    assert "uv tool update-shell" in page and "seven days" in page


def test_a_provider_returns_to_the_page_with_its_name(client):
    sign_in(client)
    back = client.get("/v1/connections", params={"connected": "dropbox"})
    assert back.status_code == 200
    # An unknown value is served the same page; the script ignores it.
    assert client.get("/v1/connections", params={"connected": "<script>"}).status_code == 200
