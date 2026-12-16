"""
    The agent's calls to the API pass the production origin check only for a
    request that reached the agent over HTTPS, and the project list comes from
    the signed-in user's own Dropbox (GET /v1/projects), never the shared one.
"""

import pytest

from services.agent.api_client import ApiError, HttpExecutionApi
from services.agent.auth import ForwardedOrigin, current_origin, origin_from


class Response:
    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body

    def json(self):
        return self.body


def recording(api, body, status=200):
    """Replace the HTTP session so each call is recorded and answered with body."""
    sent = []

    def request(method, url, timeout, headers, **kwargs):
        sent.append({"method": method, "url": url, "headers": dict(headers), **kwargs})
        return Response(status, body)

    api.session.request = request
    return sent


def test_only_an_https_request_is_passed_on():
    assert origin_from("https", "lab.example.org", "203.0.113.7") == ForwardedOrigin("lab.example.org", "203.0.113.7")
    assert origin_from("http", "lab.example.org", "203.0.113.7") is None
    assert origin_from("https", None, "203.0.113.7") is None
    assert origin_from("https", "", None) is None


def test_a_call_made_for_an_https_request_says_so():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    sent = recording(api, {"id": "alice"})
    token = current_origin.set(ForwardedOrigin("lab.example.org", "203.0.113.7"))
    try:
        api.whoami()
    finally:
        current_origin.reset(token)

    headers = sent[0]["headers"]
    assert headers["Host"] == "lab.example.org"
    assert headers["X-Forwarded-Proto"] == "https"
    assert headers["X-Forwarded-For"] == "203.0.113.7"


def test_a_call_made_for_a_plain_request_claims_nothing():
    api = HttpExecutionApi("http://127.0.0.1:8000", "Bearer dev:alice")
    sent = recording(api, {"id": "alice"})

    api.whoami()

    headers = sent[0]["headers"]
    assert "Host" not in headers and "X-Forwarded-Proto" not in headers and "X-Forwarded-For" not in headers


def test_projects_come_from_the_users_own_dropbox():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    sent = recording(api, {"projects": ["ZEUS", "ATLAS"]})

    assert api.list_projects() == ["ATLAS", "ZEUS"]
    assert sent[0]["method"] == "GET" and sent[0]["url"].endswith("/v1/projects")
    assert "params" not in sent[0]


def test_a_user_without_dropbox_gets_the_apis_error_not_the_shared_account():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    sent = recording(api, {"error": {"code": "provider_not_connected", "message": "Connect Dropbox first."}}, status=409)

    with pytest.raises(ApiError) as caught:
        api.list_projects()

    assert caught.value.code == "provider_not_connected"
    assert len(sent) == 1 and sent[0]["url"].endswith("/v1/projects")


def test_a_malformed_project_list_is_an_error():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    recording(api, {"projects": "ATLAS"})

    with pytest.raises(ApiError) as caught:
        api.list_projects()
    assert caught.value.code == "bad_response"


def test_local_stacks_still_list_the_shared_account():
    api = HttpExecutionApi("http://127.0.0.1:8000", "Bearer dev:alice", shared_storage=True)
    sent = recording(api, [{"name": "ATLAS", "type": "folder"}, {"name": "notes.md", "type": "file"}])

    assert api.list_projects() == ["ATLAS"]
    assert sent[0]["url"].endswith("/files") and sent[0]["params"] == {"path": "/projects"}


def test_production_settings_never_use_the_shared_account(monkeypatch):
    from services.agent.config import load_settings

    monkeypatch.setenv("ENV", "production")
    assert load_settings().shared_storage is False
    monkeypatch.setenv("ENV", "development")
    assert load_settings().shared_storage is True


@pytest.mark.parametrize("base_url, forwarded", [("https://lab.example.org", True), ("http://lab.example.org", False)])
def test_the_agent_passes_on_the_request_it_received(base_url, forwarded):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from services.agent.app import create_app
    from services.agent.config import AgentSettings
    from services.agent.model import FakeModel, ModelTurn
    from services.agent.store import InMemoryRunStore

    sent = []

    def api_factory(authorization):
        api = HttpExecutionApi("http://execution-api:8000", authorization)

        def request(method, url, timeout, headers, **kwargs):
            sent.append(dict(headers))
            return Response(200, {"id": "alice"})

        api.session.request = request
        return api

    settings = AgentSettings("http://execution-api:8000", "fake", None, None, None, 6, 60, 30000, 5)
    app = create_app(settings, store=InMemoryRunStore(), api_factory=api_factory,
                     model_factory=lambda: FakeModel([ModelTurn(text="hello")]))
    with TestClient(app, base_url=base_url) as client:
        reply = client.post("/v1/agent/runs", json={"message": "hi"}, headers={"Authorization": "Bearer sfcli_x"})

    assert reply.status_code == 201, reply.text
    assert sent, "the agent made no call to the API"
    for headers in sent:
        if forwarded:
            assert headers["Host"] == "lab.example.org" and headers["X-Forwarded-Proto"] == "https"
        else:
            assert "Host" not in headers and "X-Forwarded-Proto" not in headers
    assert current_origin.get() is None  # nothing left behind for the next request
