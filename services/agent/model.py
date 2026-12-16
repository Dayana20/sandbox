"""
    The model behind the agent, behind one small interface.

    FakeModel plays a fixed script and makes no network calls; CI tests the
    whole loop with it. AnthropicModel and OpenAIModel call a real
    tool-calling model. Which one runs is configuration only
    (AGENT_MODEL_PROVIDER), so the loop never changes.

    Messages use one provider-neutral shape:
        {"role": "user", "content": str}
        {"role": "assistant", "text": str | None, "tool_calls": [ToolCall-as-dict, ...]}
        {"role": "tool", "tool_call_id": str, "name": str, "content": str, "is_error": bool}
"""

import json
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import requests

from services.agent.tools import Tool


class ModelError(Exception):
    """The model call failed: timeout, rate limit, bad key or bad response."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    # Whatever the model produced. The loop validates it; a malformed value
    # is reported back to the model, never executed.
    arguments: Any

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass(frozen=True)
class ModelTurn:
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class Model(Protocol):
    name: str

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Tool]) -> ModelTurn: ...


class FakeModel:
    """
        A scripted model for tests. Each entry is a ModelTurn, or a function
        that builds one from the conversation so far (to react to a tool
        result). When the script runs out it raises, so a test notices a loop
        that asked for more turns than expected.
    """

    name = "fake"

    def __init__(self, script: Sequence[ModelTurn | Callable[[Sequence[dict[str, Any]]], ModelTurn]]):
        self.script = list(script)
        self.calls = 0

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Tool]) -> ModelTurn:
        if self.calls >= len(self.script):
            raise ModelError("fake model script exhausted")
        step = self.script[self.calls]
        self.calls += 1
        return step(messages) if callable(step) else step


_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,80}$")


def _error_detail(response: requests.Response) -> str:
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    if not isinstance(error, dict):
        return ""
    parts = [f"{name}={error[name]}" for name in ("type", "code", "param")
             if isinstance(error.get(name), str) and _IDENTIFIER.fullmatch(error[name])]
    return f" ({', '.join(parts)})" if parts else ""


def _post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: int) -> dict[str, Any]:
    try:
        response = requests.post(url, headers=headers, json=body, timeout=timeout)
    except requests.RequestException as exc:
        raise ModelError(f"model request failed ({type(exc).__name__})") from None
    if response.status_code == 429:
        raise ModelError("model rate limited (429)")
    if response.status_code >= 400:
        # The status, plus the provider's error type, code and the parameter
        # it names, when they are short identifiers. Never its message, which
        # can echo parts of the request.
        raise ModelError(f"model returned HTTP {response.status_code}{_error_detail(response)}")
    try:
        data = response.json()
    except ValueError:
        raise ModelError("model returned a body that is not JSON") from None
    if not isinstance(data, dict):
        raise ModelError("model returned an unexpected body")
    return data


class AnthropicModel:
    """Claude through the Messages API, with tool use."""

    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model_name: str, timeout: int = 30, max_output_tokens: int = 1024,
                 reasoning_effort: str | None = None):
        self.api_key = api_key
        self.name = model_name
        self.timeout = timeout
        self.max_output_tokens = max_output_tokens
        # Reasoning models refuse function tools in Chat Completions unless
        # this is set (to "none"); older models refuse the parameter itself,
        # so it is sent only when configured (AGENT_OPENAI_REASONING_EFFORT).
        self.reasoning_effort = reasoning_effort

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Tool]) -> ModelTurn:
        body: dict[str, Any] = {
            "model": self.name,
            "max_tokens": self.max_output_tokens,
            "system": system,
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.schema()} for t in tools],
            "messages": self._messages(messages),
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        data = _post(self.URL, headers, body, self.timeout)

        texts, calls = [], []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                texts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                calls.append(ToolCall(id=str(block.get("id")), name=str(block.get("name")), arguments=block.get("input")))
        usage = data.get("usage") or {}
        return ModelTurn(
            text="\n".join(t for t in texts if t) or None,
            tool_calls=calls,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
        )

    @staticmethod
    def _messages(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "user":
                # After a tool result (e.g. ask_user) the user's answer joins
                # that same user turn, so roles keep alternating.
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append({"type": "text", "text": message["content"]})
                else:
                    out.append({"role": "user", "content": message["content"]})
            elif role == "assistant":
                blocks: list[dict[str, Any]] = []
                if message.get("text"):
                    blocks.append({"type": "text", "text": message["text"]})
                for call in message.get("tool_calls", []):
                    arguments = call["arguments"] if isinstance(call["arguments"], dict) else {}
                    blocks.append({"type": "tool_use", "id": call["id"], "name": call["name"], "input": arguments})
                out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            elif role == "tool":
                result = {
                    "type": "tool_result",
                    "tool_use_id": message["tool_call_id"],
                    "content": message["content"],
                    "is_error": bool(message.get("is_error")),
                }
                # All results for one assistant turn go in one user message.
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(result)
                else:
                    out.append({"role": "user", "content": [result]})
        return out


class OpenAIModel:
    """A GPT model through Chat Completions, with function calling."""

    URL = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str, model_name: str, timeout: int = 30, max_output_tokens: int = 1024,
                 reasoning_effort: str | None = None):
        self.api_key = api_key
        self.name = model_name
        self.timeout = timeout
        self.max_output_tokens = max_output_tokens
        # Reasoning models refuse function tools in Chat Completions unless
        # this is set (to "none"); older models refuse the parameter itself,
        # so it is sent only when configured (AGENT_OPENAI_REASONING_EFFORT).
        self.reasoning_effort = reasoning_effort

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Tool]) -> ModelTurn:
        body: dict[str, Any] = {
            "model": self.name,
            "max_completion_tokens": self.max_output_tokens,
            "messages": [{"role": "system", "content": system}, *self._messages(messages)],
            "tools": [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema()}}
                for t in tools
            ],
        }
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        data = _post(self.URL, headers, body, self.timeout)

        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("model returned no choices") from None
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            raw = function.get("arguments", "")
            try:
                arguments: Any = json.loads(raw) if raw else {}
            except ValueError:
                # Malformed JSON goes to the loop as-is and is reported as invalid.
                arguments = raw
            calls.append(ToolCall(id=str(call.get("id")), name=str(function.get("name")), arguments=arguments))
        usage = data.get("usage") or {}
        return ModelTurn(
            text=message.get("content") or None,
            tool_calls=calls,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
        )

    @staticmethod
    def _messages(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "user":
                out.append({"role": "user", "content": message["content"]})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": message.get("text") or None}
                if message.get("tool_calls"):
                    entry["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                        }
                        for call in message["tool_calls"]
                    ]
                out.append(entry)
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": message["tool_call_id"], "content": message["content"]})
        return out


def build_model(provider: str, model_name: str | None, anthropic_key: str | None, openai_key: str | None, timeout: int) -> Model:
    """Pick the model from configuration. A live model needs its name and key."""
    if provider == "anthropic":
        if not anthropic_key or not model_name:
            raise ValueError("AGENT_MODEL_PROVIDER=anthropic needs ANTHROPIC_API_KEY and AGENT_MODEL_NAME")
        return AnthropicModel(anthropic_key, model_name, timeout)
    if provider == "openai":
        if not openai_key or not model_name:
            raise ValueError("AGENT_MODEL_PROVIDER=openai needs OPENAI_API_KEY and AGENT_MODEL_NAME")
        return OpenAIModel(openai_key, model_name, timeout,
                           reasoning_effort=os.getenv("AGENT_OPENAI_REASONING_EFFORT") or None)
    if provider == "fake":
        # A deployment without a model key still starts and answers honestly.
        return FakeModel([ModelTurn(text="The agent is running without a language model (AGENT_MODEL_PROVIDER=fake).")])
    raise ValueError("AGENT_MODEL_PROVIDER must be fake, anthropic or openai")
