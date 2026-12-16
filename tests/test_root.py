import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.dependencies import get_document_storage
from app.integrations.calendar import get_calendar_service
from app.integrations.issue_tracker import get_issue_provider
from app.main import app


client = TestClient(app)


@pytest.fixture
def providers_must_not_be_used():
    """Any attempt to build storage, a calendar or an issue tracker fails the test."""
    used: list[str] = []

    def forbidden(name: str):
        def dependency():
            used.append(name)
            raise AssertionError(f"GET / must not use {name}")

        return dependency

    overrides = {
        get_document_storage: forbidden("storage"),
        get_calendar_service: forbidden("calendar"),
        get_issue_provider: forbidden("issue tracker"),
    }
    app.dependency_overrides.update(overrides)

    yield used

    for dependency in overrides:
        app.dependency_overrides.pop(dependency, None)


def test_root_says_the_service_is_running():
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "service": settings.app_name,
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
    }


def test_root_has_a_request_id_like_every_other_response():
    response = client.get("/")

    assert response.headers["X-Request-ID"]


def test_root_points_at_pages_that_exist():
    body = client.get("/").json()

    assert client.get(body["docs"]).status_code == 200
    assert client.get(body["health"]).status_code == 200


def test_root_is_in_the_openapi_contract():
    operation = app.openapi()["paths"]["/"]["get"]

    assert operation["responses"]["200"]
    assert "422" not in operation["responses"]


def test_root_uses_no_provider(providers_must_not_be_used):
    response = client.get("/")

    assert response.status_code == 200
    assert providers_must_not_be_used == []


def test_root_works_when_every_provider_is_unconfigured(monkeypatch, providers_must_not_be_used):
    # The workflow would answer 503 provider_not_configured in this state.
    monkeypatch.setattr(settings, "dropbox_refresh_token", None)
    monkeypatch.setattr(settings, "dropbox_access_token", None)
    monkeypatch.setattr(settings, "calendar_impl", "team5")
    monkeypatch.setattr(settings, "team5_token_file", None)
    monkeypatch.setattr(settings, "tracker_impl", "team4")
    monkeypatch.setattr(settings, "trello_api_key", None)

    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert providers_must_not_be_used == []


def test_root_does_not_disclose_settings(monkeypatch):
    secrets = {
        "dropbox_refresh_token": "refresh-token-value",
        "dropbox_app_secret": "app-secret-value",
        "trello_token": "trello-token-value",
        "team5_token_file": "/app/secrets/token-file-value.json",
        "redis_url": "redis://user:redis-password-value@cache:6379/0",
    }
    for name, value in secrets.items():
        monkeypatch.setattr(settings, name, value)

    response = client.get("/")

    assert set(response.json()) == {"service", "status", "docs", "health"}
    for value in secrets.values():
        assert value not in response.text


def test_root_does_not_change_the_health_endpoints():
    assert client.get("/health").json() == {"status": "ok"}
    # /health/provider is still a documented route (its behavior is in test_check_health.py)
    assert "/health/provider" in app.openapi()["paths"]


def test_other_methods_on_root_use_the_shared_error_body():
    response = client.post("/")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_a_browser_is_sent_to_the_connect_page_when_the_product_serves_it(monkeypatch):
    monkeypatch.setattr(app.state, "connections_page", True, raising=False)

    browser = client.get("/", headers={"Accept": "text/html,*/*"}, follow_redirects=False)
    api_client = client.get("/", headers={"Accept": "application/json"})

    assert browser.status_code == 303 and browser.headers["location"] == "/v1/connections"
    assert api_client.json()["status"] == "ok"


def test_a_browser_gets_the_json_where_there_is_no_connect_page(monkeypatch):
    monkeypatch.setattr(app.state, "connections_page", False, raising=False)

    response = client.get("/", headers={"Accept": "text/html"})

    assert response.status_code == 200 and response.json()["status"] == "ok"
