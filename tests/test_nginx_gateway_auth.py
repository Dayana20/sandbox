"""What the gateway forwards to the application, and what it never does, on both names, in a real Nginx.

The gateway has one job here: decide which requests are asked for its Basic login, and which headers of the
rest reach the API and the agent. The two stubs record what arrives, so each test says both what the caller got and what
the application would have seen. Everything runs on the address name and the domain name (tests/nginx_both.py), because
they are two server blocks that must not drift.

These tests prove the gateway's rules. They do not prove the application's: the application's own checks are in
tests/test_gateway_end_to_end.py, and a real Slack, Dropbox, Trello or Google sign-in is not tested anywhere in this
repository (docs/HW3-M2-GATEWAY-AUTH.md lists what still has to be done by hand).
"""

import re

import pytest

from tests import test_nginx_gateway as gw
from tests.gateway_routes import (
    ALL_APP_AUTH_ROUTES,
    ALL_BEARER_ROUTES,
    ALL_PROTECTED_ROUTES,
    PUBLIC_ROUTES,
    concrete,
)
from tests.nginx_both import DOMAIN_FILE, MAIN, NAMES, start_both, stop_both

pytestmark = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")

TOKEN = "Bearer sfcli_" + "A1_-" * 10 + "abc"      # `Bearer sfcli_` + 43 URL-safe characters
assert len(TOKEN) == len("Bearer sfcli_") + 43
SESSION = "local_slack_session=session-value-123"


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    server, process = start_both(tmp_path_factory.mktemp("both-auth"))
    yield server
    stop_both(server, process)


@pytest.fixture(autouse=True)
def forget_requests(request):
    if "both" in request.fixturenames:
        request.getfixturevalue("both").forget()


def reached(both, target: str):
    """The stub a path belongs to, and what it recorded."""
    stub = both.agent if target.startswith("/agent/") else both.upstream
    return stub.requests


def authorization_seen(seen) -> list[str]:
    return [value for name, value in seen.raw if name == "authorization"]


APP_AUTH = sorted(ALL_APP_AUTH_ROUTES)
BEARER = sorted(ALL_BEARER_ROUTES)
NOT_BEARER = sorted(ALL_APP_AUTH_ROUTES - ALL_BEARER_ROUTES)
GATEWAY_LOGIN = sorted(ALL_PROTECTED_ROUTES)


# --- who is asked for the gateway login ---------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), APP_AUTH)
def test_application_signed_in_routes_are_not_asked_for_the_gateway_login(both, name, method, template):
    path = concrete(template)
    reply = both.send(name, method, path)

    assert reply.status == 200, "the request should reach the application, which does its own sign-in"
    (seen,) = reached(both, path)
    assert (seen.method, seen.target) == (method, path.removeprefix("/agent") if path.startswith("/agent/") else path)
    assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), GATEWAY_LOGIN)
def test_every_other_route_still_needs_the_gateway_login(both, name, method, template):
    path = concrete(template)
    reply = both.send(name, method, path)

    assert reply.status == 401 and reply.headers["www-authenticate"] == gw.REALM
    assert reached(both, path) == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), GATEWAY_LOGIN)
def test_a_bearer_token_does_not_open_a_gateway_login_route(both, name, method, template):
    path = concrete(template)
    reply = both.send(name, method, path, headers={"Authorization": TOKEN})

    assert reply.status == 401
    assert reached(both, path) == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
@pytest.mark.parametrize("path", ["/v1/workflows", "/v1/whoami", "/v1/me", "/agent/v1/agent/runs"])
def test_only_the_listed_methods_skip_the_login(both, name, method, path):
    reply = both.send(name, method, path)

    assert reply.status == 401
    assert reached(both, path) == []


# --- Basic credentials never reach the application ----------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), sorted(ALL_APP_AUTH_ROUTES | ALL_PROTECTED_ROUTES | {("GET", p) for _, p in PUBLIC_ROUTES}))
def test_the_gateway_login_is_never_forwarded_on_any_route(both, name, method, template):
    path = concrete(template)
    reply = both.send(name, method, path, headers=both.login())

    assert reply.status == 200
    (seen,) = reached(both, path)
    assert authorization_seen(seen) == []
    assert both.password not in str(seen.raw) and both.user not in str(seen.raw)


