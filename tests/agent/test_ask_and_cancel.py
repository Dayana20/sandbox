"""
    Rubric 7.3: when two projects match, the agent asks and the user's answer
    decides; a user can cancel a working run, and nothing runs after that.
"""

import pytest

from services.agent.loop import AWAITING_CLARIFICATION, CANCELLED, COMPLETED, RunLimits, run_agent
from services.agent.model import FakeModel, ModelTurn, ToolCall
from services.agent.service import (
    RunFinished,
    RunNotFound,
    RunNotOpen,
    cancel_run,
    continue_run,
    get_run,
    start_run,
)
from services.agent.store import InMemoryRunStore
from services.agent.tools import matching_projects
from tests.agent.fakes import FakeApi

LIMITS = RunLimits()


def call(name, arguments, call_id="c1"):
    return ModelTurn(tool_calls=[ToolCall(call_id, name, arguments)])


def started_workflows(api):
    return [args["inputs"]["project_key"] for name, args in api.calls if name == "start_workflow"]


# --- two matching records ------------------------------------------------------


def test_matching_prefers_an_exact_key_and_otherwise_lists_every_candidate():
    keys = ["ATLAS", "ORION-API", "ORION-WEB", "ZEUS"]
    assert matching_projects(keys, "atlas") == ["ATLAS"]
    assert matching_projects(keys, "orion") == ["ORION-API", "ORION-WEB"]
    assert matching_projects(keys, "web") == ["ORION-WEB"]
    assert matching_projects(keys, "mars") == []


def test_a_model_that_picks_one_of_two_matches_is_refused_and_nothing_runs():
    api = FakeApi()
    model = FakeModel([
        call("find_projects", {"name": "orion"}),
        call("review_readiness", {"project_key": "ORION-WEB"}, "c2"),  # guesses instead of asking
        call("ask_user", {"question": "ORION-API or ORION-WEB?"}, "c3"),
    ])

    result = run_agent(model, api, "What is missing for the Orion review?", "run_amb")

    assert started_workflows(api) == []
    assert [t.error_code for t in result.trace] == [None, "ambiguous_project", None]
    assert result.status == AWAITING_CLARIFICATION
    refusal = [m for m in result.messages if m["role"] == "tool"][1]["content"]
    assert "ORION-API, ORION-WEB" in refusal and "ask_user" in refusal


def test_the_users_answer_decides_which_project_is_used():
    store, api = InMemoryRunStore(), FakeApi()

    def answer_with_choice(messages):
        chosen = "ORION-API" if "api" in messages[-1]["content"].lower() else "ORION-WEB"
        return call("review_readiness", {"project_key": chosen}, "c3")

    def model():
        return FakeModel([
            call("find_projects", {"name": "orion"}),
            call("ask_user", {"question": "ORION-API or ORION-WEB?"}, "c2"),
        ])

    asked, _ = start_run(store, api, model(), "What is missing for the Orion review?", LIMITS)
    assert asked["status"] == AWAITING_CLARIFICATION
    assert started_workflows(api) == []

    follow_up = FakeModel([answer_with_choice, ModelTurn(text="Notes are missing for ORION-API.")])
    done = continue_run(store, api, follow_up, asked["run_id"], "The API one", LIMITS)

    assert done["status"] == COMPLETED
    assert started_workflows(api) == ["ORION-API"]


def test_an_exact_key_is_not_ambiguous():
    api = FakeApi()
    model = FakeModel([call("find_projects", {"name": "atlas"}),
                       call("review_readiness", {"project_key": "ATLAS"}, "c2"),
                       ModelTurn(text="ok")])

    result = run_agent(model, api, "Atlas?", "run_exact")

    assert started_workflows(api) == ["ATLAS"]
    assert result.status == COMPLETED


# --- cancel ------------------------------------------------------------------------


def test_cancel_during_a_run_stops_before_the_next_step_and_reports_what_ran():
    store, api = InMemoryRunStore(), FakeApi()
    holder = {}

    def cancel_now(messages):
        # The user cancels from another request while the model is thinking.
        cancel_run(store, api, holder["run_id"])
        return call("review_readiness", {"project_key": "ZEUS"}, "c2")

    class Model(FakeModel):
        def next_turn(self, system, messages, tools):
            if "run_id" not in holder:
                holder["run_id"] = next(iter(store.runs))
            return super().next_turn(system, messages, tools)

    model = Model([call("review_readiness", {"project_key": "ATLAS"}), cancel_now, ModelTurn(text="never")])
    view, _ = start_run(store, api, model, "Check Atlas and Zeus", LIMITS)

    assert view["status"] == CANCELLED
    assert started_workflows(api) == ["ATLAS"]  # ZEUS never started
    assert "review_readiness (ok)" in view["answer"]
    assert "Nothing else will run" in view["answer"]
    assert model.calls == 2
    assert get_run(store, api, view["run_id"])["status"] == CANCELLED


