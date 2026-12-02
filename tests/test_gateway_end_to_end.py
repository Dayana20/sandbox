"""The gateway, the API and the agent together: real Nginx config, real application code, real HTTP between them.

What runs: the committed Nginx files (both names, tests/nginx_both.py) in front of the application built as a production
start builds it (production session mode, production sign-in, all three provider flags; tests/production_app.py) and the
agent service, each under uvicorn with proxy-header handling configured the way the deployment configures it: from the
FORWARDED_ALLOW_IPS environment variable and nothing else.

What does NOT run, and so is not proven here: Slack, Dropbox, Trello and Google. The sessions below are written straight
into the database, because a real sign-in needs a real Slack workspace, and the settings hold made-up client ids and
secrets. This shows that the pieces fit together and that every refusal happens where it should. It is not evidence
that Slack sign-in or any provider connection works; that is a hand check on the lab (docs/HW3-M2-GATEWAY-AUTH.md).

Skipped when `nginx` or `openssl` is not installed (set NGINX_BIN to use one that is not on the PATH).
"""

import http.client
import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
import uvicorn
from sqlalchemy import update

from app.auth.crypto import hash_state
from app.auth.slack import SESSION_COOKIE
from app.db.models import AuthSession, CliCredential
from app.main import create_app
from services.agent.app import create_app as create_agent_app
from services.agent.config import AgentSettings
from services.agent.model import FakeModel, ModelTurn
from services.agent.store import InMemoryRunStore
from tests import test_nginx_gateway as gw
from tests.nginx_both import ADDRESS, DOMAIN, Both, start_both, stop_both
from tests.production_app import PRODUCTION_ORIGIN, ProductionApp, apply_production_settings

pytestmark = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")

# The production domain: the API's production origin is a single name, and this is the one the committed domain file serves.
assert PRODUCTION_ORIGIN == f"https://{DOMAIN}"