@pytest.mark.parametrize("name", NAMES)
def test_a_wrong_basic_login_on_a_signed_in_route_is_not_forwarded_either(both, name):
    both.send(name, "GET", "/v1/whoami", headers={"Authorization": "Basic d3Jvbmc6d3Jvbmc="})

    (seen,) = both.upstream.requests
    assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
def test_a_browser_that_remembers_the_gateway_login_still_signs_in_with_its_cookie(both, name):
    # Browsers resend a Basic login they were once asked for on every request to that site.
    both.send(name, "GET", "/v1/me", headers={**both.login(), "Cookie": SESSION})

    (seen,) = both.upstream.requests
    assert authorization_seen(seen) == []
    assert ("cookie", SESSION) in seen.raw


# --- a Bearer token is forwarded only where it is meant to be used ----------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), BEARER)
def test_a_well_formed_bearer_token_reaches_the_routes_that_use_it_unchanged(both, name, method, template):
    path = concrete(template)
    both.send(name, method, path, headers={"Authorization": TOKEN})

    (seen,) = reached(both, path)
    assert authorization_seen(seen) == [TOKEN]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "template"), NOT_BEARER)
def test_a_bearer_token_is_dropped_on_routes_that_do_not_use_one(both, name, method, template):
    path = concrete(template)
    both.send(name, method, path, headers={"Authorization": TOKEN})

    (seen,) = reached(both, path)
    assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("path", ["/", "/health", "/docs", "/openapi.json"])
def test_a_bearer_token_is_dropped_on_the_public_routes(both, name, path):
    both.send(name, "GET", path, headers={"Authorization": TOKEN})

    (seen,) = both.upstream.requests
    assert authorization_seen(seen) == []


BAD_TOKENS = [
    "Bearer sfcli_" + "A" * 42,                 # one character short
    "Bearer sfcli_" + "A" * 44,                 # one too long
    "Bearer sfcli_" + "A" * 42 + "!",           # not URL-safe
    "Bearer sfcli_" + "A" * 42 + " ",           # trailing space
    "Bearer  sfcli_" + "A" * 43,                # two spaces
    "bearer sfcli_" + "A" * 43,                 # the application matches `Bearer` exactly
    "BEARER sfcli_" + "A" * 43,
    "Bearer SFCLI_" + "A" * 43,
    "Bearer sfcli_",
    "Bearer ",
    "Bearer",
    "Bearer dev:alice",                         # development sign-in, which production must never be offered
    "Bearer eyJhbGciOiJIUzI1NiJ9.e30.x",        # some other kind of token
    "Bearer sfcli_" + "A" * 43 + ",Basic eA==",   # a second credential smuggled in the same value
    "Bearer sfcli_" + "A" * 20 + "\t" + "A" * 23,
    "Token sfcli_" + "A" * 43,
    "sfcli_" + "A" * 43,
    "Basic " + "A" * 43,
    "Digest username=x",
]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", BAD_TOKENS)
def test_a_malformed_or_foreign_credential_is_stopped_at_the_gateway(both, name, value):
    both.send(name, "GET", "/v1/whoami", headers={"Authorization": value})

    (seen,) = both.upstream.requests
    assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
def test_two_authorization_headers_never_forward_a_basic_login(both, name):
    # Nginx refuses a repeated Authorization header outright (400). Whatever it does, a Basic login is never forwarded.
    for pairs in (
        [("Authorization", TOKEN), ("Authorization", both.login()["Authorization"])],
        [("Authorization", both.login()["Authorization"]), ("Authorization", TOKEN)],
    ):
        both.forget()
        both.send(name, "GET", "/v1/whoami", headers=pairs)
        for seen in both.upstream.requests:
            forwarded = authorization_seen(seen)
            assert len(forwarded) <= 1
            assert all(value.startswith("Bearer sfcli_") for value in forwarded)


@pytest.mark.parametrize("name", NAMES)
def test_a_bearer_token_does_not_stop_the_session_cookie_and_csrf_header_going_through(both, name):
    both.send(name, "POST", "/v1/workflows", headers={"Authorization": TOKEN, "Cookie": SESSION, "X-CSRF-Token": "csrf-1"})

    (seen,) = both.upstream.requests
    assert authorization_seen(seen) == [TOKEN]
    assert ("cookie", SESSION) in seen.raw
    assert seen.headers["x-csrf-token"] == "csrf-1"