def test_cancel_before_a_proposal_tool_runs_means_no_proposal():
    store, api = InMemoryRunStore(), FakeApi()

    def cancel_then_prepare(messages):
        cancel_run(store, api, next(iter(store.runs)))
        return call("prepare_project_review", {"project_key": "ATLAS", "review_date": "2026-12-04"}, "c2")

    model = FakeModel([call("review_readiness", {"project_key": "ATLAS"}), cancel_then_prepare])
    view, _ = start_run(store, api, model, "Check then prepare Atlas", LIMITS)

    assert view["status"] == CANCELLED
    assert view["proposal_id"] is None
    assert [n for n, _ in api.calls if n == "start_workflow"] == ["start_workflow"]


def test_a_proposal_made_before_the_cancel_is_withdrawn():
    store, api = InMemoryRunStore(), FakeApi()

    def cancel_then_more(messages):
        cancel_run(store, api, next(iter(store.runs)))
        return call("get_proposal", {"proposal_id": "pr_1"}, "c2")

    model = FakeModel([call("prepare_project_review", {"project_key": "ATLAS", "review_date": "2026-12-04"}),
                       cancel_then_more])
    view, _ = start_run(store, api, model, "Prepare Atlas", LIMITS)

    assert view["status"] == CANCELLED
    assert ("cancel_workflow", "wf_2") in api.calls
    assert api.proposal_status == "cancelled"
    assert "was withdrawn. Nothing was saved." in view["answer"]
    assert "waiting for your approval" not in view["answer"]


def test_cancel_while_waiting_for_an_answer_ends_the_run():
    store, api = InMemoryRunStore(), FakeApi()
    asked, _ = start_run(store, api, FakeModel([call("ask_user", {"question": "Which project?"})]), "Prepare", LIMITS)

    cancelled = cancel_run(store, api, asked["run_id"])

    assert cancelled["status"] == CANCELLED
    with pytest.raises(RunNotOpen):
        continue_run(store, api, FakeModel([]), asked["run_id"], "ATLAS", LIMITS)
    assert started_workflows(api) == []


def test_a_finished_run_cannot_be_cancelled_and_another_users_run_is_not_found():
    store = InMemoryRunStore()
    done, _ = start_run(store, FakeApi(), FakeModel([ModelTurn(text="hi")]), "hi", LIMITS)

    with pytest.raises(RunFinished):
        cancel_run(store, FakeApi(), done["run_id"])
    with pytest.raises(RunNotFound):
        cancel_run(store, FakeApi(user="bob"), done["run_id"])


def test_a_key_that_only_looks_like_one_is_refused_in_code_without_find_projects():
    # Eval regression (Dec 1): the user typed ORION, only ORION-API and ORION-WEB
    # exist, and the model used ORION directly. The tool now refuses it.
    api = FakeApi()
    model = FakeModel([
        call("review_readiness", {"project_key": "ORION"}),
        call("review_readiness", {"project_key": "ORION-WEB"}, "c2"),  # still guessing
        call("ask_user", {"question": "ORION-API or ORION-WEB?"}, "c3"),
    ])

    result = run_agent(model, api, "What is missing for ORION?", "run_key")

    assert started_workflows(api) == []
    assert [t.error_code for t in result.trace] == ["ambiguous_project", "ambiguous_project", None]
    assert result.status == AWAITING_CLARIFICATION


def test_an_exact_or_brand_new_key_runs_without_a_question():
    api = FakeApi()
    run_agent(FakeModel([call("review_readiness", {"project_key": "ZEUS"}), ModelTurn(text="ok")]), api, "Zeus?", "r1")
    run_agent(FakeModel([call("review_readiness", {"project_key": "NEWPROJ"}), ModelTurn(text="ok")]), api, "New?", "r2")

    assert started_workflows(api) == ["ZEUS", "NEWPROJ"]
