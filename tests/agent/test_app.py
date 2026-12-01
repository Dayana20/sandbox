"""The agent service's HTTP routes, with a fake execution API and a scripted model."""

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from services.agent.app import create_app  # noqa: E402
from services.agent.config import AgentSettings  # noqa: E402
from services.agent.model import FakeModel, ModelTurn, ToolCall  # noqa: E402
from services.agent.store import InMemoryRunStore  # noqa: E402
from tests.agent.fakes import FakeApi  # noqa: E402

SETTINGS = AgentSettings(
    execution_api_url="http://api.invalid", model_provider="fake", model_name=None,
    anthropic_api_key=None, openai_api_key=None, max_steps=6, max_seconds=60,
    max_total_tokens=30000, request_timeout_seconds=5,
)


def users(credential) -> FakeApi:
    # "Bearer dev:<name>" -> that user, like the API's dev sign-in.
    return FakeApi(user=credential.authorization.removeprefix("Bearer dev:"))


def client(script=None):
    def model_factory():
        return FakeModel(script or [
            ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})]),
            ModelTurn(text="Notes are missing."),
        ])

    app = create_app(SETTINGS, store=InMemoryRunStore(), api_factory=users, model_factory=model_factory)
    return TestClient(app)


ALICE = {"Authorization": "Bearer dev:alice"}
BOB = {"Authorization": "Bearer dev:bob"}


def test_health_needs_nothing():
    assert client().get("/health").json() == {"status": "ok"}


def test_a_run_needs_sign_in():
    response = client().post("/v1/agent/runs", json={"message": "hi"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_create_and_read_a_run():
    http = client()

    created = http.post("/v1/agent/runs", json={"message": "What is missing for Atlas?"}, headers=ALICE)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "completed"
    assert body["answer"] == "Notes are missing."
    assert body["steps"][0]["tool"] == "review_readiness"

    again = http.get(f"/v1/agent/runs/{body['run_id']}", headers=ALICE)
    assert again.status_code == 200
    assert again.json()["run_id"] == body["run_id"]


def test_another_users_run_is_404():
    http = client()
    run_id = http.post("/v1/agent/runs", json={"message": "hi"}, headers=ALICE).json()["run_id"]

    response = http.get(f"/v1/agent/runs/{run_id}", headers=BOB)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_retry_with_the_same_client_request_id_returns_200_and_the_same_run():
    http = client()
    body = {"message": "hi", "client_request_id": "cli-123"}

    first = http.post("/v1/agent/runs", json=body, headers=ALICE)
    second = http.post("/v1/agent/runs", json=body, headers=ALICE)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["run_id"] == second.json()["run_id"]


@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": "hi", "user_id": "bob"}])
def test_bad_bodies_are_400(body):
    response = client().post("/v1/agent/runs", json=body, headers=ALICE)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_follow_up_on_a_finished_run_is_409():
    http = client()
    run_id = http.post("/v1/agent/runs", json={"message": "hi"}, headers=ALICE).json()["run_id"]

    response = http.post(f"/v1/agent/runs/{run_id}/messages", json={"message": "more"}, headers=ALICE)

    assert response.status_code == 409
