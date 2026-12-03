"""infra/nginx/optional/slack-bot.conf: exactly two POST routes to the Slack bot, and nothing else, on both names, in a real Nginx.

The bot (clients/slack, PR #105) is optional. Its two routes are one file the operator installs next to the gateway files; both 443
servers include that directory, so the committed gateway is the same with or without the bot. What these tests pin down:

- POST to exactly /slack/commands and /slack/interactions reaches the bot, with Slack's signed headers and body untouched and none of
  the caller's own credentials; every other method, and every other spelling of those paths, does not;
- the API's /v1/auth/slack/bot-token (the bot's own credential endpoint) is NOT reachable through the gateway: 404, even with a valid login;
- the bot rejects what it should (unsigned, wrongly signed, stale, tampered), checked against the real bot when its code is present
  (it arrives with PR #105; until then that part is skipped, and the stub-based tests above still run).

Skipped without `nginx` and `openssl`.
"""

import hashlib
import hmac
import sys
import time
from pathlib import Path

import pytest

from tests import test_nginx_gateway as gw
from tests.nginx_both import DOMAIN, NAMES, start_both, stop_both

ROOT = Path(__file__).resolve().parent.parent
SNIPPET = (ROOT / "infra" / "nginx" / "optional" / "slack-bot.conf").read_text()
ROUTES = ["/slack/commands", "/slack/interactions"]
TOKEN = "Bearer sfcli_" + "A1_-" * 10 + "abc"
SLACK_HEADERS = {
    "X-Slack-Request-Timestamp": "1700000000", "X-Slack-Signature": "v0=" + "ab" * 32,
    "Content-Type": "application/x-www-form-urlencoded",
}
BODY = b"command=%2Fdocagent&text=help&user_id=U1&team_id=T1&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2Fx"

pytestmark = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    server, process = start_both(tmp_path_factory.mktemp("slack-routes"), optional={"slack-bot.conf": SNIPPET})
    yield server
    stop_both(server, process)


@pytest.fixture(scope="module")
def without_the_bot(tmp_path_factory):
    server, process = start_both(tmp_path_factory.mktemp("no-slack-routes"))      # the include hook, an empty directory
    yield server
    stop_both(server, process)


@pytest.fixture(autouse=True)
def forget_requests(request):
    for name in ("both", "without_the_bot"):
        if name in request.fixturenames:
            request.getfixturevalue(name).forget()


def nothing_reached_any_upstream(server) -> bool:
    return server.upstream.requests == [] and server.agent.requests == [] and server.bot.requests == []


