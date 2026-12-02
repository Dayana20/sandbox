"""One agent request in production mode, end to end, down to the saved document.

What runs: the API as a production start builds it (production sign-in, the user's own Dropbox, Trello and Google
connections; tests/production_app.py) under uvicorn, trusting only 127.0.0.1 for X-Forwarded-Proto, and the real agent,
asked over HTTPS, which calls that API over plain HTTP the way it does inside Docker. Real HTTP between them, the real
workflow engine and the real approval.

What is replaced: the three providers' network calls. Dropbox is an in-memory storage per user, Trello answers from a
fake OAuth session keyed by the user's own token, and the calendar is in memory. The model is scripted. So this proves the
agent, the API and the per-user provider wiring fit together in production mode; it is not evidence that the real
Dropbox, Trello or Google accept these calls (that is the lab's hand check, docs/HW3-M2-GATEWAY-AUTH.md, step 14).
"""

import io
import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")

from fastapi.testclient import TestClient  # noqa: E402

from app.auth.connection_store import ProviderConnection  # noqa: E402
from app.auth.crypto import TokenCipher  # noqa: E402
from app.auth.slack import SESSION_COOKIE  # noqa: E402
from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService  # noqa: E402
from app.main import create_app  # noqa: E402
from services.agent.app import create_app as create_agent_app  # noqa: E402
from services.agent.config import AgentSettings  # noqa: E402
from services.agent.model import FakeModel, ModelTurn, ToolCall  # noqa: E402
from services.agent.store import InMemoryRunStore  # noqa: E402
from tests.fakes import FakeDocumentStorage  # noqa: E402
from tests.production_app import LAB_ORIGIN, apply_production_settings  # noqa: E402

TODO, DOING, BOBS_LIST = "a" * 24, "b" * 24, "c" * 24
BOARDS: dict[str, list[dict[str, Any]]] = {
    "alice-token": [{"name": "Atlas", "lists": [{"id": TODO, "name": "To do"}, {"id": DOING, "name": "Doing"}]}],
    "bob-token": [{"name": "Bob's board", "lists": [{"id": BOBS_LIST, "name": "Inbox"}]}],
}
CARDS = {
    TODO: [{"id": "1" * 24, "name": "[ATLAS] Only in To do"}],
    DOING: [{"id": "2" * 24, "name": "[ATLAS] Fix login"}],
    BOBS_LIST: [{"id": "3" * 24, "name": "[ATLAS] Bob's private card"}],
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served:
    """The API under uvicorn on a loopback port, the way the container runs it."""

    def __init__(self, app, port: int) -> None:
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                                   access_log=False))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 15
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)
        assert self.server.started, "uvicorn did not start"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


class TrelloResponse:
    def __init__(self, body) -> None:
        self.status_code = 200
        self._text = json.dumps(body).encode()

    def json(self):
        return json.loads(self._text)

    def iter_content(self, chunk_size: int = 65536):
        yield self._text

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


class FakeTrello:
    """Stands in for the user's OAuth1 session: answers only for that user's token, and records what was read."""

    calls: list[tuple[str, str]] = []

    def __init__(self, **kwargs) -> None:
        self.token = kwargs["resource_owner_key"]

    def get(self, url: str, **kwargs):
        FakeTrello.calls.append((self.token, url))
        if url == "https://api.trello.com/1/members/me/boards":
            return TrelloResponse(BOARDS[self.token])
        list_id = url.removeprefix("https://api.trello.com/1/lists/").removesuffix("/cards")
        owned = {item["id"] for board in BOARDS[self.token] for item in board["lists"]}
        assert list_id in owned, "a user's token was used to read someone else's list"
        return TrelloResponse(CARDS[list_id])

    def close(self) -> None:
        return None


def team4_urlopen(request, timeout=None):
    """Stands in for the network inside Team 4's package, which now reads each user's cards."""
    token = request.get_header("Authorization").split('oauth_token="')[1].rstrip('"')
    url = request.full_url.split("?")[0]
    FakeTrello.calls.append((token, url))
    list_id = url.removeprefix("https://api.trello.com/1/lists/").removesuffix("/cards")
    owned = {item["id"] for board in BOARDS[token] for item in board["lists"]}
    assert list_id in owned, "a user's token was used to read someone else's list"
    return io.BytesIO(json.dumps(CARDS[list_id]).encode())


