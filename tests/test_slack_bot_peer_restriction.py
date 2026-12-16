"""The Slack bot's internal connection reaches only the token exchange.

compose.slack.yaml puts the bot on its own internal network to the API and sets SLACK_BOT_PEER_ADDRESSES to the bot's
exact address. Every request from that address except POST /v1/auth/slack/bot-token is refused before routing, so the
connection cannot reach a route only the gateway's login protects, such as /files.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

BOT = "10.254.254.11"
REFUSED = "This address may only exchange Slack requests for tokens."


@pytest.fixture
def restricted(monkeypatch):
    from app.core.config import settings as live

    monkeypatch.setattr(live, "slack_bot_peer_addresses", BOT)
    return create_app()


def client(app, address: str) -> TestClient:
    return TestClient(app, client=(address, 50000), raise_server_exceptions=False)


@pytest.mark.parametrize("method, path", [
    ("GET", "/health"),
    ("GET", "/files?path=/projects"),
    ("POST", "/workflows/meeting"),
    ("GET", "/health/provider"),
    ("GET", "/v1/whoami"),
    ("GET", "/v1/auth/slack/bot-token"),
    ("POST", "/v1/auth/slack/bot-token/"),
    ("POST", "/v1/auth/slack/bot-token/../../../files"),
])
def test_the_bots_address_reaches_nothing_but_the_token_exchange(restricted, method, path):
    response = client(restricted, BOT).request(method, path)
    assert response.status_code == 403 and response.json()["error"]["message"] == REFUSED


def test_the_token_exchange_itself_is_not_refused_by_the_address_rule(restricted):
    response = client(restricted, BOT).post("/v1/auth/slack/bot-token", content=b"x=1")
    # Without the bot's secrets configured the route is absent (404); either way the address rule let it through.
    assert response.status_code != 403 or response.json().get("error", {}).get("message") != REFUSED


def test_other_addresses_are_unaffected(restricted):
    assert client(restricted, "10.254.254.12").get("/health").status_code == 200
    assert client(restricted, "172.19.0.1").get("/health").status_code == 200


def test_without_the_setting_there_is_no_restriction(monkeypatch):
    from app.core.config import settings as live

    monkeypatch.setattr(live, "slack_bot_peer_addresses", "")
    assert client(create_app(), BOT).get("/health").status_code == 200


@pytest.mark.parametrize("value", ["10.254.254.0/29", "slack", "*", "10.254.254.11,"])
def test_only_exact_addresses_are_accepted(monkeypatch, value):
    from app.core.config import settings as live

    monkeypatch.setattr(live, "slack_bot_peer_addresses", value)
    if value == "10.254.254.11,":
        create_app()  # a trailing comma is only an empty entry, ignored
        return
    with pytest.raises(RuntimeError, match="exact IP addresses"):
        create_app()
