"""
    Per-user Trello reads go through Team 4's implementation (team-4-issue-tracker-trello
    1.2.0) with the signed-in user's own token and list. The network is faked inside
    Team 4's package, so its real request building and error translation run, and each
    test checks what was actually sent.
"""

import io
import json
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError

import pytest
from cryptography.fernet import Fernet

from app.auth.connection_store import LocalConnectionStore, ProviderConnection
from app.auth.crypto import CryptoError, TokenCipher
from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.core.config import settings
from app.errors import InvalidRequestError, PermissionDeniedError, ProviderError
from app.integrations.user_trello import UserTrelloList
from app.workflows.review import read_issues, validate_inputs

ALICE_LIST, BOB_LIST = "a" * 24, "b" * 24
CARD = "5" * 24


class FakeTrelloApi:
    """Stands in for urlopen inside Team 4's package; records every request it receives."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        answer = self.answer(request) if callable(self.answer) else self.answer
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, int):
            raise HTTPError(request.full_url, answer, "error", {}, io.BytesIO(b"private body"))
        return io.BytesIO(json.dumps(answer).encode())

    def sent(self):
        return [(r.full_url, r.get_header("Authorization")) for r in self.requests]


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "trello_api_key", "app-key")
    monkeypatch.setattr(settings, "trello_app_secret", "app-secret")
    monkeypatch.setattr(settings, "trello_token", "shared-token")
    # The shared account's variables exist, so a fallback to them would be visible.
    monkeypatch.setenv("TRELLO_API_KEY", "shared-key")
    monkeypatch.setenv("TRELLO_TOKEN", "shared-token")
    monkeypatch.setenv("TRELLO_LIST_ID", "c" * 24)
    return LocalConnectionStore()


def fake_trello(monkeypatch, answer):
    api = FakeTrelloApi(answer)
    monkeypatch.setattr("team_4_issue_tracker_trello.provider.urlopen", api)
    return api


def save(store, user, expiry=None):
    payload = json.dumps({
        "token": f"{user}-token", "token_secret": f"{user}-secret",
        "expires_at": (expiry or datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    })
    store.save_connection(ProviderConnection(
        user_id=user, provider="issues", account_id=user, account_name=user,
        scopes=("read",), refresh_token_encrypted=TokenCipher().encrypt(payload, user),
        status="connected",
    ))


def test_two_users_use_only_their_own_tokens_and_selected_lists(store, monkeypatch):
    save(store, "alice")
    save(store, "bob")
    api = fake_trello(monkeypatch, [{"id": CARD, "name": "[ATLAS] Review"}])
    alice = UserTrelloList(store, "alice", ALICE_LIST)
    bob = UserTrelloList(store, "bob", BOB_LIST)

    assert read_issues(alice, "ATLAS")["issues"] == [{"id": CARD, "title": "[ATLAS] Review"}]
    assert bob.list_issues(limit=10)[0].title == "[ATLAS] Review"

    (alice_url, alice_auth), (bob_url, bob_auth) = api.sent()
    assert alice_url.startswith(f"https://api.trello.com/1/lists/{ALICE_LIST}/cards?")
    assert bob_url.startswith(f"https://api.trello.com/1/lists/{BOB_LIST}/cards?")
    assert alice_auth == 'OAuth oauth_consumer_key="app-key", oauth_token="alice-token"'
    assert bob_auth == 'OAuth oauth_consumer_key="app-key", oauth_token="bob-token"'
    # Never the shared account, and credentials never in the URL.
    assert all("shared" not in url + auth for url, auth in api.sent())
    assert all("token" not in url for url, _ in api.sent())


def test_missing_expired_and_wrong_user_never_call_trello(store, monkeypatch):
    api = fake_trello(monkeypatch, [])
    with pytest.raises(ProviderNotConnected):
        UserTrelloList(store, "bob", ALICE_LIST).list_issues(limit=10)
    save(store, "alice", datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(ProviderReauthRequired):
        UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=10)
    alice = store.get_connection("alice", "issues")
    store.save_connection(ProviderConnection(
        user_id="bob", provider="issues", account_id="bob", account_name="Bob",
        scopes=(), refresh_token_encrypted=alice.refresh_token_encrypted, status="connected",
    ))
    with pytest.raises(CryptoError):
        UserTrelloList(store, "bob", ALICE_LIST).list_issues(limit=10)
    assert api.requests == []


@pytest.mark.parametrize(
    "status,error",
    [(401, ProviderReauthRequired), (403, PermissionDeniedError),
     (404, InvalidRequestError), (429, ProviderError), (500, ProviderError)],
)
def test_trello_failures_are_explicit(store, monkeypatch, status, error):
    save(store, "alice")
    fake_trello(monkeypatch, status)
    with pytest.raises(error):
        UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=10)


def test_network_and_malformed_response_are_explicit(store, monkeypatch):
    save(store, "alice")
    fake_trello(monkeypatch, URLError("private detail"))
    with pytest.raises(ProviderError, match="Trello list request failed") as raised:
        UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=10)
    assert "private detail" not in str(raised.value)
    fake_trello(monkeypatch, [{"name": "missing id"}])
    with pytest.raises(ProviderError, match="Trello list request failed"):
        UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=10)


def test_trello_lists_are_sorted_and_limited(store, monkeypatch):
    save(store, "alice")
    first, middle, last = "1" * 24, "2" * 24, "3" * 24
    fake_trello(monkeypatch, [
        {"id": first, "name": "First"}, {"id": last, "name": "Last"}, {"id": middle, "name": "Middle"},
    ])
    assert [issue.id for issue in UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=2)] == [
        last, middle,
    ]


@pytest.mark.parametrize("bad", ["", "../secrets", "A" * 24, "a" * 25])
def test_list_selection_rejects_bad_ids(store, bad):
    with pytest.raises(InvalidRequestError):
        UserTrelloList(store, "alice", bad)
    with pytest.raises(InvalidRequestError):
        validate_inputs("review_readiness", {"project_key": "atlas", "trello_list_id": bad})


def test_list_selection_is_part_of_persisted_workflow_inputs():
    assert validate_inputs("review_readiness", {"project_key": "atlas", "trello_list_id": "a" * 24}) == {
        "project_key": "ATLAS", "trello_list_id": "a" * 24,
    }


def test_a_redirect_is_refused_and_the_users_token_never_reaches_another_host(store, monkeypatch):
    """Team 4 1.2.0 uses urllib, which follows redirects and forwards headers; our adapter must not."""
    import http.server
    import threading

    reached = []

    class OtherHost(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            reached.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    class RedirectingTrello(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{other.server_address[1]}{self.path}")
            self.end_headers()

        def log_message(self, *args):
            pass

    other = http.server.HTTPServer(("127.0.0.1", 0), OtherHost)
    trello = http.server.HTTPServer(("127.0.0.1", 0), RedirectingTrello)
    for server in (other, trello):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        save(store, "alice")
        monkeypatch.setattr("team_4_issue_tracker_trello.provider.KEY_TOKEN_API_BASE",
                            f"http://127.0.0.1:{trello.server_address[1]}/1")
        with pytest.raises(ProviderError):
            UserTrelloList(store, "alice", ALICE_LIST).list_issues(limit=10)
        assert reached == []  # the redirect was not followed, so the token went nowhere else
    finally:
        for server in (other, trello):
            server.shutdown()
            server.server_close()
