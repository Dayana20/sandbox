"""The Milestone 1 routes on the shared provider accounts are not mounted with production sign-in.

/files and POST /workflows/meeting read, write and delete in the shared Dropbox, Calendar and Trello accounts with
no user and no approval; the gateway's Basic login was their only protection. Every container on the API's networks
reaches the API without the gateway: the agent is on `default`, `backend` and `agent-api` with it
(compose.production.yaml). So with production sign-in these routes exist only when LEGACY_SHARED_ROUTES=1, and a
request from the agent's address, or from anywhere else, finds nothing there.
"""

import json
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

from app.dependencies import get_document_storage
from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService, get_calendar_service
from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider, get_issue_provider
from app.main import create_app
from services.agent.api_client import HttpExecutionApi
from tests.fakes import FakeDocumentStorage
from tests.production_app import apply_production_settings

AGENT = "10.254.254.3"
MEETING = {"title": "Review", "start": "2026-12-20T15:00:00-05:00", "end": "2026-12-20T15:30:00-05:00"}
LEGACY = [
    ("GET", "/files", {"params": {"path": "/projects"}}),
    ("GET", "/files/metadata", {"params": {"path": "/projects/ATLAS/notes/standup.md"}}),
    ("GET", "/files/download", {"params": {"path": "/projects/ATLAS/notes/standup.md"}}),
    ("POST", "/files", {"files": {"file": ("x.md", b"x")}, "data": {"path": "/projects/ATLAS/notes/x.md"}}),
    ("PUT", "/files", {"files": {"file": ("x.md", b"x")}, "data": {"path": "/projects/ATLAS/notes/standup.md"}}),
    ("PATCH", "/files", {"json": {"path": "/projects/ATLAS/notes/standup.md", "new_path": "/moved.md"}}),
    ("DELETE", "/files", {"params": {"path": "/projects/ATLAS/notes/standup.md"}}),
    ("POST", "/workflows/meeting", {"json": MEETING}),
]


class Providers:
    def __init__(self) -> None:
        self.storage = FakeDocumentStorage()
        self.storage.upload("/projects/ATLAS/notes/standup.md", b"Login bug blocks the release.")
        self.calendar = InMemoryCalendarService(None)
        self.issues = InMemoryIssueProvider(None)

    def install(self, app) -> None:
        app.dependency_overrides[get_document_storage] = lambda: self.storage
        app.dependency_overrides[get_calendar_service] = lambda: _MappedCalendarService(self.calendar)
        app.dependency_overrides[get_issue_provider] = lambda: _MappedIssueProvider(self.issues)


def production_app(monkeypatch, tmp_path: Path, *, legacy: bool):
    apply_production_settings(monkeypatch, tmp_path)
    monkeypatch.setattr("app.core.config.settings.legacy_shared_routes", legacy)
    providers = Providers()
    app = create_app()
    providers.install(app)
    return TestClient(app, client=(AGENT, 50000), raise_server_exceptions=False), providers


@pytest.mark.parametrize("method, path, kwargs", LEGACY, ids=[f"{m} {p}" for m, p, _ in LEGACY])
def test_with_production_sign_in_the_agents_address_finds_no_legacy_route(monkeypatch, tmp_path, method, path, kwargs):
    client, providers = production_app(monkeypatch, tmp_path, legacy=False)

    response = client.request(method, path, **kwargs)

    assert response.status_code == 404
    assert set(providers.storage.files) == {"/projects/ATLAS/notes/standup.md"}
    assert providers.calendar.events == {} and providers.issues.issues == {}


def test_without_the_change_the_agents_address_could_read_write_and_delete_without_a_user(monkeypatch, tmp_path):
    # The behaviour this file removes, kept as a control: the opt-in brings the routes back, and with them
    # unauthenticated access to the shared accounts.
    client, providers = production_app(monkeypatch, tmp_path, legacy=True)

    assert client.get("/files/download", params={"path": "/projects/ATLAS/notes/standup.md"}).status_code == 200
    assert client.post("/workflows/meeting", json=MEETING).status_code == 201
    assert client.delete("/files", params={"path": "/projects/ATLAS/notes/standup.md"}).status_code == 204
    assert len(providers.calendar.events) == 1


def test_the_user_scoped_routes_the_agent_uses_are_still_there(monkeypatch, tmp_path):
    client, _ = production_app(monkeypatch, tmp_path, legacy=False)
    served = {getattr(route, "path", "") for route in client.app.routes}

    for method, path in [("GET", "/v1/whoami"), ("GET", "/v1/projects"), ("POST", "/v1/workflows"),
                         ("GET", "/v1/workflows/wf_1"), ("GET", "/v1/proposals/pr_1"), ("GET", "/health/ready")]:
        assert client.request(method, path).status_code != 404, (method, path, served)


def test_development_keeps_the_legacy_routes(monkeypatch):
    monkeypatch.setattr("app.core.config.settings.production_slack_sign_in", False)
    monkeypatch.setattr("app.core.config.settings.legacy_shared_routes", False)
    app = create_app()
    storage = FakeDocumentStorage()
    app.dependency_overrides[get_document_storage] = lambda: storage

    assert TestClient(app).get("/files", params={"path": "/"}).status_code == 200


def test_the_production_agent_calls_only_user_scoped_routes():
    # Every call the agent's API client can make, with shared storage off as ENV=production sets it.
    api = HttpExecutionApi("http://execution-api:8000", "Bearer token", shared_storage=False)
    called: list[tuple[str, str]] = []

    def answer(method, url, **_):
        path = url.removeprefix("http://execution-api:8000")
        called.append((method, path))
        body = {"id": "u1", "projects": [], "lists": [], "csrf_token": "c"}
        return _response(body)

    api.session.request = answer  # type: ignore[method-assign]
    api.whoami()
    api.start_workflow("prepare_project_review", {"project_key": "ATLAS"}, "agent:run:1")
    api.get_workflow("wf_1")
    api.get_proposal("pr_1")
    api.list_projects()
    api.trello_lists()
    api.cancel_workflow("wf_1")
    api.csrf_token()

    assert {path for _, path in called} == {
        "/v1/whoami", "/v1/workflows", "/v1/workflows/wf_1", "/v1/proposals/pr_1", "/v1/projects",
        "/v1/connections/trello/lists", "/v1/workflows/wf_1/cancel", "/v1/me",
    }
    assert not any(path.startswith(("/files", "/workflows/")) for _, path in called)


def _response(body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(body).encode()
    return response


@pytest.mark.parametrize("legacy, expected", [(False, 404), (True, 400)])
def test_the_runbooks_internal_check_tells_an_absent_route_from_a_present_one(monkeypatch, tmp_path, legacy, expected):
    # The post-deployment check (docs/HW3-M2-FINAL-EXECUTION-RUNBOOK.md, 13.3) sends these two requests from the
    # agent's container. Neither reads or writes provider data even when the routes are present.
    client, providers = production_app(monkeypatch, tmp_path, legacy=legacy)

    for response in (client.get("/files/metadata"), client.post("/workflows/meeting", json={})):
        assert response.status_code == expected
        assert ("No such endpoint" in response.text) is (not legacy)
    assert set(providers.storage.files) == {"/projects/ATLAS/notes/standup.md"}
    assert providers.calendar.events == {} and providers.issues.issues == {}
