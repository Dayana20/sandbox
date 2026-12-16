"""The agent's stop switch, admission limit, request ids and /metrics, over HTTP."""

import threading

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from services.agent.app import create_app  # noqa: E402
from services.agent.config import AgentSettings  # noqa: E402
from services.agent.model import FakeModel, ModelTurn, ToolCall  # noqa: E402
from services.agent.store import InMemoryRunStore  # noqa: E402
from tests.agent.fakes import FakeApi  # noqa: E402

ALICE = {"Authorization": "Bearer dev:alice"}


def settings(limit=4):
    return AgentSettings(
        execution_api_url="http://api.invalid", model_provider="fake", model_name=None,
        anthropic_api_key=None, openai_api_key=None, max_steps=6, max_seconds=60,
        max_total_tokens=30000, request_timeout_seconds=5, max_concurrent_runs=limit,
    )


def script():
    return FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})]),
        ModelTurn(text="Notes are missing."),
    ])


def make(limit=4, model_factory=script, apis=None):
    apis = apis if apis is not None else []

    def api_factory(authorization):
        api = FakeApi(user=authorization.removeprefix("Bearer dev:"))
        apis.append(api)
        return api

    return TestClient(create_app(settings(limit), store=InMemoryRunStore(), api_factory=api_factory,
                                 model_factory=model_factory))


def test_the_stop_switch_refuses_new_runs_and_keeps_reads(tmp_path, monkeypatch):
    flag = tmp_path / "agent.paused"
    monkeypatch.setenv("AGENT_PAUSE_FILE", str(flag))
    apis: list[FakeApi] = []
    http = make(apis=apis)
    run_id = http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers=ALICE).json()["run_id"]
    calls_before = sum(len(a.calls) for a in apis)

    flag.touch()
    refused = http.post("/v1/agent/runs", json={"message": "Atlas again?"}, headers=ALICE)

    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "agent_paused"
    # Nothing reached the execution API or the model.
    assert sum(len(a.calls) for a in apis) == calls_before
    assert http.post(f"/v1/agent/runs/{run_id}/messages", json={"message": "x"}, headers=ALICE).status_code == 503
    assert http.get(f"/v1/agent/runs/{run_id}", headers=ALICE).status_code == 200
    assert 'docstore_agent_paused{service="agent"} 1' in http.get("/metrics").text

    flag.unlink()
    assert http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers=ALICE).status_code == 201


def test_requests_over_the_limit_get_429_and_recover():
    entered, release = threading.Event(), threading.Event()

    def slow_model():
        def wait(messages):
            entered.set()
            release.wait(timeout=10)
            return ModelTurn(text="done")
        return FakeModel([wait])

    http = make(limit=1, model_factory=slow_model)
    results = {}

    def first():
        results["first"] = http.post("/v1/agent/runs", json={"message": "one"}, headers=ALICE)

    thread = threading.Thread(target=first)
    thread.start()
    assert entered.wait(timeout=10)

    second = http.post("/v1/agent/runs", json={"message": "two", "client_request_id": "retry-me"}, headers=ALICE)
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "overloaded"
    assert second.headers["Retry-After"] == "5"

    release.set()
    thread.join(timeout=10)
    assert results["first"].status_code == 201
    # The refused request did no work, so retrying it with the same id now runs it once.
    retried = http.post("/v1/agent/runs", json={"message": "two", "client_request_id": "retry-me"}, headers=ALICE)
    assert retried.status_code == 201


def test_the_request_id_is_echoed_and_unsafe_ones_replaced():
    http = make()
    assert http.get("/health", headers={"X-Request-ID": "cli-42"}).headers["X-Request-ID"] == "cli-42"
    replaced = http.get("/health", headers={"X-Request-ID": "/notes/secret.md"}).headers["X-Request-ID"]
    assert replaced != "/notes/secret.md"


