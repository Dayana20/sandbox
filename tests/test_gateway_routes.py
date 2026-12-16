"""Every route the application serves is classified, and the gateway's exemptions are real.

The routes come from the application as a production start builds it
(`ENV=production`, `AUTH_MODE=session`, production Slack sign-in and all three
provider flags), because the Slack, CLI and provider routes are mounted only
then. A walk of the default app would not see them, and a route nobody
classified would pass unnoticed.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.responses import RedirectResponse

from app.main import create_app
from services.agent.app import create_app as create_agent_app
from services.agent.config import AgentSettings
from services.agent.model import FakeModel, ModelTurn
from services.agent.store import InMemoryRunStore
from tests.agent.fakes import FakeApi
from tests.gateway_routes import (
    AGENT_APP_AUTH_ROUTES,
    AGENT_BEARER_ROUTES,
    AGENT_PROTECTED_ROUTES,
    ALL_APP_AUTH_ROUTES,
    APP_AUTH_ROUTES,
    BEARER_ROUTES,
    GATEWAY_BLOCKED_ROUTES,
    PROTECTED_ROUTES,
    PUBLIC_ROUTES,
    concrete,
)
from tests.production_app import LAB_ORIGIN, apply_production_settings


def walk(app) -> set[tuple[str, str]]:
    """Every (method, path) the app serves, including routes hidden from /docs."""
    found: set[tuple[str, str]] = set()

    def visit(route) -> None:
        # include_router() wraps each router; look inside it.
        inner = getattr(route, "original_router", None)
        if inner is not None:
            for child in inner.routes:
                visit(child)
            return
        for method in getattr(route, "methods", None) or ():
            if method != "HEAD":
                found.add((method, route.path))

    for route in app.routes:
        visit(route)
    return found


@pytest.fixture(scope="module")
def production(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        config = apply_production_settings(patch, tmp_path_factory.mktemp("routes"), origin=LAB_ORIGIN)
        # Every route the app can mount, the Milestone 1 ones included (they need LEGACY_SHARED_ROUTES=1).
        patch.setattr("app.core.config.settings.legacy_shared_routes", True)
        yield create_app(), config


@pytest.fixture(scope="module")
def agent_app():
    settings = AgentSettings(
        execution_api_url="http://api.invalid", model_provider="fake", model_name=None, anthropic_api_key=None,
        openai_api_key=None, max_steps=6, max_seconds=60, max_total_tokens=30000, request_timeout_seconds=5,
    )
    return create_agent_app(settings, store=InMemoryRunStore(), api_factory=lambda authorization: FakeApi(user="x"),
                            model_factory=lambda: FakeModel([ModelTurn(text="ok")]))


def test_the_walk_finds_the_routes_we_know_exist(production):
    # Guards the helper: if FastAPI changes how routers are stored, this fails
    # instead of the checks below passing on an empty set.
    routes = walk(production[0])

    assert ("POST", "/workflows/meeting") in routes
    assert ("GET", "/health/storage") in routes
    assert ("GET", "/docs") in routes
    assert ("GET", "/v1/auth/slack/callback") in routes
    assert ("POST", "/v1/auth/cli/token") in routes
    assert ("POST", "/v1/connections/calendar/start") in routes
    assert len(routes) >= 40


def test_every_route_is_classified(production):
    unclassified = walk(production[0]) - PUBLIC_ROUTES - APP_AUTH_ROUTES - PROTECTED_ROUTES - GATEWAY_BLOCKED_ROUTES

    assert not unclassified, (
        f"Add {sorted(unclassified)} to PUBLIC_ROUTES, APP_AUTH_ROUTES or PROTECTED_ROUTES in "
        "tests/gateway_routes.py, and to the map in infra/nginx/document-storage.conf if it is not "
        "protected. Nginx asks for its login on any route its map does not name, so protected is the safe default."
    )


def test_every_agent_route_is_classified(agent_app):
    prefixed = {(method, "/agent" + path) for method, path in walk(agent_app)}
    unclassified = prefixed - AGENT_APP_AUTH_ROUTES - AGENT_PROTECTED_ROUTES

    assert not unclassified, f"Add {sorted(unclassified)} to tests/gateway_routes.py"


def test_the_lists_only_name_routes_that_exist(production, agent_app):
    stale = (PUBLIC_ROUTES | APP_AUTH_ROUTES | PROTECTED_ROUTES | GATEWAY_BLOCKED_ROUTES) - walk(production[0])
    assert not stale, f"Remove routes the app no longer serves: {sorted(stale)}"

    agent_served = {(method, "/agent" + path) for method, path in walk(agent_app)}
    stale_agent = (AGENT_APP_AUTH_ROUTES | AGENT_PROTECTED_ROUTES) - agent_served
    assert not stale_agent, f"Remove agent routes the agent no longer serves: {sorted(stale_agent)}"


def test_no_route_has_two_classes():
    classes = [PUBLIC_ROUTES, APP_AUTH_ROUTES, PROTECTED_ROUTES, AGENT_APP_AUTH_ROUTES, AGENT_PROTECTED_ROUTES,
               GATEWAY_BLOCKED_ROUTES]
    for index, first in enumerate(classes):
        for second in classes[index + 1:]:
            assert first.isdisjoint(second)


def test_bearer_routes_are_a_subset_of_the_application_signed_in_routes():
    assert BEARER_ROUTES <= APP_AUTH_ROUTES
    assert AGENT_BEARER_ROUTES <= AGENT_APP_AUTH_ROUTES


def test_only_read_only_liveness_and_documentation_routes_are_public():
    assert {method for method, _ in PUBLIC_ROUTES} == {"GET"}
    assert {path for _, path in PUBLIC_ROUTES} == {"/", "/health", "/docs", "/openapi.json"}


def test_nothing_that_calls_a_provider_or_reads_files_skips_the_gateway_login():
    gateway_only = {"/files", "/files/metadata", "/files/download", "/health/provider", "/health/storage",
                    "/workflows/meeting", "/metrics", "/health/ready", "/redoc"}

    assert {path for _, path in PUBLIC_ROUTES | ALL_APP_AUTH_ROUTES}.isdisjoint(gateway_only)
    assert gateway_only <= {path for _, path in PROTECTED_ROUTES}


def test_the_bearer_routes_are_routes_whose_handler_accepts_a_bearer_token(production):
    # app/auth/deps.get_api_user is the dependency that accepts `Authorization: Bearer sfcli_...`. A route that only
    # reads the session cookie gains nothing from a forwarded header, and forwarding it widens the surface.
    accepts: set[tuple[str, str]] = set()

    def visit(route) -> None:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            for child in inner.routes:
                visit(child)
            return
        dependant = getattr(route, "dependant", None)
        names = {getattr(dependency.call, "__name__", "") for dependency in dependant.dependencies} if dependant else set()
        if "get_api_user" in names:
            for method in route.methods - {"HEAD"}:
                accepts.add((method, route.path))

    for route in production[0].routes:
        visit(route)

    assert BEARER_ROUTES <= accepts, f"forwarded to a route that ignores it: {sorted(BEARER_ROUTES - accepts)}"


# --- the exemptions are real: the application refuses an anonymous caller ----


def test_every_route_the_gateway_exempts_refuses_an_anonymous_caller(production, monkeypatch):
    app, config = production

    async def authorize(request, redirect_uri, state):
        return RedirectResponse("https://slack.invalid/authorize?state=" + state)

    # The one route that is meant to answer an anonymous caller: it sends them to Slack. Stubbed so the test makes
    # no network call.
    monkeypatch.setattr(app.state.slack_oauth, "authorize_redirect", authorize)
    answered = {}
    with TestClient(app, base_url=config.origin, follow_redirects=False) as client:
        for method, path in sorted(APP_AUTH_ROUTES):
            reply = client.request(method, concrete(path), content=b"" if method == "POST" else None)
            answered[(method, path)] = reply.status_code
            if (method, path) == ("GET", "/v1/connections"):
                # The Connect page sends a signed-out browser to sign in, and nothing else.
                assert reply.headers["location"] == "/v1/auth/slack/start"
                assert reply.content == b""

    assert answered.pop(("GET", "/v1/auth/slack/start")) in (302, 307)
    assert answered.pop(("GET", "/v1/connections")) == 303
    # 401: no usable credential. 400: a sign-in or token request without its required parts. Never a 2xx.
    assert set(answered.values()) <= {400, 401}, answered
    assert {key for key, status in answered.items() if status == 400} <= {
        ("GET", "/v1/auth/slack/callback"), ("GET", "/v1/auth/cli/authorize"),
        ("POST", "/v1/auth/cli/token"), ("POST", "/v1/auth/cli/revoke"),
    }, answered


@pytest.mark.parametrize(("method", "path"), sorted(BEARER_ROUTES))
def test_a_bearer_route_refuses_a_made_up_token(production, method, path):
    app, config = production
    with TestClient(app, base_url=config.origin, follow_redirects=False) as client:
        reply = client.request(method, concrete(path), headers={"Authorization": "Bearer sfcli_" + "A" * 43},
                               content=b"" if method == "POST" else None)

    assert reply.status_code == 401
