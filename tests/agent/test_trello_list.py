"""
    In production every workflow reads one of the signed-in user's own Trello
    lists. The agent passes its id, checked against that user's lists before
    any workflow starts: the only list is used, several mean the user is asked,
    and an id that is not one of theirs is refused.
"""

import pytest

from services.agent.api_client import ApiError, HttpExecutionApi
from services.agent.loop import AWAITING_APPROVAL, AWAITING_CLARIFICATION, COMPLETED, run_agent
from services.agent.model import FakeModel, ModelTurn, ToolCall
from tests.agent.fakes import FakeApi

TODO = {"id": "a" * 24, "name": "To do", "board": "Atlas"}
DOING = {"id": "b" * 24, "name": "Doing", "board": "Atlas"}
BOBS = "c" * 24  # a well-formed id that is not one of alice's lists


def call(name, arguments, call_id="c1"):
    return ModelTurn(tool_calls=[ToolCall(call_id, name, arguments)])


def started(api):
    return [args["inputs"] for name, args in api.calls if name == "start_workflow"]


def api_with(lists):
    api = FakeApi()
    api.lists = lists
    return api


def test_the_users_only_list_is_used_without_asking():
    api = api_with([TODO])
    model = FakeModel([call("review_readiness", {"project_key": "ATLAS"}), ModelTurn(text="Two issues open.")])

    result = run_agent(model, api, "What is missing for ATLAS?", "run_one")

    assert result.status == COMPLETED
    assert started(api) == [{"project_key": "ATLAS", "trello_list_id": TODO["id"]}]


def test_with_several_lists_the_user_is_asked_and_nothing_runs():
    api = api_with([TODO, DOING])
    model = FakeModel([
        call("review_readiness", {"project_key": "ATLAS"}),
        call("review_readiness", {"project_key": "ATLAS", "trello_list_id": DOING["id"]}, "c2"),  # picks itself
        call("ask_user", {"question": "Which list: Atlas / To do or Atlas / Doing?"}, "c3"),
    ])

    result = run_agent(model, api, "What is missing for ATLAS?", "run_two")

    assert started(api) == []
    assert [t.error_code for t in result.trace] == ["trello_list_required", "trello_list_not_chosen", None]
    assert result.status == AWAITING_CLARIFICATION
    offered = [m for m in result.messages if m["role"] == "tool"][0]["content"]
    assert TODO["id"] in offered and DOING["id"] in offered and "ask_user" in offered


def test_the_users_answer_decides_the_list():
    api = api_with([TODO, DOING])
    first = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "ATLAS", "review_date": "2026-12-04"}),
        call("ask_user", {"question": "Which list?"}, "c2"),
    ]), api, "Prepare my ATLAS review for Friday", "run_answer")
    assert first.status == AWAITING_CLARIFICATION and started(api) == []

    second = run_agent(FakeModel([
        call("prepare_project_review", {"project_key": "ATLAS", "review_date": "2026-12-04",
                                        "trello_list_id": DOING["id"]}, "c3"),
        ModelTurn(text="Prepared."),
    ]), api, "Atlas / Doing", "run_answer", history=first.messages, first_call_number=2)

    assert second.status == AWAITING_APPROVAL
    assert started(api) == [{"project_key": "ATLAS", "review_date": "2026-12-04", "trello_list_id": DOING["id"]}]


def test_a_list_that_is_not_the_users_is_refused_before_any_workflow():
    api = api_with([TODO])
    model = FakeModel([
        call("review_readiness", {"project_key": "ATLAS", "trello_list_id": BOBS}),
        ModelTurn(text="I could not use that list."),
    ])

    result = run_agent(model, api, "Check ATLAS against list " + BOBS, "run_other")

    assert started(api) == []
    assert result.trace[0].error_code == "unknown_trello_list"


@pytest.mark.parametrize("bad", ["A" * 24, "a" * 23, "a" * 25, "../lists", "a" * 23 + "g"])
def test_a_malformed_list_id_never_reaches_the_api(bad):
    api = api_with([TODO])
    model = FakeModel([call("review_readiness", {"project_key": "ATLAS", "trello_list_id": bad}),
                       ModelTurn(text="Bad list.")])

    result = run_agent(model, api, "Check ATLAS", "run_bad")

    assert result.trace[0].error_code == "invalid_arguments"
    assert api.calls == []


def test_a_user_with_no_lists_is_told_and_nothing_runs():
    api = api_with([])
    model = FakeModel([call("review_readiness", {"project_key": "ATLAS"}), ModelTurn(text="Create a list first.")])

    result = run_agent(model, api, "Check ATLAS", "run_none")

    assert started(api) == [] and result.trace[0].error_code == "no_trello_list"


def test_a_user_without_trello_gets_the_apis_error_and_nothing_runs():
    error = ApiError(409, "provider_not_connected", "Connect Trello first.")

    class NotConnected(FakeApi):
        def trello_lists(self):
            self.calls.append(("trello_lists", None))
            raise error

    api = NotConnected()
    model = FakeModel([call("review_readiness", {"project_key": "ATLAS"}), ModelTurn(text="Connect Trello.")])

    result = run_agent(model, api, "Check ATLAS", "run_nc")

    assert started(api) == [] and result.trace[0].error_code == "provider_not_connected"


def test_find_trello_lists_offers_the_lists_and_marks_them_unchosen():
    api = api_with([TODO, DOING])
    model = FakeModel([
        call("find_trello_lists", {}),
        call("review_readiness", {"project_key": "ATLAS", "trello_list_id": TODO["id"]}, "c2"),
        call("ask_user", {"question": "Which list?"}, "c3"),
    ])

    result = run_agent(model, api, "Use my Atlas board", "run_find")

    assert [t.error_code for t in result.trace] == [None, "trello_list_not_chosen", None]
    assert started(api) == []


def test_a_local_stack_needs_no_list():
    api = FakeApi()  # lists is None, as on a local or evaluation stack
    model = FakeModel([call("review_readiness", {"project_key": "ATLAS"}), ModelTurn(text="Done.")])

    run_agent(model, api, "Check ATLAS", "run_local")

    assert started(api) == [{"project_key": "ATLAS"}]


# --- the HTTP client ---------------------------------------------------------------------


class Response:
    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body

    def json(self):
        return self.body


def recording(api, body, status=200):
    sent = []

    def request(method, url, timeout, headers, **kwargs):
        sent.append((method, url))
        return Response(status, body)

    api.session.request = request
    return sent


def test_the_client_reads_the_users_lists_from_the_api():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    sent = recording(api, {"lists": [TODO, DOING]})

    assert api.trello_lists() == [TODO, DOING]
    assert sent == [("GET", "http://execution-api:8000/v1/connections/trello/lists")]


def test_a_malformed_list_answer_is_an_error():
    api = HttpExecutionApi("http://execution-api:8000", "Bearer sfcli_x")
    recording(api, {"lists": [{"id": TODO["id"], "name": "To do"}]})

    with pytest.raises(ApiError) as caught:
        api.trello_lists()
    assert caught.value.code == "bad_response"


def test_local_stacks_ask_the_api_for_nothing():
    api = HttpExecutionApi("http://127.0.0.1:8000", "Bearer dev:alice", shared_storage=True)
    sent = recording(api, {})

    assert api.trello_lists() is None and sent == []
