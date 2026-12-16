"""
    The agent's metrics and events, with a scripted model and a fake API.
    Each test reads counters before and after, since the registry is shared.
"""

import json
import logging
import threading

import pytest

from app.observability import catalog
from services.agent.admission import Admission, Overloaded
from services.agent.api_client import HttpExecutionApi
from services.agent.loop import RunLimits
from services.agent.model import FakeModel, ModelError, ModelTurn, ToolCall
from services.agent.service import start_run
from services.agent.store import InMemoryRunStore
from tests.agent.fakes import FakeApi

LIMITS = RunLimits()


def readiness_model(name="fake"):
    model = FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})],
                  input_tokens=1000, output_tokens=50),
        ModelTurn(text="Notes are missing.", input_tokens=2000, output_tokens=30),
    ])
    model.name = name
    return model


def test_a_run_is_counted_once_and_a_retry_is_not_counted_again():
    store, api = InMemoryRunStore(), FakeApi()
    started = catalog.AGENT_RUNS_STARTED.value(entrypoint="new")
    completed = catalog.AGENT_RUNS_FINISHED.value(outcome="completed", stop_reason="answered")
    duplicates = catalog.AGENT_DUPLICATES.value(entrypoint="new")
    timed = catalog.AGENT_RUN_DURATION.count(outcome="completed")

    start_run(store, api, readiness_model(), "What is missing for Atlas?", LIMITS, "cli-1")
    start_run(store, api, readiness_model(), "What is missing for Atlas?", LIMITS, "cli-1")

    assert catalog.AGENT_RUNS_STARTED.value(entrypoint="new") == started + 1
    assert catalog.AGENT_RUNS_FINISHED.value(outcome="completed", stop_reason="answered") == completed + 1
    assert catalog.AGENT_DUPLICATES.value(entrypoint="new") == duplicates + 1
    assert catalog.AGENT_RUN_DURATION.count(outcome="completed") == timed + 1


def test_model_calls_tokens_and_tools_are_counted():
    calls = catalog.LLM_CALLS.value(model="m-tokens", outcome="ok")
    tokens_in = catalog.LLM_TOKENS.value(model="m-tokens", direction="input")
    tool_ok = catalog.TOOL_CALLS.value(tool="review_readiness", outcome="ok")

    start_run(InMemoryRunStore(), FakeApi(), readiness_model("m-tokens"), "Atlas?", LIMITS)

    assert catalog.LLM_CALLS.value(model="m-tokens", outcome="ok") == calls + 2
    assert catalog.LLM_TOKENS.value(model="m-tokens", direction="input") == tokens_in + 3000
    assert catalog.TOOL_CALLS.value(tool="review_readiness", outcome="ok") == tool_ok + 1


def test_a_refused_tool_and_a_model_failure_are_counted_as_such():
    rejected = catalog.TOOL_CALLS.value(tool="unknown", outcome="rejected")
    errors = catalog.LLM_CALLS.value(model="m-broken", outcome="error")
    failed = catalog.AGENT_RUNS_FINISHED.value(outcome="failed", stop_reason="model_error")

    approve = FakeModel([ModelTurn(tool_calls=[ToolCall("c1", "approve_proposal", {"proposal_id": "pr_1"})]),
                         ModelTurn(text="I cannot approve.")])
    start_run(InMemoryRunStore(), FakeApi(), approve, "approve it", LIMITS)

    class Broken(FakeModel):
        name = "m-broken"

        def next_turn(self, system, messages, tools):
            raise ModelError("rate limited")

    start_run(InMemoryRunStore(), FakeApi(), Broken([]), "hi", LIMITS)

    assert catalog.TOOL_CALLS.value(tool="unknown", outcome="rejected") == rejected + 1
    assert catalog.LLM_CALLS.value(model="m-broken", outcome="error") == errors + 1
    assert catalog.AGENT_RUNS_FINISHED.value(outcome="failed", stop_reason="model_error") == failed + 1


def test_cost_is_unknown_without_a_price_and_estimated_with_one(monkeypatch):
    monkeypatch.delenv("AGENT_PRICE_INPUT_PER_MTOK", raising=False)
    monkeypatch.delenv("AGENT_PRICE_OUTPUT_PER_MTOK", raising=False)
    start_run(InMemoryRunStore(), FakeApi(), readiness_model("m-cost"), "Atlas?", LIMITS)
    assert catalog.LLM_PRICE_KNOWN.value(model="m-cost") == 0
    assert catalog.LLM_COST.value(model="m-cost") == 0

    # 3000 input tokens at $1/M and 80 output tokens at $5/M = $0.0034
    monkeypatch.setenv("AGENT_PRICE_INPUT_PER_MTOK", "1")
    monkeypatch.setenv("AGENT_PRICE_OUTPUT_PER_MTOK", "5")
    start_run(InMemoryRunStore(), FakeApi(), readiness_model("m-cost"), "Atlas?", LIMITS)
    assert catalog.LLM_PRICE_KNOWN.value(model="m-cost") == 1
    assert catalog.LLM_COST.value(model="m-cost") == pytest.approx(0.0034)


def test_events_follow_one_run_and_hold_no_message_or_answer(caplog):
    secret_question = "What is missing for my SECRETPROJECT review?"
    with caplog.at_level(logging.INFO, logger="app.events"):
        view, _ = start_run(InMemoryRunStore(), FakeApi(), readiness_model(), secret_question, LIMITS)

    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "app.events"]
    names = [line["event"] for line in lines]
    assert names == ["run_started", "llm_call_finished", "tool_call_finished", "llm_call_finished", "run_finished"]
    assert {line["run_id"] for line in lines} == {view["run_id"]}
    assert all(line["release"] for line in lines)
    text = caplog.text
    assert "SECRETPROJECT" not in text
    assert "Notes are missing" not in text


def test_admission_refuses_over_the_limit_and_frees_the_slot():
    admission = Admission(1)
    overloaded = catalog.AGENT_REJECTED.value(reason="overloaded")

    with admission.slot():
        assert catalog.AGENT_ACTIVE.value(service="agent") == 1
        with pytest.raises(Overloaded):
            with admission.slot():
                pass
    assert catalog.AGENT_ACTIVE.value(service="agent") == 0
    with admission.slot():
        pass
    assert catalog.AGENT_REJECTED.value(reason="overloaded") == overloaded + 1


def test_admission_holds_under_concurrency():
    admission = Admission(2)
    inside, release = threading.Barrier(3), threading.Event()
    results = []

    def worker():
        try:
            with admission.slot():
                inside.wait(timeout=5)
                release.wait(timeout=5)
                results.append("ran")
        except Overloaded:
            results.append("refused")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    inside.wait(timeout=5)
    worker()  # a third request while two are running
    release.set()
    for t in threads:
        t.join()

    assert sorted(results) == ["ran", "ran", "refused"]


def test_the_request_id_is_forwarded_to_the_execution_api(monkeypatch):
    from app.observability import events

    sent = {}

    class Response:
        status_code = 200

        def json(self):
            return {"id": "alice"}

    def request(method, url, timeout, headers, **kwargs):
        sent.update(headers)
        return Response()

    api = HttpExecutionApi("http://api.invalid", "Bearer dev:alice")
    monkeypatch.setattr(api.session, "request", request)
    token = events.current_request_id.set("req-abc")
    try:
        api.whoami()
    finally:
        events.current_request_id.reset(token)

    assert sent["X-Request-ID"] == "req-abc"
