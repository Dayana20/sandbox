"""
    What the HTTP routes do, without FastAPI, so it can be tested directly.

    start_run and continue_run resolve the caller through the execution API
    (GET /v1/whoami with the caller's own token), run the loop, and save the
    run. The caller's identity never comes from the request body or the model.
"""

import hashlib
import os
import time
import uuid
from typing import Any

from app.observability import catalog, events

from services.agent.api_client import ApiError, ExecutionApi
from services.agent.loop import AWAITING_CLARIFICATION, AgentResult, RunLimits, run_agent
from services.agent.model import Model
from services.agent.store import RunStore, StoredRun


class RunNotFound(Exception):
    pass


class RunNotOpen(Exception):
    """A follow-up message for a run that is not waiting for the user."""


def view(run: StoredRun, answer: str | None = None, proposal_status: str | None = None) -> dict[str, Any]:
    """What a client sees: status, answer, the proposal waiting for approval, usage."""
    if answer is None:
        answer = next(
            (m.get("text") for m in reversed(run.messages) if m["role"] == "assistant" and m.get("text")),
            "",
        ) or ""
        if run.proposal_id and proposal_status in (None, "awaiting_approval"):
            answer = (f"{answer}\n\nProposal {run.proposal_id} is waiting for your approval. "
                      "Nothing has been saved yet.").strip()
        elif run.proposal_id:
            answer = f"{answer}\n\nProposal {run.proposal_id} is now {proposal_status}.".strip()
    return {
        "run_id": run.id,
        "status": run.status,
        "stop_reason": run.stop_reason,
        "answer": answer,
        "proposal_id": run.proposal_id,
        # The proposal's live status from the execution API, when known.
        "proposal_status": proposal_status,
        "workflow_ids": run.workflow_ids,
        "steps": run.trace,
        "usage": {"input_tokens": run.input_tokens, "output_tokens": run.output_tokens},
        "model": run.model,
        "prompt_version": run.prompt_version,
        "tool_version": run.tool_version,
    }


def _save(store: RunStore, run: StoredRun, result: AgentResult, calls_before: int) -> StoredRun:
    run.status = result.status
    run.stop_reason = result.stop_reason
    run.messages = result.messages
    run.trace = run.trace + [t.as_dict() for t in result.trace]
    run.proposal_id = result.proposal_id or run.proposal_id
    run.workflow_ids = run.workflow_ids + result.workflow_ids
    run.tool_calls = calls_before + sum(1 for t in result.trace if t.outcome in ("ok", "error"))
    run.model = result.model
    run.prompt_version = result.prompt_version
    run.tool_version = result.tool_version
    run.input_tokens += result.input_tokens
    run.output_tokens += result.output_tokens
    store.save(run)
    return run


def prices() -> tuple[float, float] | None:
    """
        USD per million input and output tokens, from AGENT_PRICE_INPUT_PER_MTOK
        and AGENT_PRICE_OUTPUT_PER_MTOK (copied from the provider's price page;
        note the date in docs/OBSERVABILITY.md). None when not set: the cost is
        then unknown, not zero.
    """
    try:
        price_in = os.getenv("AGENT_PRICE_INPUT_PER_MTOK")
        price_out = os.getenv("AGENT_PRICE_OUTPUT_PER_MTOK")
        if price_in and price_out:
            return float(price_in), float(price_out)
    except ValueError:
        pass
    return None


def _record(run_id: str, entrypoint: str, result: AgentResult, started: float) -> None:
    """One terminal outcome per message handled, with its time and estimated cost."""
    seconds = time.monotonic() - started
    catalog.AGENT_RUNS_FINISHED.inc(outcome=result.status, stop_reason=result.stop_reason or "none")
    catalog.AGENT_RUN_DURATION.observe(seconds, outcome=result.status)
    price = prices()
    catalog.LLM_PRICE_KNOWN.set(1 if price else 0, model=result.model or "none")
    if price:
        cost = result.input_tokens / 1e6 * price[0] + result.output_tokens / 1e6 * price[1]
        catalog.LLM_COST.inc(cost, model=result.model or "none")
    events.emit("agent", "run_finished", run_id=run_id, entrypoint=entrypoint, outcome=result.status,
                error_code=result.stop_reason, proposal_id=result.proposal_id, steps=result.steps,
                tool_calls=len(result.trace), input_tokens=result.input_tokens,
                output_tokens=result.output_tokens, duration_ms=int(seconds * 1000))


def run_id_for(user_id: str, client_request_id: str | None) -> str:
    """
        A client that retries the same request (a CLI retry, a Slack event
        delivered twice) sends the same client_request_id and gets the same
        run back instead of a second one.
    """
    if client_request_id is None:
        return f"run_{uuid.uuid4().hex}"
    digest = hashlib.sha256(f"{user_id}\n{client_request_id}".encode()).hexdigest()
    return f"run_{digest[:32]}"


def start_run(
    store: RunStore, api: ExecutionApi, model: Model, message: str, limits: RunLimits,
    client_request_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Returns the run and whether it was created now (False for a retry)."""
    user_id = api.whoami()  # 401 here means the caller is not signed in
    run_id = run_id_for(user_id, client_request_id)
    existing = store.get(run_id, user_id)
    if existing is not None:
        # A retry: the run is not counted or run again.
        catalog.AGENT_DUPLICATES.inc(entrypoint="new")
        events.emit("agent", "run_retry_returned_existing", run_id=run_id)
        return view(existing), False
    run = StoredRun(
        id=run_id, user_id=user_id, status="running", stop_reason="", messages=[], trace=[],
        proposal_id=None, workflow_ids=[], tool_calls=0, model=model.name,
        prompt_version="", tool_version="", input_tokens=0, output_tokens=0,
    )
    started = time.monotonic()
    catalog.AGENT_RUNS_STARTED.inc(entrypoint="new")
    events.emit("agent", "run_started", run_id=run.id, entrypoint="new", model=model.name)
    result = run_agent(model, api, message, run.id, limits=limits)
    _save(store, run, result, 0)
    _record(run.id, "new", result, started)
    return view(run, result.answer), True


def continue_run(
    store: RunStore, api: ExecutionApi, model: Model, run_id: str, message: str, limits: RunLimits,
) -> dict[str, Any]:
    user_id = api.whoami()
    run = store.get(run_id, user_id)
    if run is None:
        raise RunNotFound(run_id)
    # Only a run that asked the user something takes a follow-up. A finished
    # run is not silently reopened; the client starts a new one.
    if run.status != AWAITING_CLARIFICATION:
        raise RunNotOpen(run_id)
    started = time.monotonic()
    catalog.AGENT_RUNS_STARTED.inc(entrypoint="follow_up")
    events.emit("agent", "run_started", run_id=run.id, entrypoint="follow_up", model=model.name)
    result = run_agent(model, api, message, run.id, history=run.messages, limits=limits,
                       first_call_number=run.tool_calls)
    _save(store, run, result, run.tool_calls)
    _record(run.id, "follow_up", result, started)
    return view(run, result.answer)


def get_run(store: RunStore, api: ExecutionApi, run_id: str) -> dict[str, Any]:
    run = store.get(run_id, api.whoami())
    if run is None:
        raise RunNotFound(run_id)
    status = None
    if run.proposal_id:
        # The user may have approved or rejected it since, in the CLI or Slack.
        try:
            status = str(api.get_proposal(run.proposal_id).get("status"))
        except ApiError:
            status = None
    return view(run, proposal_status=status)


__all__ = ["ApiError", "RunNotFound", "RunNotOpen", "continue_run", "get_run", "start_run", "view"]
