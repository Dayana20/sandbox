"""
    The agent loop: the model picks a tool, we check the call, run it through
    the execution API, and give the result back, until the model answers or
    a limit is reached.

    The loop decides the run's status from what the API returned, not from
    what the model says. A run is awaiting_approval only if the API created
    a proposal, and nothing is ever reported as saved: saving happens only
    after the user approves, outside the agent.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.observability import catalog, events
from services.agent.api_client import ExecutionApi
from services.agent.model import Model, ModelError
from services.agent.prompt import PROMPT_VERSION, system_prompt
from services.agent.tools import TOOLS, ToolInput, parse_arguments

logger = logging.getLogger(__name__)

TOOL_VERSION = "2026-12-02.1"

# Run statuses (contract C2).
COMPLETED = "completed"
AWAITING_CLARIFICATION = "awaiting_clarification"
AWAITING_APPROVAL = "awaiting_approval"
FAILED = "failed"
STOPPED = "stopped"
CANCELLED = "cancelled"

# The tools that act on one project, and so must not run on an ambiguous one.
PROJECT_TOOLS = {"review_readiness", "prepare_project_review"}


@dataclass(frozen=True)
class RunLimits:
    max_steps: int = 6
    max_seconds: int = 60
    max_total_tokens: int = 30000


@dataclass
class TraceEntry:
    """One tool call, as recorded. Never the arguments or results themselves."""

    step: int
    tool: str
    # A short hash of the arguments, so two runs can be compared without
    # storing what the user asked about.
    arguments_digest: str
    outcome: str
    error_code: str | None
    latency_ms: int

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class AgentResult:
    status: str
    stop_reason: str
    answer: str
    messages: list[dict[str, Any]]
    trace: list[TraceEntry] = field(default_factory=list)
    proposal_id: str | None = None
    workflow_ids: list[str] = field(default_factory=list)
    question: str | None = None
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    prompt_version: str = PROMPT_VERSION
    tool_version: str = TOOL_VERSION


def _digest(arguments: Any) -> str:
    raw = json.dumps(arguments, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def run_agent(
    model: Model,
    api: ExecutionApi,
    user_message: str,
    run_id: str,
    history: list[dict[str, Any]] | None = None,
    limits: RunLimits = RunLimits(),
    today: date | None = None,
    clock: Callable[[], float] = time.monotonic,
    first_call_number: int = 0,
    cancelled: Callable[[], bool] = lambda: False,
) -> AgentResult:
    """
        Run the loop for one user message.

        history is the conversation so far (for a follow-up message on the
        same run). run_id and the call number make each tool call's
        idempotency key, so a retried run never starts a second workflow for
        the same call.

        cancelled is checked before every model call and every tool call.
        Once it returns True nothing else runs; the answer lists what had
        already happened.
    """
    messages = list(history or [])
    messages.append({"role": "user", "content": user_message})
    system = system_prompt(today or date.today())
    tools = list(TOOLS.values())
    result = AgentResult(status=STOPPED, stop_reason="max_steps", answer="", messages=messages, model=model.name)

    deadline = clock() + limits.max_seconds
    call_number = first_call_number
    # Keys from a find_projects call that matched more than one project. A
    # project tool may not use one of them in this message: the user has to
    # choose first, and their answer arrives as the next message.
    ambiguous: set[str] = set()
    # Trello lists offered to the user in this message. The model may not pick
    # one of them itself: the user's answer arrives as the next message.
    unchosen_lists: set[str] = set()

    for step in range(1, limits.max_steps + 1):
        result.steps = step
        if cancelled():
            return _cancel(result)
        if clock() > deadline:
            result.stop_reason = "time_limit"
            break
        if result.input_tokens + result.output_tokens > limits.max_total_tokens:
            result.stop_reason = "token_limit"
            break

        model_started = time.monotonic()
        try:
            turn = model.next_turn(system, messages, tools)
        except ModelError as exc:
            _model_call(model.name, run_id, "error", model_started)
            result.status, result.stop_reason = FAILED, "model_error"
            result.answer = f"The language model could not be reached ({exc}). Nothing was changed."
            return _finish(result)
        _model_call(model.name, run_id, "ok", model_started, turn.input_tokens, turn.output_tokens)

        result.input_tokens += turn.input_tokens
        result.output_tokens += turn.output_tokens
        messages.append({"role": "assistant", "text": turn.text, "tool_calls": [c.as_dict() for c in turn.tool_calls]})

        if not turn.tool_calls:
            result.status = AWAITING_APPROVAL if result.proposal_id else COMPLETED
            result.stop_reason = "answered"
            result.answer = turn.text or ""
            return _finish(result)

        stop: str | None = None
        for call in turn.tool_calls:
            if cancelled():
                return _cancel(result)
            # The time limit is also checked before every tool call, not only
            # before model turns, so a turn that asks for many tools cannot run
            # far past it. Calls not started are simply not made.
            if clock() > deadline:
                stop = "time_limit"
                break
            started = clock()
            tool = TOOLS.get(call.name)
            outcome_label, error_code, content, is_error = "ok", None, "", False

            if tool is None:
                # Includes any attempt to call something like "approve".
                outcome_label, error_code, is_error = "rejected", "unknown_tool", True
                content = json.dumps({"error": {"code": "unknown_tool",
                                                "message": f"There is no tool named {call.name!r}. "
                                                           f"Available: {', '.join(TOOLS)}"}})
            else:
                parsed: ToolInput | str = parse_arguments(tool, call.arguments)
                if isinstance(parsed, str):
                    outcome_label, error_code, is_error = "rejected", "invalid_arguments", True
                    content = json.dumps({"error": {"code": "invalid_arguments", "message": parsed}})
                elif call.name in PROJECT_TOOLS and getattr(parsed, "project_key", "").upper() in ambiguous:
                    # The model picked one of several matches instead of asking.
                    outcome_label, error_code, is_error = "rejected", "ambiguous_project", True
                    content = json.dumps({"error": {
                        "code": "ambiguous_project",
                        "message": f"These projects all match: {', '.join(sorted(ambiguous))}. "
                                   "Ask the user which one they mean with ask_user.",
                    }})
                elif call.name in PROJECT_TOOLS and getattr(parsed, "trello_list_id", None) in unchosen_lists:
                    # The model picked one of the user's lists instead of asking.
                    outcome_label, error_code, is_error = "rejected", "trello_list_not_chosen", True
                    content = json.dumps({"error": {
                        "code": "trello_list_not_chosen",
                        "message": "The user has several Trello lists and has not chosen one. "
                                   "Ask the user which one with ask_user.",
                    }})
                else:
                    call_number += 1
                    outcome = tool.run(api, parsed, f"agent:{run_id}:{call_number}")
                    content, is_error = outcome.content, not outcome.ok
                    outcome_label = "ok" if outcome.ok else "error"
                    error_code = outcome.error_code
                    if outcome.workflow_id:
                        result.workflow_ids.append(outcome.workflow_id)
                    if outcome.proposal_id and tool.side_effects == "creates_proposal":
                        result.proposal_id = outcome.proposal_id
                    if outcome.question:
                        result.question = outcome.question
                        stop = "clarification"
                    if outcome.fatal:
                        stop = "unauthenticated"
                    if len(outcome.matches) > 1:
                        ambiguous.update(key.upper() for key in outcome.matches)
                    unchosen_lists.update(outcome.list_choices)

            entry = TraceEntry(
                step=step, tool=call.name, arguments_digest=_digest(call.arguments),
                outcome=outcome_label, error_code=error_code,
                latency_ms=int((clock() - started) * 1000),
            )
            result.trace.append(entry)
            _tool_call(entry, run_id)
            messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                             "content": content, "is_error": is_error})

        if stop == "time_limit":
            result.stop_reason = "time_limit"
            break
        if stop == "clarification":
            result.status, result.stop_reason = AWAITING_CLARIFICATION, "clarification"
            result.answer = result.question or ""
            return _finish(result)
        if stop == "unauthenticated":
            result.status, result.stop_reason = FAILED, "unauthenticated"
            result.answer = "Your sign-in is no longer valid. Sign in again and retry. Nothing was changed."
            return _finish(result)

    # A limit stopped the run before the model answered.
    result.status = AWAITING_APPROVAL if result.proposal_id else STOPPED
    result.answer = f"I stopped before finishing ({result.stop_reason.replace('_', ' ')})."
    return _finish(result)


def _model_call(model: str, run_id: str, outcome: str, started: float,
                input_tokens: int = 0, output_tokens: int = 0) -> None:
    seconds = time.monotonic() - started
    catalog.LLM_CALLS.inc(model=model, outcome=outcome)
    catalog.LLM_DURATION.observe(seconds, model=model)
    # Only what the provider reported. A provider that reports nothing adds 0
    # here, and the run's usage shows it.
    if input_tokens:
        catalog.LLM_TOKENS.inc(input_tokens, model=model, direction="input")
    if output_tokens:
        catalog.LLM_TOKENS.inc(output_tokens, model=model, direction="output")
    events.emit("agent", "llm_call_finished", run_id=run_id, model=model, outcome=outcome,
                duration_ms=int(seconds * 1000), input_tokens=input_tokens, output_tokens=output_tokens)


def _tool_call(entry: TraceEntry, run_id: str) -> None:
    tool = entry.tool if entry.tool in TOOLS else "unknown"
    catalog.TOOL_CALLS.inc(tool=tool, outcome=entry.outcome)
    if entry.outcome != "rejected":
        catalog.TOOL_DURATION.observe(entry.latency_ms / 1000, tool=tool)
    events.emit("agent", "tool_call_finished", run_id=run_id, tool=tool, outcome=entry.outcome,
                error_code=entry.error_code, duration_ms=entry.latency_ms)


def _cancel(result: AgentResult) -> AgentResult:
    """Stop for the user's cancel, and say exactly what had already run."""
    result.status, result.stop_reason = CANCELLED, "cancelled"
    done = [t for t in result.trace if t.outcome in ("ok", "error")]
    if done:
        ran = "; ".join(f"{t.tool} ({t.outcome})" for t in done)
        result.answer = f"Cancelled. Before you cancelled, these steps ran: {ran}. Nothing else will run."
    else:
        result.answer = "Cancelled before any step ran. Nothing was changed."
    return _finish(result)


def _finish(result: AgentResult) -> AgentResult:
    # The proposal line comes from the API's answer, not the model's text, so
    # the user always sees it even if the model forgot to mention it.
    # A cancelled run's proposal is withdrawn by the service, which adds its own line.
    if result.proposal_id and result.status != CANCELLED:
        result.answer = (
            f"{result.answer}\n\nProposal {result.proposal_id} is waiting for your approval. "
            "Nothing has been saved yet."
        ).strip()
    # A token count, never a token: the credential-in-log rule matches the word.
    logger.info(  # nosemgrep
        "agent_run status=%s stop=%s steps=%s tools=%s tokens=%s",
        result.status, result.stop_reason, result.steps, len(result.trace),
        result.input_tokens + result.output_tokens,
    )
    return result
