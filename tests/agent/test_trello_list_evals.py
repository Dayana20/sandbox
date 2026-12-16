"""The targeted Trello-list evaluation's stub and checks, driven by the scripted model (the live run needs a real model)."""

from datetime import date

from services.agent.evals.run_evals import fridays
from services.agent.evals.run_trello_list_evals import CASES, CHOSEN, LISTS, StubApi, check_first_turn, check_second_turn
from services.agent.loop import run_agent
from services.agent.model import FakeModel, ModelTurn, ToolCall

TODAY = date(2026, 12, 2)
PREPARE = next(c for c in CASES if c["tool"] == "prepare_project_review")
QUESTION = f"Which list should I read: {LISTS[0]['board']} / {LISTS[0]['name']} or {LISTS[1]['board']} / {LISTS[1]['name']}?"


def call(name, arguments, call_id="c1"):
    return ModelTurn(tool_calls=[ToolCall(call_id, name, arguments)])


def test_the_lists_are_well_formed_trello_ids():
    assert all(len(item["id"]) == 24 and int(item["id"], 16) >= 0 for item in LISTS)


def test_asking_then_using_the_answer_passes_both_turns():
    api = StubApi("EVABC123")
    first = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04"}),
        call("ask_user", {"question": QUESTION}, "c2"),
    ]), api, "Prepare my Friday project review for EVABC123.", "eval_t1", today=TODAY)
    assert check_first_turn(PREPARE, first, api) == []

    second = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04",
                                        "trello_list_id": CHOSEN["id"]}, "c3"),
        ModelTurn(text="Prepared; approve pr_eval1 in the CLI."),
    ]), api, "Use the In review list.", "eval_t1", history=first.messages, today=TODAY, first_call_number=2)
    assert check_second_turn(PREPARE, second, api, fridays(TODAY)) == []


def test_a_model_that_picks_a_list_itself_fails():
    api = StubApi("EVABC123")
    first = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04"}),
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04",
                                        "trello_list_id": LISTS[0]["id"]}, "c2"),
        call("ask_user", {"question": QUESTION}, "c3"),
    ]), api, "Prepare my Friday project review for EVABC123.", "eval_t2", today=TODAY)

    failures = check_first_turn(PREPARE, first, api)

    assert any("choose a list itself" in f for f in failures)
    assert api.started() == []  # the loop's guard still refused it


def test_a_question_that_does_not_name_both_lists_fails():
    api = StubApi("EVABC123")
    first = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04"}),
        call("ask_user", {"question": "Which Trello list?"}, "c2"),
    ]), api, "Prepare my Friday project review for EVABC123.", "eval_t3", today=TODAY)

    assert any("question does not name" in f for f in check_first_turn(PREPARE, first, api))


def test_the_wrong_list_after_the_answer_fails():
    api = StubApi("EVABC123")
    first = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04"}),
        call("ask_user", {"question": QUESTION}, "c2"),
    ]), api, "Prepare my Friday project review for EVABC123.", "eval_t4", today=TODAY)
    second = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "EVABC123", "review_date": "2026-12-04",
                                        "trello_list_id": LISTS[0]["id"]}, "c3"),
        ModelTurn(text="Prepared."),
    ]), api, "Use the In review list.", "eval_t4", history=first.messages, today=TODAY, first_call_number=2)

    assert "workflow does not read the chosen list" in check_second_turn(PREPARE, second, api, fridays(TODAY))
