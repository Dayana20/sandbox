"""The live model adapters, with the HTTP call replaced: request shape and response parsing."""

import pytest

from services.agent import model as model_module
from services.agent.model import AnthropicModel, OpenAIModel, build_model
from services.agent.tools import TOOLS

CONVERSATION = [
    {"role": "user", "content": "Prepare the Atlas review"},
    {"role": "assistant", "text": None, "tool_calls": [{"id": "t1", "name": "ask_user", "arguments": {"question": "Which date?"}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "ask_user", "content": "{}", "is_error": False},
    {"role": "user", "content": "Friday"},
]


def capture(monkeypatch, response):
    sent = {}

    def fake_post(url, headers, body, timeout):
        sent.update(url=url, headers=headers, body=body)
        return response

    monkeypatch.setattr(model_module, "_post", fake_post)
    return sent


def test_anthropic_request_and_tool_use_parsing(monkeypatch):
    sent = capture(monkeypatch, {
        "content": [{"type": "text", "text": "Checking."},
                    {"type": "tool_use", "id": "tu_1", "name": "review_readiness", "input": {"project_key": "ATLAS"}}],
        "usage": {"input_tokens": 500, "output_tokens": 40},
    })

    turn = AnthropicModel("key", "claude-test").next_turn("system text", CONVERSATION, list(TOOLS.values()))

    assert turn.text == "Checking."
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("tu_1", "review_readiness", {"project_key": "ATLAS"})]
    assert (turn.input_tokens, turn.output_tokens) == (500, 40)
    body = sent["body"]
    assert body["model"] == "claude-test" and body["system"] == "system text"
    assert {t["name"] for t in body["tools"]} == set(TOOLS)
    # Roles alternate: the user's answer joins the tool_result turn.
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][2]["content"][0]["type"] == "tool_result"
    assert body["messages"][2]["content"][1] == {"type": "text", "text": "Friday"}
    assert sent["headers"]["x-api-key"] == "key"


def test_openai_request_and_function_call_parsing(monkeypatch):
    sent = capture(monkeypatch, {
        "choices": [{"message": {"content": None, "tool_calls": [
            {"id": "call_1", "type": "function",
             "function": {"name": "review_readiness", "arguments": "{\"project_key\": \"ATLAS\"}"}},
            {"id": "call_2", "type": "function", "function": {"name": "review_readiness", "arguments": "{broken"}},
        ]}}],
        "usage": {"prompt_tokens": 300, "completion_tokens": 25},
    })

    turn = OpenAIModel("key", "gpt-test").next_turn("system text", CONVERSATION, list(TOOLS.values()))

    assert turn.tool_calls[0].arguments == {"project_key": "ATLAS"}
    # Broken JSON is passed on as-is; the loop rejects it as invalid arguments.
    assert turn.tool_calls[1].arguments == "{broken"
    assert (turn.input_tokens, turn.output_tokens) == (300, 25)
    messages = sent["body"]["messages"]
    assert messages[0] == {"role": "system", "content": "system text"}
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "user"]
    assert sent["headers"]["Authorization"] == "Bearer key"


def test_live_models_need_a_name_and_key():
    with pytest.raises(ValueError):
        build_model("anthropic", None, "key", None, 30)
    with pytest.raises(ValueError):
        build_model("openai", "gpt-test", None, None, 30)
    with pytest.raises(ValueError):
        build_model("something", "x", "k", "k", 30)
    assert build_model("fake", None, None, None, 30).name == "fake"


def test_tool_schemas_forbid_extra_fields():
    for tool in TOOLS.values():
        assert tool.schema().get("additionalProperties") is False


def test_openai_sends_reasoning_effort_only_when_configured(monkeypatch):
    from services.agent.model import OpenAIModel

    response = {"choices": [{"message": {"content": "ok"}}], "usage": {}}
    sent = capture(monkeypatch, response)
    OpenAIModel("k", "gpt-x").next_turn("sys", [{"role": "user", "content": "hi"}], [])
    assert "reasoning_effort" not in sent["body"]

    sent = capture(monkeypatch, response)
    OpenAIModel("k", "gpt-x", reasoning_effort="none").next_turn("sys", [{"role": "user", "content": "hi"}], [])
    assert sent["body"]["reasoning_effort"] == "none"