@pytest.fixture
def production(monkeypatch, tmp_path):
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")  # in production: the gateway and the agent's fixed address
    apply_production_settings(monkeypatch, tmp_path, origin=LAB_ORIGIN)
    storages = {"alice": FakeDocumentStorage(), "bob": FakeDocumentStorage()}
    storages["alice"].create_folder("/projects/ATLAS")
    storages["alice"].upload("/projects/ATLAS/notes/standup.md", b"Login bug blocks the release")
    storages["bob"].create_folder("/projects/BOBSPROJECT")
    calendars = {}
    monkeypatch.setattr("app.auth.provider_clients.dropbox.Dropbox", lambda **kwargs: kwargs["oauth2_refresh_token"])
    monkeypatch.setattr("app.auth.provider_clients.DropboxStorage", lambda token: storages[token.removesuffix("-dropbox")])
    monkeypatch.setattr("app.integrations.user_trello.OAuth1Session", FakeTrello)  # the board and list picker
    monkeypatch.setattr("team_4_issue_tracker_trello.provider.urlopen", team4_urlopen)  # reading the cards
    monkeypatch.setattr("app.integrations.user_calendar.UserGoogleCalendar",
                        lambda store, user_id: _MappedCalendarService(calendars.setdefault(user_id, InMemoryCalendarService())))
    FakeTrello.calls = []

    app = create_app()
    users = {}
    for name in ("alice", "bob"):
        cookie, session = app.state.local_slack_store.create_session("T123", name)
        uid = session.user_id
        app.state.user_connection_store.save_connection(ProviderConnection(
            user_id=uid, provider="storage", account_id=name, account_name=name, scopes=("read",), status="connected",
            refresh_token_encrypted=TokenCipher().encrypt(f"{name}-dropbox", uid)))
        trello = json.dumps({"token": f"{name}-token", "token_secret": f"{name}-secret",
                             "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()})
        app.state.user_connection_store.save_connection(ProviderConnection(
            user_id=uid, provider="issues", account_id=name, account_name=name, scopes=("read",), status="connected",
            refresh_token_encrypted=TokenCipher().encrypt(trello, uid)))
        with TestClient(app, base_url=LAB_ORIGIN) as setup:
            setup.cookies.set(SESSION_COOKIE, cookie)
            reply = setup.post("/v1/auth/cli/credentials", headers={"X-CSRF-Token": session.csrf_token})
            assert reply.status_code == 200, reply.text
            users[name] = reply.json()["token"]

    api = Served(app, free_port())
    try:
        yield app, api, users, storages
    finally:
        api.stop()


def agent_for(api: Served, scripts: list[list]):
    """The real agent, with a scripted model per run. It is asked over HTTPS, as through the gateway."""
    pending = [[]] + scripts  # create_app builds one model at startup to check the settings
    settings = AgentSettings(f"http://127.0.0.1:{api.server.config.port}", "fake", None, None, None, 6, 60, 30000, 5)
    app = create_agent_app(settings, store=InMemoryRunStore(), model_factory=lambda: FakeModel(pending.pop(0)))
    return TestClient(app, base_url=LAB_ORIGIN)


def call(name, arguments, call_id):
    return ModelTurn(tool_calls=[ToolCall(call_id, name, arguments)])


def test_an_agent_request_reads_the_list_the_user_chose_and_saves_to_their_own_dropbox(production):
    app, api, users, storages = production
    alice = {"Authorization": f"Bearer {users['alice']}"}
    prepare = {"project_key": "ATLAS", "review_date": "2026-12-04"}
    agent = agent_for(api, [
        # First message: no list given; alice has two, so the tool refuses and the model asks.
        [call("prepare_project_review", prepare, "c1"), call("ask_user", {"question": "Atlas / To do or Atlas / Doing?"}, "c2")],
        # Her answer: the model passes the list she chose.
        [call("prepare_project_review", {**prepare, "trello_list_id": DOING}, "c3"), ModelTurn(text="Prepared.")],
    ])

    with agent:
        first = agent.post("/v1/agent/runs", json={"message": "Prepare my ATLAS review for Friday"}, headers=alice)
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "awaiting_clarification"
        assert [s["error_code"] for s in first.json()["steps"]] == ["trello_list_required", None]

        second = agent.post(f"/v1/agent/runs/{first.json()['run_id']}/messages", json={"message": "Atlas / Doing"},
                            headers=alice)
        assert second.status_code == 200, second.text
        run = second.json()

    assert run["status"] == "awaiting_approval" and run["proposal_id"], run
    # Nothing is saved until alice approves, and only through the API.
    assert "/projects/ATLAS/reviews/2026-12-04.md" not in storages["alice"].files

    with TestClient(app, base_url=LAB_ORIGIN) as client:
        workflow = client.get(f"/v1/workflows/{run['workflow_ids'][0]}", headers=alice).json()
        assert workflow["status"] == "awaiting_approval"
        assert all(step["status"] == "completed" for step in workflow["steps"]), workflow["steps"]
        proposal = client.get(f"/v1/proposals/{run['proposal_id']}", headers=alice).json()
        decided = client.post(f"/v1/proposals/{run['proposal_id']}/decision", headers=alice, json={
            "decision": "approve", "proposal_version": proposal["version"], "proposal_hash": proposal["proposal_hash"],
        })
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "verified_completed", decided.json()

    saved = storages["alice"].download("/projects/ATLAS/reviews/2026-12-04.md").decode()
    assert "[ATLAS] Fix login" in saved                     # the list she chose
    assert "Only in To do" not in saved                     # not the other one
    assert "Bob" not in saved and not any("/reviews/" in path for path in storages["bob"].files)
    # Trello was read only with alice's own token, and only her lists.
    assert {token for token, _ in FakeTrello.calls} == {"alice-token"}
    assert f"https://api.trello.com/1/lists/{DOING}/cards" in [url for _, url in FakeTrello.calls]
    assert f"https://api.trello.com/1/lists/{TODO}/cards" not in [url for _, url in FakeTrello.calls]


def test_a_list_that_is_not_the_users_is_refused_and_no_workflow_starts(production):
    app, api, users, storages = production
    alice = {"Authorization": f"Bearer {users['alice']}"}
    agent = agent_for(api, [[
        call("review_readiness", {"project_key": "ATLAS", "trello_list_id": BOBS_LIST}, "c1"),
        ModelTurn(text="That list is not yours."),
    ]])

    with agent:
        reply = agent.post("/v1/agent/runs", json={"message": "Check ATLAS against Bob's list"}, headers=alice)

    assert reply.status_code == 201, reply.text
    assert [s["error_code"] for s in reply.json()["steps"]] == ["unknown_trello_list"]
    assert reply.json()["workflow_ids"] == []
    assert all(url.endswith("/members/me/boards") for _, url in FakeTrello.calls)  # no card was read
