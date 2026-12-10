"""Signing in to a real server: PKCE in the browser (#98), refresh, logout, pickers (#87).

The server is scripted (Routes); the browser is simulated by following the
authorize URL to the CLI's real loopback listener on 127.0.0.1.
"""

import base64
import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from documentagent.config import Config
from documentagent.session import MemoryStore, Session
from documentagent.shell import Shell

from conftest import Routes, Terminal, error, respond

API = "https://reviews.example"
ACCESS = "sfcli_" + "a" * 43
ACCESS2 = "sfcli_" + "b" * 43


class Server:
    """The parts of the API the sign-in uses, plus a log of what the CLI sent."""

    def __init__(self) -> None:
        self.routes = Routes()
        self.codes: dict[str, str] = {}  # code -> challenge it was issued for
        self.refreshes = 0
        self.revoked: list[str] = []
        self.routes.on("GET", "/v1/whoami", self.whoami)
        self.routes.on("POST", "/v1/auth/cli/token", self.token)
        self.routes.on("POST", "/v1/auth/cli/revoke", self.revoke)

    def whoami(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") in {f"Bearer {ACCESS}", f"Bearer {ACCESS2}"}:
            return respond(200, {"id": "laya"})
        return error(401, "unauthenticated", "Sign in")

    def token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert form["client_id"] == "syncflow-cli"
        if form["grant_type"] == "authorization_code":
            challenge = self.codes.pop(form["code"], None)
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if challenge != base64.urlsafe_b64encode(digest).rstrip(b"=").decode():
                return respond(400, {"error": "invalid_grant"})
            return respond(200, {"access_token": ACCESS, "refresh_token": "sfr_1", "token_type": "Bearer",
                                 "expires_in": 900})
        if form["refresh_token"] in self.revoked:
            return respond(400, {"error": "invalid_grant"})
        self.refreshes += 1
        return respond(200, {"access_token": ACCESS2, "refresh_token": f"sfr_{self.refreshes + 1}",
                             "token_type": "Bearer", "expires_in": 900})

    def revoke(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.revoked.append(form["token"])
        return respond(200, {})


class Browser:
    """Stands in for the user approving in the browser."""

    def __init__(self, server: Server, *, approve: bool = True, tamper_state: bool = False) -> None:
        self.server, self.approve, self.tamper_state = server, approve, tamper_state
        self.opened: list[str] = []

    def __call__(self, url: str) -> None:
        self.opened.append(url)
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["code_challenge_method"] == "S256" and query["response_type"] == "code"
        state = "someone-else" if self.tamper_state else query["state"]
        if self.approve:
            self.server.codes["code-1"] = query["code_challenge"]
            back = {"code": "code-1", "state": state}
        else:
            back = {"error": "access_denied", "state": state}
        httpx.get(query["redirect_uri"], params=back)


@pytest.fixture
def server() -> Server:
    return Server()


def shell_for(server: Server, browser: Any = None, *, store: MemoryStore | None = None,
              clock: list[float] | None = None) -> tuple[Shell, Terminal]:
    terminal = Terminal()
    now = clock or [1000.0]
    shell = Shell(Config(API, API + "/agent"), store or MemoryStore(), ui=terminal.ui,
                  transport=httpx.MockTransport(server.routes), open_url=browser or (lambda url: None),
                  clock=lambda: now[0], sign_in_timeout=5)
    return shell, terminal


def test_browser_sign_in_with_pkce_stores_tokens(server: Server) -> None:
    browser = Browser(server)
    shell, terminal = shell_for(server, browser)

    assert shell.handle("/login") == 0

    out = terminal.read()
    assert "Signed in as laya" in out
    assert browser.opened[0].startswith(f"{API}/v1/auth/cli/authorize?")
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A" in browser.opened[0]
    saved = shell.store.load(API)
    assert saved and saved["token"] == ACCESS and saved["refresh_token"] == "sfr_1"
    assert saved["expires_at"] == 1000.0 + 900
    assert ACCESS not in out and "sfr_1" not in out  # tokens are never printed


def test_a_mismatched_state_is_ignored(server: Server) -> None:
    shell, terminal = shell_for(server, Browser(server, tamper_state=True))
    assert shell.handle("/login") == 1
    assert "didn't match this request" in terminal.read()
    assert shell.session is None


def test_declined_in_the_browser(server: Server) -> None:
    shell, terminal = shell_for(server, Browser(server, approve=False))
    assert shell.handle("/login") == 1
    assert "access_denied" in terminal.read()
    assert shell.session is None


def test_never_finishing_times_out(server: Server) -> None:
    terminal = Terminal()
    shell = Shell(Config(API, API), MemoryStore(), ui=terminal.ui, transport=httpx.MockTransport(server.routes),
                  open_url=lambda url: None, sign_in_timeout=0.2)
    assert shell.handle("/login") == 1
    assert "timed out" in terminal.read()


def signed_in(server: Server, clock: list[float]) -> tuple[Shell, Terminal]:
    store = MemoryStore()
    store.save(API, Session(token=ACCESS, email="laya", refresh_token="sfr_1", expires_at=clock[0] + 900))
    return shell_for(server, store=store, clock=clock)


def test_access_token_is_renewed_just_before_it_expires(server: Server, tmp_path: Any,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))  # the refresh lock file
    clock = [1000.0]
    shell, terminal = signed_in(server, clock)

    shell.handle("/whoami")
    assert server.refreshes == 0

    clock[0] += 870  # 30 s left
    assert shell.handle("/whoami") == 0
    assert server.refreshes == 1
    saved = shell.store.load(API)
    assert saved and saved["token"] == ACCESS2 and saved["refresh_token"] == "sfr_2"


def test_a_revoked_refresh_token_signs_you_out(server: Server, tmp_path: Any,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    clock = [1000.0]
    shell, terminal = signed_in(server, clock)
    server.revoked.append("sfr_1")
    clock[0] += 899

    assert shell.handle("/whoami") == 1

    assert "Run /login" in terminal.read()
    assert shell.session is None and shell.store.load(API) is None


def test_logout_revokes_the_refresh_family(server: Server) -> None:
    shell, terminal = signed_in(server, [1000.0])
    assert shell.handle("/logout") == 0
    assert server.revoked == ["sfr_1"]
    assert shell.store.load(API) is None


def test_logout_keeps_you_signed_in_if_revoking_failed(server: Server) -> None:
    shell, terminal = signed_in(server, [1000.0])

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    shell.auth._http._transport = httpx.MockTransport(down)
    assert shell.handle("/logout") == 1
    assert "stays valid until it expires" in terminal.read()
    assert shell.store.load(API) is not None


def test_pasted_credential_is_checked_and_revoked_on_logout(server: Server) -> None:
    server.routes.on("POST", "/v1/auth/cli/logout", lambda r: httpx.Response(204))
    terminal = Terminal()
    terminal.answers.extend([ACCESS])
    shell = Shell(Config(API, API), MemoryStore(), ui=terminal.ui, transport=httpx.MockTransport(server.routes),
                  open_url=lambda url: None)
    assert shell.handle("/login --token") == 0
    assert shell.handle("/logout") == 0
    assert any(r.url.path == "/v1/auth/cli/logout" for r in server.routes.requests)


def test_a_pasted_value_that_isnt_a_credential_is_refused(server: Server) -> None:
    terminal = Terminal()
    terminal.answers.extend(["my-password"])
    shell = Shell(Config(API, API), MemoryStore(), ui=terminal.ui, transport=httpx.MockTransport(server.routes),
                  open_url=lambda url: None)
    assert shell.handle("/login --token") == 2
    assert not any(r.url.path == "/v1/whoami" for r in server.routes.requests)


def test_project_and_trello_list_pickers_send_the_choice(server: Server) -> None:
    server.routes.on("GET", "/v1/projects", lambda r: respond(200, {"projects": ["ATLAS", "ZEUS"]}))
    list_id = "a1b2c3d4e5f6a7b8c9d0e1f2"
    server.routes.on("GET", "/v1/connections/trello/lists",
                     lambda r: respond(200, {"lists": [{"id": list_id, "name": "To do", "board": "Atlas"}]}))
    sent: list[dict[str, Any]] = []

    def start(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return respond(201, {"workflow_id": "wf_1", "scenario": "review_readiness", "status": "completed",
                             "steps": [], "result": {"project_key": "ZEUS", "missing": [], "unknown": []}})

    server.routes.on("POST", "/v1/workflows", start)
    shell, terminal = signed_in(server, [1000.0])
    terminal.answers.extend(["2", "1"])  # project ZEUS, list "To do"

    assert shell.guided_readiness() == 0

    out = terminal.read()
    assert "1  ATLAS" in out and "To do" in out and "(Atlas)" in out
    assert sent[0]["inputs"] == {"project_key": "ZEUS", "trello_list_id": list_id}


def test_a_server_never_offers_to_skip_the_trello_list(server: Server) -> None:
    # #150: a real server requires a list, so Enter used to end in "Select a valid Trello list ID."
    server.routes.on("GET", "/v1/projects", lambda r: respond(200, {"projects": ["ATLAS"]}))
    server.routes.on("GET", "/v1/connections/trello/lists",
                     lambda r: respond(200, {"lists": [{"id": "a1b2c3d4e5f6a7b8c9d0e1f2", "name": "To do",
                                                        "board": "Atlas"}]}))
    shell, terminal = signed_in(server, [1000.0])
    terminal.answers.extend(["1", "", "", ""])  # project ATLAS, then Enter three times at the list

    assert shell.guided_readiness() == 2

    out = terminal.read()
    assert "skip" not in out.lower()
    assert "Type a number from 1 to 1." in out and "nothing was started" in out
    assert not any(r.url.path == "/v1/workflows" for r in server.routes.requests)


@pytest.mark.parametrize("lists", [
    error(409, "reauth_required", "Reconnect Trello."),
    respond(200, {"lists": []}),
])
def test_without_a_usable_trello_list_a_server_says_how_to_fix_it(server: Server, lists: httpx.Response) -> None:
    server.routes.on("GET", "/v1/projects", lambda r: respond(200, {"projects": ["ATLAS"]}))
    server.routes.on("GET", "/v1/connections/trello/lists", lambda r: lists)
    shell, terminal = signed_in(server, [1000.0])
    terminal.answers.extend(["1"])

    assert shell.guided_readiness() == 2

    out = terminal.read()
    assert "/v1/connections" in out or "no open lists" in out
    assert "Trello list ID" not in out
    assert not any(r.url.path == "/v1/workflows" for r in server.routes.requests)


def test_no_dropbox_connection_on_a_server_never_falls_back_to_the_shared_listing(server: Server) -> None:
    server.routes.on("GET", "/v1/projects", lambda r: error(409, "provider_not_connected", "Connect Dropbox"))
    shell, terminal = signed_in(server, [1000.0])
    terminal.answers.extend(["ATLAS"])

    assert shell.pick_project() == "ATLAS"

    assert "Dropbox isn't connected" in terminal.read()
    assert not any(r.url.path == "/files" for r in server.routes.requests)


def test_list_option_must_be_a_trello_list_id(server: Server) -> None:
    shell, terminal = signed_in(server, [1000.0])
    assert shell.handle("/review ATLAS 2026-12-05 --list not-an-id") == 2
    assert "24 characters" in terminal.read()