# --- the browser session: cookie and CSRF token pass through as sent -------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/v1/me"), ("POST", "/v1/auth/logout"), ("POST", "/v1/workflows"),
    ("POST", "/v1/proposals/pr_1/decision"), ("POST", "/agent/v1/agent/runs"), ("POST", "/agent/v1/agent/runs/run_1/messages"),
])
def test_the_session_cookie_and_the_csrf_token_reach_the_application_unchanged(both, name, method, path):
    cookie = f"{SESSION}; local_slack_oauth=state-value; theme=dark"
    both.send(name, method, path, headers={"Cookie": cookie, "X-CSRF-Token": "token-from-v1-me"})

    (seen,) = reached(both, path)
    assert ("cookie", cookie) in seen.raw
    assert seen.headers["x-csrf-token"] == "token-from-v1-me"
    assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
def test_the_sign_in_redirect_and_the_session_cookie_come_back_untouched(both, name):
    # What the application sets reaches the browser as is: the gateway adds no cookie and removes none.
    reply = both.send(name, "GET", "/v1/me")
    assert "set-cookie" not in reply.headers
    assert reply.headers.get("x-request-id") == "stub-request-id"


# --- forwarded headers cannot be spoofed -------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_the_gateway_sets_the_protocol_header_whatever_the_client_sent(both, name):
    both.send(name, "GET", "/health", headers=[
        ("X-Forwarded-Proto", "http"), ("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "javascript"),
    ])

    (seen,) = both.upstream.requests
    assert [value for key, value in seen.raw if key == "x-forwarded-proto"] == ["https"]


@pytest.mark.parametrize("name", NAMES)
def test_the_gateway_sets_the_protocol_header_on_the_agent_too(both, name):
    both.send(name, "POST", "/agent/v1/agent/runs", headers=[("X-Forwarded-Proto", "http"), ("X-Forwarded-Proto", "wss")])

    (seen,) = both.agent.requests
    assert [value for key, value in seen.raw if key == "x-forwarded-proto"] == ["https"]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("path", ["/health", "/v1/whoami", "/agent/v1/agent/runs/run_1"])
def test_other_forwarded_headers_from_the_client_do_not_reach_the_application(both, name, path):
    both.send(name, "GET", path, headers=[
        ("Forwarded", "for=6.6.6.6;proto=http;host=evil.example"),
        ("X-Forwarded-Host", "evil.example"), ("X-Forwarded-Port", "80"),
        ("X-Forwarded-For", "6.6.6.6"), ("X-Real-IP", "7.7.7.7"),
    ])

    (seen,) = reached(both, path)
    assert "forwarded" not in seen.headers and "x-forwarded-host" not in seen.headers
    assert "x-forwarded-port" not in seen.headers
    assert seen.headers["x-real-ip"] == "127.0.0.1"
    # The client's own X-Forwarded-For is kept in the chain, but the address Nginx saw is the last entry, which is
    # the one the application's proxy handling trusts.
    assert seen.headers["x-forwarded-for"].split(", ")[-1] == "127.0.0.1"


@pytest.mark.parametrize("name", NAMES)
def test_the_host_the_application_sees_is_the_name_the_client_asked_for(both, name):
    both.send(name, "GET", "/health")
    (seen,) = both.upstream.requests
    assert seen.headers["host"] == name


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("path", ["/v1/whoami", "/v1/workflows", "/agent/v1/agent/runs", "/health"])
def test_plain_http_is_redirected_and_nothing_reaches_the_application(both, name, path):
    # A token or cookie sent over plain HTTP is not passed on, and a claim of HTTPS in the headers changes nothing.
    reply = both.send(name, "GET", path, plain=True, headers=[
        ("X-Forwarded-Proto", "https"), ("Authorization", TOKEN), ("Cookie", SESSION), ("X-CSRF-Token", "t"),
    ])

    assert reply.status == 301 and reply.headers["location"] == f"https://{name}{path}"
    assert both.upstream.requests == [] and both.agent.requests == []


@pytest.mark.parametrize("name", NAMES)
def test_an_http_post_is_redirected_not_forwarded(both, name):
    reply = both.send(name, "POST", "/v1/workflows", plain=True, headers={"Authorization": TOKEN}, body=b"{}")

    assert reply.status == 301
    assert both.upstream.requests == []


# --- no spelling of an application route gets around the login -------------------

SIGNED_IN_VARIANTS = [
    "//v1/whoami", "///v1/whoami", "/./v1/whoami", "/v1/./whoami", "/v1//whoami", "/v1/whoami/", "/v1/whoami/.", "/v1/whoami%2f",
    "/V1/whoami", "/v1/WHOAMI", "/v1/Whoami", "/%76%31/whoami", "/v1/%77hoami", "/v1%2fwhoami", "/v1/whoami%00", "/v1/whoami%20",
    "/v1/whoami;x", "/v1/whoami%3bx", "/v1/workflows/../whoami", "/v1/workflows/%2e%2e/whoami", "/v1/workflows/abc/../../files",
    "/v1/workflows/abc%2f..%2f..%2ffiles", "/v1/workflows/abc%2e%2e/cancel", "/v1/workflows/..", "/v1/workflows/.",
    "/v1/workflows/a.b", "/v1/workflows/a%2fb", "/v1/workflows/a/b", "/v1/workflows/abc/cancel/", "/v1/workflows/abc/cancel/x",
    "/v1/workflows/abc/Cancel", "/v1/proposals/abc/decision/", "/v1/proposals/../workflows", "/v1/proposals//decision",
    "/v1/projects/", "/v1/me/", "/v1/me/../files", "/v1/auth/cli/token/", "/v1/auth/cli/tok%65n", "/v1/auth/cli/../../files",
    "/v1/auth/slack/start/", "/v1/auth/slack/../../files", "/v1/connections/trello/lists/", "/v1/connections//dropbox",
    "/agent//v1/agent/runs", "/agent/v1/agent/runs/", "/agent/v1/agent/runs/../health", "/agent/v1/agent/runs/%2e%2e/health",
    "/agent/v1/agent/runs/x/../../metrics", "/agent/v1/agent/runs/x%2f..%2f..%2fmetrics", "/agent/v1/agent/runs/a.b",
    "/agent/v1/agent/runs/x/cancel/", "/agent/v1/agent/runs/x/messages/extra", "/agent/%76%31/agent/runs", "/Agent/v1/agent/runs",
    "/agent/v1/agent/runs/..%2fhealth", "/agent/health", "/agent/../files", "/agent/%2e%2e/files", "/agent//health",
    "/agent/v1/agent/runs%00", "/agent/v1/agent/runs;x", "/v1/agent/runs",
]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("target", SIGNED_IN_VARIANTS)
def test_an_odd_spelling_of_an_application_route_is_asked_for_the_gateway_login(both, name, target):
    for method in ("GET", "POST"):
        for extra in ({}, {"Authorization": TOKEN}, {"Cookie": SESSION, "X-CSRF-Token": "t"}):
            both.forget()
            reply = both.send(name, method, target, headers=extra)
            forwarded = both.upstream.requests + both.agent.requests
            if forwarded:
                # Only a route that is exactly listed (and spelled plainly) may reach the application without the login.
                pytest.fail(f"{method} {target} reached the application without a login: {forwarded[0].target} ({reply.status})")
            assert reply.status in (400, 401, 404)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("target", SIGNED_IN_VARIANTS)
def test_with_the_gateway_login_an_odd_spelling_is_forwarded_without_it(both, name, target):
    both.send(name, "GET", target, headers=both.login())

    for seen in both.upstream.requests + both.agent.requests:
        assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
def test_a_query_string_cannot_turn_a_protected_route_into_an_open_one(both, name):
    for target in ("/files?/v1/whoami", "/health/provider?x=/v1/me", "/metrics?/agent/v1/agent/runs",
                   "/agent/health?/agent/v1/agent/runs", "/files?x=%0d%0aGET:/v1/me"):
        assert both.send(name, "GET", target).status == 401, target
    assert both.upstream.requests == [] and both.agent.requests == []


@pytest.mark.parametrize("name", NAMES)
def test_a_signed_in_route_reaches_the_application_exactly_as_written(both, name):
    # The API judges a request by its own path, so the path it gets must be the one the gateway checked.
    for target in ("/v1/workflows?x=1", "/v1/workflows/wf_abc-1?x=%2e%2e", "/v1/whoami?a=/../files"):
        both.forget()
        both.send(name, "GET" if "whoami" in target or "wf_" in target else "POST", target)
        (seen,) = both.upstream.requests
        assert seen.target == target


# --- the config text itself ----------------------------------------------------


@pytest.mark.parametrize("path", [MAIN, DOMAIN_FILE])
def test_authorization_is_set_from_the_gateways_variable_in_every_location(path):
    text = path.read_text()
    lines = [line.strip() for line in text.splitlines() if "proxy_set_header Authorization" in line]

    assert lines == ["proxy_set_header Authorization $docstore_forward_authorization;"] * 2
    assert "proxy_set_header Authorization $http_authorization" not in text
    assert "proxy_pass_request_headers off" not in text


@pytest.mark.parametrize("path", [MAIN, DOMAIN_FILE])
def test_the_protocol_header_is_set_from_the_connection_in_every_location(path):
    text = path.read_text()
    assert text.count("proxy_set_header X-Forwarded-Proto $scheme;") == 2
    assert not re.search(r"proxy_set_header X-Forwarded-Proto \$http_", text)


def test_there_is_one_authentication_map_and_the_opt_in_file_is_gone():
    text = MAIN.read_text()
    assert len(re.findall(r'^map "\$request_method:\$request_uri" \$docstore_auth_realm \{', text, flags=re.MULTILINE)) == 1
    assert not (MAIN.parent / "slack-auth-map.conf").exists()


# --- the terminal client's Trello list picker (GET /v1/connections/trello/lists) -----------------------------------------

LISTS = "/v1/connections/trello/lists"


@pytest.mark.parametrize("name", NAMES)
def test_the_trello_list_picker_receives_a_valid_bearer_token_unchanged(both, name):
    for target in (LISTS, LISTS + "?filter=open"):
        both.forget()
        reply = both.send(name, "GET", target, headers={"Authorization": TOKEN})

        assert reply.status == 200
        (seen,) = both.upstream.requests
        assert authorization_seen(seen) == [TOKEN] and seen.target == target


@pytest.mark.parametrize("name", NAMES)
def test_the_trello_list_picker_still_takes_the_session_cookie_and_never_the_gateway_login(both, name):
    both.send(name, "GET", LISTS, headers={"Cookie": SESSION})
    both.send(name, "GET", LISTS, headers=both.login())

    cookie_request, login_request = both.upstream.requests
    assert ("cookie", SESSION) in cookie_request.raw and authorization_seen(cookie_request) == []
    assert authorization_seen(login_request) == [] and both.password not in str(login_request.raw)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", BAD_TOKENS)
def test_a_malformed_or_foreign_credential_is_dropped_on_the_trello_list_picker_too(both, name, value):
    both.send(name, "GET", LISTS, headers={"Authorization": value})

    for seen in both.upstream.requests:
        assert authorization_seen(seen) == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def test_only_get_reaches_the_trello_list_picker_without_the_gateway_login(both, name, method):
    reply = both.send(name, method, LISTS, headers={"Authorization": TOKEN})

    assert reply.status == 401 and reply.headers["www-authenticate"] == gw.REALM
    assert both.upstream.requests == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("target", [
    LISTS + "/", "/" + LISTS, "//v1/connections/trello/lists", "/v1/connections/trello/lists%2f", "/v1/connections/%74rello/lists",
    "/v1/connections/trello/../trello/lists", "/v1/connections/trello/lists/../lists", "/V1/connections/trello/lists",
    "/v1/connections/trello/list", "/v1/connections/trello/lists.json", "/v1/connections/trello/lists;x", "/v1/connections/dropbox/lists",
    "/v1/connections/trello/lists%00",
])
def test_an_odd_spelling_of_the_trello_list_picker_is_asked_for_the_gateway_login(both, name, target):
    for extra in ({"Authorization": TOKEN}, {"Cookie": SESSION}, {}):
        both.forget()
        reply = both.send(name, "GET", target, headers=extra)
        assert both.upstream.requests == [], (target, extra)
        assert reply.status in (400, 401, 404)
