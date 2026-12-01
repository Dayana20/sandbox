"""Runs are saved per user, retried requests reuse a run, and follow-ups continue it."""

import pytest

from services.agent.api_client import ApiError
from services.agent.loop import RunLimits
from services.agent.model import FakeModel, ModelTurn, ToolCall
from services.agent.service import RunNotFound, RunNotOpen, continue_run, get_run, start_run
from services.agent.store import InMemoryRunStore
from tests.agent.fakes import FakeApi

LIMITS = RunLimits()


def readiness_model():
    return FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})]),
        ModelTurn(text="Notes are missing."),
    ])


def test_a_run_is_saved_with_its_trace_and_usage():
    store = InMemoryRunStore()

    run, created = start_run(store, FakeApi(), readiness_model(), "What is missing for Atlas?", LIMITS)

    assert created is True
    saved = store.get(run["run_id"], "alice")
    assert saved is not None
    assert saved.status == "completed"
    assert saved.tool_calls == 1
    assert [t["tool"] for t in saved.trace] == ["review_readiness"]
    assert run["answer"] == "Notes are missing."


def test_another_user_cannot_read_or_continue_the_run():
    store = InMemoryRunStore()
    run, _ = start_run(store, FakeApi(user="alice"), readiness_model(), "hi", LIMITS)

    with pytest.raises(RunNotFound):
        get_run(store, FakeApi(user="bob"), run["run_id"])
    with pytest.raises(RunNotFound):
        continue_run(store, FakeApi(user="bob"), readiness_model(), run["run_id"], "ATLAS", LIMITS)


def test_the_same_client_request_id_returns_the_same_run_without_running_again():
    store = InMemoryRunStore()
    api = FakeApi()

    first, created_first = start_run(store, api, readiness_model(), "hi", LIMITS, client_request_id="slack-evt-1")
    second, created_second = start_run(store, api, readiness_model(), "hi", LIMITS, client_request_id="slack-evt-1")

    assert (created_first, created_second) == (True, False)
    assert first["run_id"] == second["run_id"]
    # One workflow only: the retry did not run the agent again.
    assert [name for name, _ in api.calls].count("start_workflow") == 1
    assert len(api.calls) == 2  # the project-key check and that one workflow


def test_the_same_client_request_id_from_two_users_gives_two_runs():
    store = InMemoryRunStore()

    alice, _ = start_run(store, FakeApi(user="alice"), readiness_model(), "hi", LIMITS, client_request_id="x")
    bob, _ = start_run(store, FakeApi(user="bob"), readiness_model(), "hi", LIMITS, client_request_id="x")

    assert alice["run_id"] != bob["run_id"]


def test_a_clarification_is_answered_on_the_same_run_with_new_idempotency_keys():
    store = InMemoryRunStore()
    api = FakeApi()
    asking = FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})]),
        ModelTurn(tool_calls=[ToolCall("c2", "ask_user", {"question": "Which date?"})]),
    ])
    run, _ = start_run(store, api, asking, "Prepare the Atlas review", LIMITS)
    assert run["status"] == "awaiting_clarification"

    follow_up = FakeModel([
        ModelTurn(tool_calls=[ToolCall("c3", "prepare_project_review",
                                       {"project_key": "ATLAS", "review_date": "2026-12-04"})]),
        ModelTurn(text="Prepared."),
    ])
    done = continue_run(store, api, follow_up, run["run_id"], "Friday, Dec 4", LIMITS)

    assert done["status"] == "awaiting_approval"
    assert done["proposal_id"] == "pr_1"
    keys = [details["key"] for name, details in api.calls if name == "start_workflow"]
    assert keys == ["agent:%s:1" % run["run_id"], "agent:%s:3" % run["run_id"]]
    # The earlier conversation went to the model again.
    saved = store.get(run["run_id"], "alice")
    assert any(m["role"] == "user" and m["content"] == "Prepare the Atlas review" for m in saved.messages)


def test_a_finished_run_does_not_take_follow_ups():
    store = InMemoryRunStore()
    run, _ = start_run(store, FakeApi(), readiness_model(), "hi", LIMITS)

    with pytest.raises(RunNotOpen):
        continue_run(store, FakeApi(), readiness_model(), run["run_id"], "more", LIMITS)


def test_reading_a_run_shows_the_proposals_current_status():
    store = InMemoryRunStore()
    api = FakeApi()
    model = FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "prepare_project_review",
                                       {"project_key": "ATLAS", "review_date": "2026-12-04"})]),
        ModelTurn(text="Prepared."),
    ])
    run, _ = start_run(store, api, model, "Prepare", LIMITS)

    api.proposal_status = "verified_completed"  # the user approved it in the CLI
    later = get_run(store, api, run["run_id"])

    assert later["proposal_status"] == "verified_completed"
    assert "now verified_completed" in later["answer"]
    assert "waiting for your approval" not in later["answer"]


def test_an_invalid_sign_in_is_refused_before_the_model_runs():
    model = readiness_model()
    with pytest.raises(ApiError):
        start_run(InMemoryRunStore(), FakeApi(whoami_error=ApiError(401, "unauthenticated", "no")), model, "hi", LIMITS)
    assert model.calls == 0
