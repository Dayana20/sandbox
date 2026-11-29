from app.main import app
from tests.gateway_routes import PROTECTED_ROUTES, PUBLIC_ROUTES


def app_routes() -> set[tuple[str, str]]:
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


def test_the_walk_finds_the_routes_we_know_exist():
    # Guards the helper: if FastAPI changes how routers are stored, this fails
    # instead of the checks below passing on an empty set.
    routes = app_routes()

    assert ("POST", "/workflows/meeting") in routes
    assert ("GET", "/health/storage") in routes
    assert ("GET", "/docs") in routes
    assert len(routes) >= 15


def test_every_route_is_classified_as_public_or_protected():
    unclassified = app_routes() - PUBLIC_ROUTES - PROTECTED_ROUTES

    assert not unclassified, (
        f"Add {sorted(unclassified)} to PUBLIC_ROUTES or PROTECTED_ROUTES in "
        "tests/gateway_routes.py. Nginx asks for a login on any route that is "
        "not on its public list, so protected is the safe default."
    )


def test_the_lists_only_name_routes_that_exist():
    stale = (PUBLIC_ROUTES | PROTECTED_ROUTES) - app_routes()

    assert not stale, f"Remove routes the app no longer serves: {sorted(stale)}"


def test_no_route_is_both_public_and_protected():
    assert PUBLIC_ROUTES.isdisjoint(PROTECTED_ROUTES)


def test_only_read_only_liveness_and_documentation_routes_are_public():
    assert {method for method, _ in PUBLIC_ROUTES} == {"GET"}
    assert {path for _, path in PUBLIC_ROUTES} == {"/", "/health", "/docs", "/openapi.json"}


def test_nothing_that_calls_a_provider_is_public():
    providers = {
        "/files",
        "/files/metadata",
        "/files/download",
        "/health/provider",
        "/health/storage",
        "/workflows/meeting",
    }

    assert {path for _, path in PUBLIC_ROUTES}.isdisjoint(providers)