def test_metrics_show_runs_and_limit():
    http = make(limit=3)
    http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers=ALICE)

    text = http.get("/metrics").text

    assert 'docstore_agent_concurrency_limit{service="agent"} 3' in text
    assert "docstore_agent_runs_started_total" in text
    assert "docstore_build_info" in text
    assert "alice" not in text


def test_a_user_cancels_a_working_run_by_its_client_request_id():
    entered, release = threading.Event(), threading.Event()
    apis: list[FakeApi] = []

    def blocking_model():
        def first(messages):
            return ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})])

        def wait(messages):
            entered.set()
            release.wait(timeout=10)
            return ModelTurn(tool_calls=[ToolCall("c2", "review_readiness", {"project_key": "ZEUS"})])
        return FakeModel([first, wait, ModelTurn(text="never")])

    http = make(model_factory=blocking_model, apis=apis)
    results = {}

    def run():
        results["run"] = http.post("/v1/agent/runs", json={"message": "Atlas then Zeus", "client_request_id": "job-7"},
                                   headers=ALICE)

    thread = threading.Thread(target=run)
    thread.start()
    assert entered.wait(timeout=10)

    # Another user cannot cancel it.
    assert http.post("/v1/agent/runs/cancel", json={"client_request_id": "job-7"},
                     headers={"Authorization": "Bearer dev:bob"}).status_code == 404
    accepted = http.post("/v1/agent/runs/cancel", json={"client_request_id": "job-7"}, headers=ALICE)
    assert accepted.status_code == 200
    assert accepted.json()["cancel_requested"] is True

    release.set()
    thread.join(timeout=10)
    body = results["run"].json()
    assert body["status"] == "cancelled"
    started = [args["inputs"]["project_key"] for api in apis for name, args in api.calls if name == "start_workflow"]
    assert started == ["ATLAS"]
    assert "review_readiness (ok)" in body["answer"]

    # Cancelling again is harmless; a finished run is 409.
    assert http.post(f"/v1/agent/runs/{body['run_id']}/cancel", headers=ALICE).status_code == 200
    done = http.post("/v1/agent/runs", json={"message": "hi"}, headers=ALICE).json()
    assert http.post(f"/v1/agent/runs/{done['run_id']}/cancel", headers=ALICE).status_code == 409


def cookie_client():
    apis: list[FakeApi] = []

    def api_factory(authorization):
        api = FakeApi(user=authorization.removeprefix("Bearer dev:"))
        apis.append(api)
        return api

    def session_api_factory(credential):
        # The session cookie "sess-<name>" belongs to <name>.
        api = FakeApi(user=credential.session_cookie.removeprefix("sess-"))
        apis.append(api)
        return api

    http = TestClient(create_app(settings(), store=InMemoryRunStore(), api_factory=api_factory,
                                 session_api_factory=session_api_factory, model_factory=script))
    return http, apis


def test_a_browser_post_without_the_csrf_token_is_refused_before_any_work():
    http, apis = cookie_client()
    http.cookies.set("local_slack_session", "sess-alice")

    refused = http.post("/v1/agent/runs", json={"message": "Atlas?"})
    wrong = http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers={"X-CSRF-Token": "csrf-bob"})

    assert refused.status_code == wrong.status_code == 403
    assert refused.json()["error"]["code"] == "csrf_failed"
    assert not [name for api in apis for name, _ in api.calls if name != "csrf_token"]


def test_a_browser_post_with_the_token_runs_as_the_cookies_user():
    http, apis = cookie_client()
    http.cookies.set("local_slack_session", "sess-alice")

    created = http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers={"X-CSRF-Token": "csrf-alice"})
    assert created.status_code == 201
    run_id = created.json()["run_id"]

    # Reading needs no CSRF token; another user's cookie sees nothing.
    assert http.get(f"/v1/agent/runs/{run_id}").status_code == 200
    http.cookies.set("local_slack_session", "sess-bob")
    assert http.get(f"/v1/agent/runs/{run_id}").status_code == 404