class Served:
    """An ASGI app under uvicorn on a loopback port, in a thread, the way the container runs it (`uvicorn ... --workers 1`)."""

    def __init__(self, app, port: int) -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        self.port = port
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 15
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)
        assert self.server.started, "uvicorn did not start"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    def direct(self, method: str, path: str, *, headers: dict[str, str] | None = None, body: bytes | None = None,
               source: str | None = None) -> tuple[int, dict[str, str], bytes]:
        """One request straight to this server, bypassing Nginx, optionally from another loopback source address."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10, source_address=(source, 0) if source else None)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            reply = conn.getresponse()
            return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
        finally:
            conn.close()


@dataclass
class Stack:
    config: ProductionApp
    app: object
    api: Served
    agent: Served
    both: Both
    cookie: str          # a signed-in browser session for alice
    csrf: str

    def send(self, name: str, method: str, path: str, **kwargs):
        reply = self.both.send(name, method, path, **kwargs)
        try:
            data = json.loads(reply.body) if reply.body else None
        except ValueError:
            data = None
        return reply.status, data, reply

    def cookie_headers(self, *, csrf: bool = False) -> dict[str, str]:
        headers = {"Cookie": f"{SESSION_COOKIE}={self.cookie}"}
        if csrf:
            headers["X-CSRF-Token"] = self.csrf
        return headers


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    work = tmp_path_factory.mktemp("e2e")
    with pytest.MonkeyPatch.context() as patch:
        # Exactly the setting the deployment uses: the gateway's address as the API sees it. In this test Nginx connects
        # from 127.0.0.1, so that is the address. (In production it is the Docker network's gateway.)
        patch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
        config = apply_production_settings(patch, work, origin=PRODUCTION_ORIGIN)
        app = create_app()
        api = Served(app, gw.free_port())
        agent_settings = AgentSettings(
            execution_api_url=f"http://127.0.0.1:{api.port}", model_provider="fake", model_name=None,
            anthropic_api_key=None, openai_api_key=None, max_steps=6, max_seconds=60, max_total_tokens=30000,
            request_timeout_seconds=5,
        )
        agent = Served(
            create_agent_app(agent_settings, store=InMemoryRunStore(), model_factory=lambda: FakeModel([ModelTurn(text="hello")])),
            gw.free_port(),
        )
        both, nginx = start_both(work, api_port=api.port, agent_port=agent.port)
        cookie, session = app.state.local_slack_store.create_session("T123", "alice")
        try:
            yield Stack(config, app, api, agent, both, cookie, session.csrf_token)
        finally:
            stop_both(both, nginx)
            agent.stop()
            api.stop()


def error_code(data) -> str | None:
    return (data or {}).get("error", {}).get("code") if isinstance(data, dict) else None


# --- public and gateway-login routes still behave ------------------------------


@pytest.mark.parametrize("name", [DOMAIN, ADDRESS])
def test_the_public_health_check_reaches_the_real_api_on_both_names(stack, name):
    status, data, _ = stack.send(name, "GET", "/health")

    assert status == 200 and data == {"status": "ok"}


@pytest.mark.parametrize("name", [DOMAIN, ADDRESS])
def test_legacy_and_monitoring_routes_still_need_the_gateway_login(stack, name):
    for path in ("/files", "/metrics", "/health/provider", "/health/ready", "/workflows/meeting", "/agent/health", "/agent/metrics"):
        method = "POST" if path == "/workflows/meeting" else "GET"
        status, _, reply = stack.send(name, method, path)
        assert status == 401 and reply.headers["www-authenticate"] == gw.REALM, (name, path)
    status, _, _ = stack.send(name, "GET", "/metrics", headers=stack.both.login())
    assert status == 200
    # A browser session is not a gateway login.
    assert stack.send(name, "GET", "/metrics", headers=stack.cookie_headers())[0] == 401


# --- the browser session through the gateway -------------------------------


def test_a_session_cookie_signs_in_through_the_gateway(stack):
    status, me, _ = stack.send(DOMAIN, "GET", "/v1/me", headers=stack.cookie_headers())

    assert status == 200
    assert me["csrf_token"] == stack.csrf and me["slack_team_id"] == "T123"
    status, who, _ = stack.send(DOMAIN, "GET", "/v1/whoami", headers=stack.cookie_headers())
    assert status == 200 and who == {"id": me["id"]}


def test_no_credential_is_refused_by_the_api_not_the_gateway(stack):
    for method, path in (("GET", "/v1/me"), ("GET", "/v1/whoami"), ("POST", "/v1/workflows"), ("GET", "/v1/projects")):
        status, data, reply = stack.send(DOMAIN, method, path)
        assert status == 401 and error_code(data) == "unauthenticated", (method, path)
        assert "www-authenticate" not in reply.headers      # it is the API's answer, not the gateway's login box


def test_a_made_up_session_is_refused(stack):
    headers = {"Cookie": f"{SESSION_COOKIE}=not-a-session", "X-CSRF-Token": "x"}

    assert stack.send(DOMAIN, "GET", "/v1/me", headers=headers)[0] == 401
    assert stack.send(DOMAIN, "POST", "/v1/workflows", headers=headers)[0] == 401


def test_a_session_that_has_expired_is_refused(stack):
    cookie, session = stack.app.state.local_slack_store.create_session("T123", "expiring")
    headers = {"Cookie": f"{SESSION_COOKIE}={cookie}"}
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=headers)[0] == 200
    with stack.config.sessions.begin() as db:
        db.execute(update(AuthSession).where(AuthSession.token_hash == hash_state(cookie))
                   .values(expires_at=datetime.now(UTC) - timedelta(seconds=5)))

    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=headers)[0] == 401


def test_a_session_from_a_workspace_that_is_not_allowed_is_refused(stack):
    cookie, _ = stack.app.state.local_slack_store.create_session("T999", "mallory")

    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers={"Cookie": f"{SESSION_COOKIE}={cookie}"})[0] == 401


def test_a_state_changing_request_needs_the_csrf_token(stack):
    for headers in (stack.cookie_headers(), {**stack.cookie_headers(), "X-CSRF-Token": "wrong"}):
        status, data, _ = stack.send(DOMAIN, "POST", "/v1/auth/cli/credentials", headers=headers)
        assert status == 403, headers
    status, data, _ = stack.send(DOMAIN, "POST", "/v1/auth/cli/credentials", headers=stack.cookie_headers(csrf=True))
    assert status == 200 and data["token"].startswith("sfcli_")


def test_logout_needs_the_csrf_token_and_ends_the_session(stack):
    cookie, session = stack.app.state.local_slack_store.create_session("T123", "leaving")
    headers = {"Cookie": f"{SESSION_COOKIE}={cookie}"}

    assert stack.send(DOMAIN, "POST", "/v1/auth/logout", headers=headers)[0] == 403
    assert stack.send(DOMAIN, "POST", "/v1/auth/logout", headers={**headers, "X-CSRF-Token": session.csrf_token})[0] == 204
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=headers)[0] == 401


# --- a Bearer credential through the gateway ---------------------------------


@pytest.fixture
def token(stack) -> str:
    status, data, _ = stack.send(DOMAIN, "POST", "/v1/auth/cli/credentials", headers=stack.cookie_headers(csrf=True))
    assert status == 200
    return data["token"]


def test_a_cli_token_reaches_the_api_on_the_routes_that_use_it(stack, token):
    bearer = {"Authorization": f"Bearer {token}"}
    me = stack.send(DOMAIN, "GET", "/v1/me", headers=stack.cookie_headers())[1]

    status, who, _ = stack.send(DOMAIN, "GET", "/v1/whoami", headers=bearer)
    assert status == 200 and who == {"id": me["id"]}
    # Not a route that uses a Bearer token: the gateway drops the header, so the API sees no credential at all.
    assert stack.send(DOMAIN, "GET", "/v1/me", headers=bearer)[0] == 401
    assert stack.send(DOMAIN, "POST", "/v1/auth/cli/credentials", headers=bearer)[0] == 401


def test_a_cli_token_on_the_address_name_reaches_the_origin_check_not_a_login(stack, token):
    # The API's production origin is the domain. The address name reaches the API through the same rules and is refused
    # there, by design: a sign-in is bound to one origin. (The address still serves everything behind the gateway login.)
    status, data, reply = stack.send(ADDRESS, "GET", "/v1/whoami", headers={"Authorization": f"Bearer {token}"})

    assert status == 403 and "www-authenticate" not in reply.headers


def test_the_gateway_login_is_not_a_credential_for_the_api(stack):
    status, data, _ = stack.send(DOMAIN, "GET", "/v1/whoami", headers=stack.both.login())

    assert status == 401 and error_code(data) == "unauthenticated"


@pytest.mark.parametrize("value", [
    "Bearer sfcli_" + "A" * 43, "Bearer sfcli_" + "A" * 42, "Bearer dev:alice", "Bearer dev:alice-with-session", "Basic YWxpY2U6eA==",
    "Bearer", "bearer sfcli_" + "A" * 43,
])
def test_made_up_and_development_tokens_are_refused(stack, value):
    status, data, _ = stack.send(DOMAIN, "GET", "/v1/whoami", headers={"Authorization": value})

    assert status == 401 and error_code(data) == "unauthenticated"


def test_a_token_that_has_expired_or_been_revoked_is_refused(stack, token):
    bearer = {"Authorization": f"Bearer {token}"}
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=bearer)[0] == 200
    with stack.config.sessions.begin() as db:
        db.execute(update(CliCredential).where(CliCredential.token_hash == hash_state(token))
                   .values(expires_at=datetime.now(UTC) - timedelta(seconds=5)))
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=bearer)[0] == 401

    # And revocation: log the terminal client out, then the same token no longer works.
    _, fresh, _ = stack.send(DOMAIN, "POST", "/v1/auth/cli/credentials", headers=stack.cookie_headers(csrf=True))
    other = {"Authorization": f"Bearer {fresh['token']}"}
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=other)[0] == 200
    assert stack.send(DOMAIN, "POST", "/v1/auth/cli/logout", headers=other)[0] == 204
    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=other)[0] == 401


def test_a_token_and_a_cookie_together_use_the_token(stack, token):
    # The API prefers the Authorization header. A bad token is therefore refused even with a good session beside it.
    headers = {**stack.cookie_headers(), "Authorization": "Bearer sfcli_" + "B" * 43}

    assert stack.send(DOMAIN, "GET", "/v1/whoami", headers=headers)[0] == 401


# --- forwarded-header spoofing, against the real API --------------------------


@pytest.mark.parametrize("claim", [
    [("X-Forwarded-Proto", "http")], [("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "http")],
    [("X-Forwarded-Proto", "http"), ("X-Forwarded-Host", "evil.example"), ("Forwarded", "proto=http;host=evil.example")],
    [("X-Forwarded-For", "203.0.113.9"), ("X-Real-IP", "203.0.113.9")],
])
def test_a_client_cannot_change_what_the_api_believes_through_the_gateway(stack, claim):
    headers = [*claim, ("Cookie", f"{SESSION_COOKIE}={stack.cookie}")]

    status, who, _ = stack.send(DOMAIN, "GET", "/v1/whoami", headers=headers)

    assert status == 200, "the gateway's own X-Forwarded-Proto: https (and Host) is what the API sees"


def test_a_client_cannot_use_the_domain_session_under_another_host(stack):
    # The Host the API sees is the name the client asked for. Nginx hands the request to the address server for any
    # name it does not know, and the API refuses a host that is not its production origin.
    status, data, _ = stack.send(ADDRESS, "GET", "/v1/me", headers=stack.cookie_headers())

    assert status == 403 and "origin" in json.dumps(data).lower()


def test_a_direct_request_from_an_untrusted_address_cannot_claim_https(stack):
    # The loopback port is not reachable from outside, but another container on the Docker network could reach it. Its address
    # is not in FORWARDED_ALLOW_IPS, so its X-Forwarded-Proto is ignored and the API sees plain HTTP.
    claim = {"Host": DOMAIN, "X-Forwarded-Proto": "https", "Cookie": f"{SESSION_COOKIE}={stack.cookie}"}
    try:
        untrusted = stack.api.direct("GET", "/v1/whoami", headers=claim, source="127.0.0.2")
    except OSError:
        pytest.skip("this machine cannot connect from 127.0.0.2")
    trusted = stack.api.direct("GET", "/v1/whoami", headers=claim)

    assert untrusted[0] == 403 and b"Production HTTPS origin required" in untrusted[2]
    assert trusted[0] == 200, "the gateway's own address is believed"


def test_a_direct_request_without_the_forwarded_header_is_plain_http_even_from_the_gateway_address(stack):
    status, _, body = stack.api.direct("GET", "/v1/whoami", headers={"Host": DOMAIN, "Cookie": f"{SESSION_COOKIE}={stack.cookie}"})

    assert status == 403 and b"Production HTTPS origin required" in body


def test_the_wrong_host_is_refused_even_from_the_trusted_address(stack):
    status, _, body = stack.api.direct("GET", "/v1/whoami", headers={
        "Host": "evil.example", "X-Forwarded-Proto": "https", "Cookie": f"{SESSION_COOKIE}={stack.cookie}"})

    assert status == 403


def test_other_forwarded_headers_change_nothing_even_when_sent_straight_to_the_api(stack):
    # uvicorn reads only X-Forwarded-Proto and X-Forwarded-For. A claim in any other header does not make a request https.
    status, _, _ = stack.api.direct("GET", "/v1/whoami", headers={
        "Host": DOMAIN, "Forwarded": "proto=https", "X-Forwarded-Ssl": "on", "X-Forwarded-Scheme": "https",
        "X-Url-Scheme": "https", "Front-End-Https": "on", "Cookie": f"{SESSION_COOKIE}={stack.cookie}"})

    assert status == 403


def test_a_peer_that_is_not_the_gateway_gets_no_proxy_trust_from_the_environment_setting(stack, monkeypatch, tmp_path):
    # The setting is the only switch: a second API whose list does not hold the gateway's address believes nobody, so
    # every sign-in route answers "not HTTPS" even through a correct gateway. Fail closed, never open.
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "192.0.2.1")
    other = Served(create_app(), gw.free_port())
    try:
        status, _, body = other.direct("GET", "/v1/whoami", headers={
            "Host": DOMAIN, "X-Forwarded-Proto": "https", "Cookie": f"{SESSION_COOKIE}={stack.cookie}"})
    finally:
        other.stop()

    assert status == 403 and b"Production HTTPS origin required" in body


def test_without_the_setting_uvicorn_trusts_only_loopback(monkeypatch):
    # Inside a container the gateway is never seen from loopback, so the default means "trust nobody": every sign-in
    # request is refused as not HTTPS until the deployment names the gateway's address.
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)

    assert set(str(uvicorn.Config("x:y").forwarded_allow_ips).split(",")) == {"127.0.0.1", "::1"}


# --- the agent --------------------------------------------------------------


def test_the_agent_refuses_a_caller_with_no_credential(stack):
    status, data, _ = stack.send(DOMAIN, "POST", "/agent/v1/agent/runs",
                                 headers={"Content-Type": "application/json"}, body=b'{"message": "hi"}')

    assert status == 401 and error_code(data) == "unauthenticated"


def test_the_agent_does_not_accept_a_development_token_through_the_gateway(stack):
    status, data, _ = stack.send(DOMAIN, "POST", "/agent/v1/agent/runs", body=b'{"message": "hi"}',
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer dev:alice"})

    assert status == 401 and error_code(data) == "unauthenticated"


def test_the_agent_asks_for_the_csrf_token_on_a_cookie_post_before_doing_anything(stack):
    status, data, _ = stack.send(DOMAIN, "POST", "/agent/v1/agent/runs", body=b'{"message": "hi"}',
                                 headers={**stack.cookie_headers(), "Content-Type": "application/json"})

    assert status == 403 and error_code(data) == "csrf_failed"


def test_the_agents_own_pages_keep_the_gateway_login(stack):
    for path in ("/agent/health", "/agent/docs", "/agent/openapi.json"):
        assert stack.send(DOMAIN, "GET", path)[0] == 401, path
    assert stack.send(DOMAIN, "GET", "/agent/health", headers=stack.both.login())[0] == 200


def test_the_api_refuses_the_agents_plain_http_call_to_the_container_address(stack):
    # The agent calls the API at http://api:8000 on the Docker network: plain HTTP, and `api:8000` as the Host. The API's
    # production origin check refuses both, and it must keep doing so; that is the check working. How the agent's call is
    # to pass it, without weakening the check, is the open item for Annie (docs/HW3-M2-GATEWAY-AUTH.md, "Agent to API").
    internal = {"Host": f"127.0.0.1:{stack.api.port}", "Authorization": "Bearer sfcli_" + "A" * 43}
    status, _, body = stack.api.direct("GET", "/v1/whoami", headers=internal)

    assert status == 403 and b"Production HTTPS origin required" in body


@pytest.mark.xfail(strict=True, reason=(
    "Open for Annie: the agent's call to the API is plain HTTP to `api:8000`, which the API's production origin check refuses "
    "(403), so no signed-in agent run can start. Remove this mark when the agent's calls pass that check without weakening it."
))
def test_an_agent_run_succeeds_with_a_cli_token_through_the_gateway(stack, token):
    status, data, _ = stack.send(DOMAIN, "POST", "/agent/v1/agent/runs", body=b'{"message": "hi"}',
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})

    assert status == 201 and data["status"] == "completed", (status, data)


@pytest.mark.xfail(strict=True, reason="Open for Annie, same cause as above: the agent cannot reach the API's session routes.")
def test_an_agent_run_succeeds_with_a_browser_session_through_the_gateway(stack):
    status, data, _ = stack.send(DOMAIN, "POST", "/agent/v1/agent/runs", body=b'{"message": "hi"}',
                                 headers={**stack.cookie_headers(csrf=True), "Content-Type": "application/json"})

    assert status == 201 and data["status"] == "completed", (status, data)


# --- the Trello list picker the terminal client uses ---------------------------------------------------------------------


def test_the_trello_list_picker_takes_a_cli_token_through_the_gateway(stack, token):
    # A user who has not connected Trello. The answer must come from the application's own check, which proves the token reached
    # it, and nothing leaves this machine: the application looks the connection up before it would ever call Trello.
    status, data, reply = stack.send(DOMAIN, "GET", "/v1/connections/trello/lists", headers={"Authorization": f"Bearer {token}"})

    assert status == 409 and error_code(data) == "provider_not_connected"
    assert "www-authenticate" not in reply.headers


def test_the_trello_list_picker_takes_the_browser_session_too(stack):
    status, data, _ = stack.send(DOMAIN, "GET", "/v1/connections/trello/lists", headers=stack.cookie_headers())

    assert status == 409 and error_code(data) == "provider_not_connected"


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Bearer sfcli_" + "A" * 43}, {"Authorization": "Bearer dev:alice"}, {"Authorization": "Basic YWxpY2U6eA=="},
    {"Cookie": f"{SESSION_COOKIE}=not-a-session"}, {"Authorization": "Bearer sfcli_" + "A" * 42},
])
def test_the_trello_list_picker_refuses_every_caller_without_a_valid_credential(stack, headers):
    status, data, reply = stack.send(DOMAIN, "GET", "/v1/connections/trello/lists", headers=headers)

    assert status == 401 and error_code(data) == "unauthenticated" and "www-authenticate" not in reply.headers


def test_the_trello_list_picker_refuses_an_expired_and_a_revoked_token(stack, token):
    bearer = {"Authorization": f"Bearer {token}"}
    assert stack.send(DOMAIN, "GET", "/v1/connections/trello/lists", headers=bearer)[0] == 409
    assert stack.send(DOMAIN, "POST", "/v1/auth/cli/logout", headers=bearer)[0] == 204

    assert stack.send(DOMAIN, "GET", "/v1/connections/trello/lists", headers=bearer)[0] == 401


def test_the_trello_list_picker_is_not_reachable_with_a_token_under_the_address_name(stack, token):
    # The API's production origin is the domain; the address name is refused by the API (403), not given a login box.
    status, _, reply = stack.send(ADDRESS, "GET", "/v1/connections/trello/lists", headers={"Authorization": f"Bearer {token}"})

    assert status == 403 and "www-authenticate" not in reply.headers
