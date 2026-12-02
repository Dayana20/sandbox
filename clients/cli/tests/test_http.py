import httpx
import pytest

from documentagent.errors import ApiError
from documentagent.http import HttpService

from conftest import Routes, error, respond


def service(routes: Routes, token: str | None = None) -> HttpService:
    return HttpService("http://api.test", token=lambda: token, transport=httpx.MockTransport(routes))


def test_json_body_is_returned() -> None:
    routes = Routes()
    routes.on("GET", "/health", lambda r: respond(200, {"status": "ok"}))
    assert service(routes).request("GET", "/health") == {"status": "ok"}


def test_error_envelope_becomes_api_error_with_request_id() -> None:
    routes = Routes()
    routes.on("POST", "/workflows/meeting", lambda r: error(503, "provider_unavailable", "Calendar is down"))

    with pytest.raises(ApiError) as caught:
        service(routes).request("POST", "/workflows/meeting", json={})

    assert (caught.value.status, caught.value.code, caught.value.message, caught.value.request_id) == (
        503, "provider_unavailable", "Calendar is down", "req-123")


def test_unknown_route_is_missing_endpoint_but_real_404_stays_not_found() -> None:
    routes = Routes()
    routes.on("GET", "/v1/workflows/wf_1", lambda r: error(404, "not_found", "No workflow wf_1"))

    with pytest.raises(ApiError) as missing:
        service(routes).request("GET", "/v1/agent/runs/x")
    with pytest.raises(ApiError) as real:
        service(routes).request("GET", "/v1/workflows/wf_1")

    assert missing.value.code == "endpoint_missing"
    assert real.value.code == "not_found"


def test_bare_401_is_unauthenticated_and_other_bare_errors_are_bad_response() -> None:
    routes = Routes()
    routes.on("GET", "/a", lambda r: httpx.Response(401))
    routes.on("GET", "/b", lambda r: httpx.Response(502, text="<html>bad gateway</html>"))

    with pytest.raises(ApiError) as unauth:
        service(routes).request("GET", "/a")
    with pytest.raises(ApiError) as bad:
        service(routes).request("GET", "/b")

    assert unauth.value.code == "unauthenticated"
    assert (bad.value.code, bad.value.status) == ("bad_response", 502)


def test_204_returns_none() -> None:
    routes = Routes()
    routes.on("DELETE", "/v1/connections/storage", lambda r: httpx.Response(204))
    assert service(routes).request("DELETE", "/v1/connections/storage") is None


@pytest.mark.parametrize(
    ("exc", "code"),
    [(httpx.ConnectError, "connection_failed"), (httpx.ReadTimeout, "timeout")],
)
def test_network_failures(exc: type[httpx.TransportError], code: str) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise exc("nope", request=request)

    http = HttpService("http://api.test", transport=httpx.MockTransport(broken))
    with pytest.raises(ApiError) as caught:
        http.request("GET", "/health")
    assert caught.value.code == code


def test_token_is_sent_only_when_signed_in() -> None:
    routes = Routes()
    routes.on("GET", "/health", lambda r: respond(200, {}))

    service(routes, token="abc").request("GET", "/health")
    service(routes, token=None).request("GET", "/health")

    assert routes.requests[0].headers["Authorization"] == "Bearer abc"
    assert "Authorization" not in routes.requests[1].headers