def test_an_api_factory_that_takes_the_authorization_string_still_works():
    # Callers that pass their own api_factory (the CLI's test stack) give it
    # the Authorization string, as before the cookie support was added.
    received = []

    def api_factory(authorization):
        assert isinstance(authorization, str)
        received.append(authorization)
        return FakeApi(user="alice")

    http = TestClient(create_app(settings(), store=InMemoryRunStore(), api_factory=api_factory, model_factory=script))
    assert http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers=ALICE).status_code == 201
    assert received and received[0] == "Bearer dev:alice"


def test_a_retry_of_an_accepted_run_is_not_refused_when_the_agent_is_saturated(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow_model():
        def wait(messages):
            entered.set()
            release.wait(timeout=10)
            return ModelTurn(text="done")
        return FakeModel([wait])

    http = make(limit=1, model_factory=slow_model)
    results = {}
    thread = threading.Thread(target=lambda: results.update(first=http.post(
        "/v1/agent/runs", json={"message": "one", "client_request_id": "job-1"}, headers=ALICE)))
    thread.start()
    assert entered.wait(timeout=10)

    # The only slot is busy: a retry of job-1 gets its run back, a new request gets 429.
    retry = http.post("/v1/agent/runs", json={"message": "one", "client_request_id": "job-1"}, headers=ALICE)
    new = http.post("/v1/agent/runs", json={"message": "two", "client_request_id": "job-2"}, headers=ALICE)
    assert retry.status_code == 200 and retry.json()["status"] == "running"
    assert new.status_code == 429

    # While paused, the retry is still answered; new work is refused.
    flag = tmp_path / "agent.paused"
    monkeypatch.setenv("AGENT_PAUSE_FILE", str(flag))
    flag.touch()
    assert http.post("/v1/agent/runs", json={"message": "one", "client_request_id": "job-1"},
                     headers=ALICE).status_code == 200
    flag.unlink()

    release.set()
    thread.join(timeout=10)
    assert results["first"].status_code == 201
    done = http.post("/v1/agent/runs", json={"message": "one", "client_request_id": "job-1"}, headers=ALICE)
    assert done.status_code == 200 and done.json()["status"] == "completed"


def test_a_database_outage_is_a_structured_503_not_a_500():
    from services.agent.store import StoreUnavailable

    class DownStore(InMemoryRunStore):
        def get(self, run_id, user_id):
            raise StoreUnavailable()

        def save(self, run):
            raise StoreUnavailable()

    http = TestClient(create_app(settings(), store=DownStore(),
                                 api_factory=lambda authorization: FakeApi(user="alice"), model_factory=script))

    for response in (http.post("/v1/agent/runs", json={"message": "Atlas?", "client_request_id": "r1"}, headers=ALICE),
                     http.post("/v1/agent/runs", json={"message": "Atlas?"}, headers=ALICE),
                     http.get("/v1/agent/runs/run_x", headers=ALICE)):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"


def test_startup_settles_a_run_left_running_by_a_crash():
    from datetime import datetime, timedelta, timezone

    from services.agent.service import run_id_for
    from services.agent.store import StoredRun

    store = InMemoryRunStore()
    run = StoredRun(id=run_id_for("alice", "job-1"), user_id="alice", status="running", stop_reason="", messages=[],
                    trace=[], proposal_id=None, workflow_ids=[], tool_calls=0, model="fake", prompt_version="",
                    tool_version="", input_tokens=0, output_tokens=0)
    store.save(run)
    store.runs[run.id].updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)

    http = TestClient(create_app(settings(), store=store,
                                 api_factory=lambda authorization: FakeApi(user="alice"), model_factory=script))

    assert store.runs[run.id].status == "interrupted"
    retry = http.post("/v1/agent/runs", json={"message": "again", "client_request_id": "job-1"}, headers=ALICE)
    assert retry.status_code == 200 and retry.json()["status"] == "interrupted"
