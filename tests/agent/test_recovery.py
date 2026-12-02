"""
    A run left "running" by a crash or a database outage is settled as
    interrupted (or cancelled), never run again; database errors are 503.
"""

from datetime import datetime, timedelta, timezone

import pytest

from services.agent.loop import RunLimits
from services.agent.model import FakeModel, ModelTurn, ToolCall
from services.agent.service import (
    RunNotFound,
    RunNotOpen,
    cancel_run,
    continue_run,
    find_run,
    get_run,
    run_id_for,
    settle_stale_runs,
    start_run,
)
from services.agent.store import InMemoryRunStore, StoredRun, StoreUnavailable
from tests.agent.fakes import FakeApi

STALE = timedelta(seconds=150)
LIMITS = RunLimits()


def crashed_run(store, user="alice", crid="job-1", age_seconds=600, cancel=False):
    """A run saved as running, whose process then died: nothing touched it for age_seconds."""
    run = StoredRun(id=run_id_for(user, crid), user_id=user, status="running", stop_reason="", messages=[],
                    trace=[], proposal_id=None, workflow_ids=[], tool_calls=0, model="fake",
                    prompt_version="", tool_version="", input_tokens=0, output_tokens=0, cancel_requested=cancel)
    store.save(run)
    store.runs[run.id].updated_at = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    return run.id


def workflows(api):
    return [n for n, _ in api.calls if n == "start_workflow"]


def test_a_stuck_run_is_reported_as_interrupted_and_not_run_again():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store)

    seen = get_run(store, api, run_id, STALE)

    assert seen["status"] == "interrupted"
    assert "It was not run again" in seen["answer"]
    assert "check your waiting proposals" in seen["answer"]
    assert workflows(api) == []


def test_a_run_that_may_still_be_working_is_left_alone():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store, age_seconds=30)

    assert get_run(store, api, run_id, STALE)["status"] == "running"


def test_a_retry_of_a_stuck_run_gets_the_interrupted_run_and_starts_nothing():
    store, api = InMemoryRunStore(), FakeApi()
    crashed_run(store, crid="job-7")

    retry = find_run(store, api, "job-7", STALE)
    again, created = start_run(store, api, FakeModel([]), "same request", LIMITS, "job-7", STALE)

    assert retry["status"] == again["status"] == "interrupted"
    assert created is False
    assert workflows(api) == []


def test_cancelling_a_stuck_run_ends_it_as_cancelled():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store)

    cancelled = cancel_run(store, api, run_id, STALE)

    assert cancelled["status"] == "cancelled"
    assert "nothing more will happen" in cancelled["answer"]
    # Cancelling again just returns the cancelled run.
    assert cancel_run(store, api, run_id, STALE)["status"] == "cancelled"


def test_a_cancel_that_arrived_before_the_crash_settles_as_cancelled():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store, cancel=True)

    assert get_run(store, api, run_id, STALE)["status"] == "cancelled"


def test_cancelling_a_live_run_only_asks_it_to_stop():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store, age_seconds=10)

    answer = cancel_run(store, api, run_id, STALE)

    assert answer["status"] == "running" and answer["cancel_requested"] is True


def test_a_stuck_run_takes_no_follow_up_and_another_user_cannot_settle_it():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store)

    with pytest.raises(RunNotFound):
        get_run(store, FakeApi(user="bob"), run_id, STALE)
    assert store.runs[run_id].status == "running"  # bob's lookup did not touch it
    with pytest.raises(RunNotOpen):
        continue_run(store, api, FakeModel([]), run_id, "ATLAS", LIMITS, STALE)


def test_startup_settles_every_stuck_run_once():
    store = InMemoryRunStore()
    stuck = [crashed_run(store, crid=f"job-{i}") for i in range(3)]
    live = crashed_run(store, crid="live", age_seconds=5)

    assert settle_stale_runs(store, STALE) == 3
    assert settle_stale_runs(store, STALE) == 0
    assert {store.runs[r].status for r in stuck} == {"interrupted"}
    assert store.runs[live].status == "running"


def test_a_database_outage_during_a_run_is_reported_not_hidden():
    class FlakyStore(InMemoryRunStore):
        def heartbeat(self, run_id):
            raise StoreUnavailable()

    store, api = FlakyStore(), FakeApi()
    model = FakeModel([ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": "ATLAS"})]),
                       ModelTurn(text="never")])

    with pytest.raises(StoreUnavailable):
        start_run(store, api, model, "Atlas?", LIMITS, "job-db", STALE)
    # The run stays "running" in the store and is settled later; nothing ran twice.
    assert workflows(api) == []


def test_a_working_run_stays_fresh_through_its_heartbeats():
    store, api = InMemoryRunStore(), FakeApi()
    run_id = crashed_run(store, age_seconds=600)

    store.heartbeat(run_id)  # what a live run does before each model and tool call

    assert get_run(store, api, run_id, STALE)["status"] == "running"


def test_a_late_save_cannot_undo_a_settled_run():
    store, api = InMemoryRunStore(), FakeApi()
    holder = {}

    def settle_meanwhile(messages):
        # While this process is still working, another request declares the run stuck.
        run_id = next(iter(store.runs))
        store.runs[run_id].updated_at = datetime.now(timezone.utc) - timedelta(seconds=600)
        holder["settled"] = get_run(store, api, run_id, STALE)["status"]
        return ModelTurn(text="Done.")

    view, _ = start_run(store, api, FakeModel([settle_meanwhile]), "Atlas?", LIMITS, "job-late", STALE)

    assert holder["settled"] == "interrupted"
    assert view["status"] == "interrupted"
    assert store.runs[view["run_id"]].status == "interrupted"


def test_a_run_settled_while_working_makes_no_more_tool_calls():
    store, api = InMemoryRunStore(), FakeApi()

    def settle_meanwhile(messages):
        # The proposal exists; then another request declares the run stuck and settles it.
        run_id = next(iter(store.runs))
        store.runs[run_id].updated_at = datetime.now(timezone.utc) - timedelta(seconds=600)
        get_run(store, api, run_id, STALE)
        return ModelTurn(tool_calls=[ToolCall("c2", "review_readiness", {"project_key": "ZEUS"})])

    model = FakeModel([
        ModelTurn(tool_calls=[ToolCall("c1", "prepare_project_review",
                                       {"project_key": "ATLAS", "review_date": "2026-12-04"})]),
        settle_meanwhile,
    ])
    view, _ = start_run(store, api, model, "Prepare ATLAS", LIMITS, "job-settled", STALE)

    assert len(workflows(api)) == 1  # only the proposal made before the run was settled
    assert not any(name == "cancel_workflow" for name, _ in api.calls)  # the proposal is left for the user
    assert view["status"] == "interrupted"
    assert store.runs[view["run_id"]].status == "interrupted"


def test_the_time_limit_is_checked_before_every_tool_call():
    from services.agent.loop import run_agent

    api = FakeApi()
    times = iter([0.0, 0.0, 1.0, 1.0, 2.0, 100.0, 100.0, 100.0])
    turn = ModelTurn(tool_calls=[ToolCall(f"c{i}", "review_readiness", {"project_key": key})
                                 for i, key in enumerate(["ATLAS", "ZEUS", "ORION-API"])])

    result = run_agent(FakeModel([turn]), api, "Check three", "run_t", limits=RunLimits(max_seconds=60),
                       clock=lambda: next(times))

    assert result.stop_reason == "time_limit"
    started = [args["inputs"]["project_key"] for name, args in api.calls if name == "start_workflow"]
    assert started == ["ATLAS"]  # the second and third calls were never made