# --- the two routes ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_a_post_to_each_route_reaches_the_bot_without_a_login_and_untouched(both, name, route):
    reply = both.send(name, "POST", route, headers=SLACK_HEADERS, body=BODY)

    assert reply.status == 200 and "www-authenticate" not in reply.headers
    (seen,) = both.bot.requests
    assert (seen.method, seen.target) == ("POST", route)
    for header, value in SLACK_HEADERS.items():
        assert seen.headers[header.lower()] == value                        # the signed request, byte for byte
    assert both.upstream.requests == [] and both.agent.requests == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_none_of_the_callers_own_credentials_or_claims_reach_the_bot(both, name, route):
    both.send(name, "POST", route, body=BODY, headers=[
        *SLACK_HEADERS.items(), ("Authorization", TOKEN), ("Cookie", "local_slack_session=abc"), ("X-CSRF-Token", "t"),
        ("X-Bot-Secret", "y" * 40), ("Forwarded", "proto=http"), ("X-Forwarded-Host", "evil.example"), ("X-Forwarded-Port", "80"),
        ("X-Forwarded-Proto", "http"), ("X-Forwarded-Proto", "https"), ("X-Real-IP", "6.6.6.6"),
    ])

    (seen,) = both.bot.requests
    for header in ("authorization", "cookie", "x-csrf-token", "x-bot-secret", "forwarded", "x-forwarded-host", "x-forwarded-port"):
        assert header not in seen.headers, header
    assert [v for k, v in seen.raw if k == "x-forwarded-proto"] == ["https"]
    assert seen.headers["x-real-ip"] == "127.0.0.1"


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_the_gateways_basic_login_is_not_forwarded_even_when_a_caller_sends_it(both, name, route):
    both.send(name, "POST", route, headers={**SLACK_HEADERS, **both.login()}, body=BODY)

    (seen,) = both.bot.requests
    assert "authorization" not in seen.headers and both.password not in str(seen.raw)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("method", ["GET", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_any_other_method_is_refused_by_the_gateway_with_405_and_never_reaches_the_bot(both, name, route, method):
    for extra in ({}, both.login(), {"Authorization": TOKEN}):
        both.forget()
        reply = both.send(name, method, route, headers=extra)
        assert reply.status == 405 and reply.headers["allow"] == "POST", (method, extra)
        assert nothing_reached_any_upstream(both)


MALFORMED = [
    "//slack/commands", "///slack/commands", "/slack//commands", "/slack/./commands", "/slack/commands?", "/slack/commands?x=1",
    "/slack/commands?x=%2f", "/slack/%63ommands", "/slack/%43ommands", "/slack%2fcommands", "/slack/commands%2f", "/slack/commands%00",
    "/slack/commands%20", "/slack/commands;x", "/slack/commands/", "/slack/commands/x", "/slack/commands/..", "/slack/interactions/..",
    "/slack/../slack/commands", "/x/../slack/commands", "/slack/command", "/slack/commandss", "/slack/interaction", "/SLACK/commands",
    "/Slack/Commands", "/slack/interactions.json", "/slack/", "/slack", "/slack/health", "/slack/events", "/slack/commands/interactions",
    "//slack/interactions", "/slack/interactions?payload=x",
]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("target", MALFORMED)
def test_a_malformed_path_never_reaches_the_bot_or_anything_else_without_the_login(both, name, target):
    for method in ("POST", "GET"):
        for extra in ({}, SLACK_HEADERS, {"Authorization": TOKEN}):
            both.forget()
            reply = both.send(name, method, target, headers=extra, body=BODY if method == "POST" else None)
            assert nothing_reached_any_upstream(both), (method, target, extra)
            assert reply.status in (400, 401, 404, 405), (method, target, reply.status)


@pytest.mark.parametrize("name", NAMES)
def test_the_limit_is_the_apis_64_kib(both, name):
    # The API verifies at most 64 KiB of a signed Slack request (MAX_BODY_BYTES in app/auth/slack_bot.py).
    reply = both.send(name, "POST", "/slack/commands", headers={**SLACK_HEADERS, "Content-Length": str(64 * 1024 + 1)})

    assert reply.status == 413 and nothing_reached_any_upstream(both)


@pytest.mark.parametrize("name", NAMES)
def test_a_body_over_the_limit_is_refused_by_the_gateway(both, name):
    reply = both.send(name, "POST", "/slack/commands", headers={**SLACK_HEADERS, "Content-Length": str(300 * 1024)})

    assert reply.status == 413 and nothing_reached_any_upstream(both)


# --- the bot's own credential endpoint stays closed --------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("method", ["POST", "GET", "PUT", "HEAD"])
def test_the_bot_token_endpoint_is_closed_at_the_gateway_even_with_a_valid_login(both, name, method):
    for extra in ({}, {**SLACK_HEADERS, "X-Bot-Secret": "y" * 40}, {"Authorization": TOKEN, "X-Bot-Secret": "y" * 40},
                  {**both.login(), **SLACK_HEADERS, "X-Bot-Secret": "y" * 40}):
        both.forget()
        reply = both.send(name, method, "/v1/auth/slack/bot-token", headers=extra, body=BODY if method == "POST" else None)
        assert reply.status == 404, (method, extra)
        assert nothing_reached_any_upstream(both)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("target", [
    "/slack/bot-token", "/slack/v1/auth/slack/bot-token", "/v1/auth/slack/bot-token/", "//v1/auth/slack/bot-token", "/v1/auth/slack/bot-token?x=1&y=/slack/commands",
    "/v1/auth/slack/%62ot-token", "/v1/auth/slack/../slack/bot-token", "/slack/commands/../../v1/auth/slack/bot-token",
])
def test_no_spelling_reaches_the_bot_token_endpoint_through_the_slack_routes_or_around_the_login(both, name, target):
    both.send(name, "POST", target, headers={**SLACK_HEADERS, "X-Bot-Secret": "y" * 40}, body=BODY)

    assert nothing_reached_any_upstream(both)


@pytest.mark.parametrize("name", NAMES)
def test_with_the_bot_installed_the_rest_of_the_gateway_is_unchanged(both, name):
    assert both.send(name, "GET", "/health").status == 200
    assert both.send(name, "GET", "/files").status == 401
    assert both.send(name, "GET", "/agent/health").status == 401
    assert both.send(name, "GET", "/v1/whoami", headers={"Authorization": TOKEN}).status == 200
    assert both.upstream.requests[-1].headers["authorization"] == TOKEN
    assert both.bot.requests == []


# --- without the bot installed -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_without_the_file_the_two_routes_do_not_exist_and_get_the_gateway_login(without_the_bot, name, route):
    reply = without_the_bot.send(name, "POST", route, headers=SLACK_HEADERS, body=BODY)

    assert reply.status == 401 and reply.headers["www-authenticate"] == gw.REALM
    assert nothing_reached_any_upstream(without_the_bot)


# --- the real bot behind the real gateway (needs PR #105's code; skipped until it is on this branch) ----------------------


def real_bot():
    for path in (ROOT / "clients" / "slack", ROOT / "clients" / "cli"):
        if path.exists() and str(path) not in sys.path:
            sys.path.insert(0, str(path))
    pytest.importorskip("rich")                       # the bot reuses the terminal client's formatter
    app_module = pytest.importorskip("docbot.app")
    config_module = pytest.importorskip("docbot.config")
    return app_module, config_module


@pytest.fixture(scope="module")
def with_the_real_bot(tmp_path_factory):
    app_module, config_module = real_bot()
    from tests.test_gateway_end_to_end import Served

    config = config_module.BotConfig(api_url="http://127.0.0.1:9", agent_url="http://127.0.0.1:9",
                                     signing_secret="s" * 32, bot_api_secret="b" * 40)
    served = Served(app_module.create_app(config), gw.free_port())
    work = tmp_path_factory.mktemp("real-bot")
    server, process = start_both(work, optional={"slack-bot.conf": SNIPPET.replace("127.0.0.1:8002", f"127.0.0.1:{served.port}")})
    # the stub's own port is unused here: the snippet now points at the real bot
    yield server
    stop_both(server, process)
    served.stop()


def sign(body: bytes, *, secret: str = "s" * 32, timestamp: int | None = None) -> dict[str, str]:
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    digest = hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": "v0=" + digest, "Content-Type": "application/x-www-form-urlencoded"}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
def test_the_real_bot_answers_a_correctly_signed_request(with_the_real_bot, name, route):
    body = b"command=%2Fdocagent&text=help&user_id=U1&team_id=T1&response_url=https%3A%2F%2Fexample.invalid%2Fr"
    reply = with_the_real_bot.send(name, "POST", route, headers=sign(body), body=body)

    assert reply.status == 200


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", ["unsigned", "wrong secret", "stale", "future", "tampered body", "bad timestamp", "empty signature"])
def test_the_real_bot_rejects_what_slack_would_never_send(with_the_real_bot, name, route, case):
    body = b"command=%2Fdocagent&text=help&user_id=U1&team_id=T1&response_url=https%3A%2F%2Fexample.invalid%2Fr"
    headers = {
        "unsigned": {},
        "wrong secret": sign(body, secret="z" * 32),
        "stale": sign(body, timestamp=int(time.time()) - 600),
        "future": sign(body, timestamp=int(time.time()) + 600),
        "tampered body": sign(body),                                  # signed for `body`, but another body is sent
        "bad timestamp": {**sign(body), "X-Slack-Request-Timestamp": "yesterday"},
        "empty signature": {**sign(body), "X-Slack-Signature": ""},
    }[case]
    sent = body + b"&extra=1" if case == "tampered body" else body
    reply = with_the_real_bot.send(name, "POST", route, headers=headers, body=sent)

    assert reply.status == 401


@pytest.mark.parametrize("name", NAMES)
def test_spoofed_credentials_do_not_make_an_unsigned_request_acceptable_to_the_real_bot(with_the_real_bot, name):
    reply = with_the_real_bot.send(name, "POST", "/slack/commands", body=b"command=x", headers={
        "Authorization": TOKEN, "Cookie": "local_slack_session=abc", "X-Bot-Secret": "b" * 40, "X-Forwarded-Proto": "https",
        "X-Forwarded-For": "52.0.0.1", **with_the_real_bot.login()})

    assert reply.status == 401


# --- the lab verification script's optional bot checks -----------------------------------------------------------------------

SCRIPT = ROOT / "scripts" / "lab_gateway_checks.sh"
BOT_CHECKS = [
    "POST /slack/commands unsigned is refused by the bot, not by the login box", "GET /slack/commands is not a route (405)",
    "/slack/commands with a query string is not the route (404)", "POST /slack/interactions unsigned is refused by the bot, not by the login box",
    "GET /slack/interactions is not a route (405)", "/slack/interactions with a query string is not the route (404)",
    "//slack/commands is not the route (404)", "/slack/commands/ is not the route (login box)",
    "the bot's token endpoint is closed at the gateway (404)",
]


def script_output(server, **extra) -> str:
    import os
    import shutil
    import subprocess

    if shutil.which("bash") is None or shutil.which("curl") is None:
        pytest.skip("needs bash and curl")
    env = {**os.environ, "HTTPS_PORT": str(server.https_port), "HTTP_PORT": str(server.http_port), "RESOLVE_TO": "127.0.0.1",
           "CACERT": str(server.certs[DOMAIN]), **extra}
    return subprocess.run(["bash", str(SCRIPT), DOMAIN], capture_output=True, text=True, env=env, timeout=240).stdout


def test_the_script_checks_nothing_about_the_bot_unless_asked(both):
    assert "/slack/" not in script_output(both)


def test_the_script_notices_a_bot_that_accepts_a_request_nobody_signed(both):
    # The stub answers 200 to everything, which is what a bot that did not check Slack's signature would do.
    out = script_output(both, CHECK_SLACK_BOT="1")

    assert "FAIL  POST /slack/commands unsigned is refused by the bot, not by the login box: expected 401, got 200" in out
    assert "PASS  GET /slack/commands is not a route (405)" in out and "PASS  //slack/commands is not the route (404)" in out
    assert "PASS  the bot's token endpoint is closed at the gateway (404)" in out


def test_the_script_notices_that_the_bots_routes_are_not_installed(without_the_bot):
    out = script_output(without_the_bot, CHECK_SLACK_BOT="1")

    assert "FAIL  GET /slack/commands is not a route (405): expected 405, got 401" in out
    assert "PASS  the bot's token endpoint is closed at the gateway (404)" in out


def test_every_bot_check_passes_against_the_real_bot(with_the_real_bot):
    out = script_output(with_the_real_bot, CHECK_SLACK_BOT="1")

    for label in BOT_CHECKS:
        assert f"PASS  {label}" in out, (label, out)
