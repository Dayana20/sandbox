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
from datetime import datetime, timedelta, timezone
from typing import Any

from app.observability import catalog, events

from services.agent.api_client import ApiError, ExecutionApi
from services.agent.loop import (
    AWAITING_APPROVAL,
    AWAITING_CLARIFICATION,
    CANCELLED,
    AgentResult,
    RunLimits,
    run_agent,
)
from services.agent.model import Model
from services.agent.store import INTERRUPTED, RunStore, StoredRun


class RunNotFound(Exception):
    pass


class RunNotOpen(Exception):
    """A follow-up message for a run that is not waiting for the user."""


class RunFinished(Exception):
    """A cancel for a run that has already ended."""

    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


RUNNING = "running"

# How long a "running" run may go without a heartbeat before it is treated as
# interrupted. A working run sends one before every model call and every tool
# call, so the longest silence is one step: a model call (one 30 s timeout) or
# a tool, which makes at most three API calls (project check, workflow,
# proposal), each with the 30 s timeout. The app sets it from the settings
# (3 x request timeout + 60 s margin = 150 s by default).
STALE_AFTER = timedelta(seconds=150)

INTERRUPTED_ANSWERS = {
    INTERRUPTED: ("This run was interrupted before it finished: the agent restarted or its database was "
                  "unavailable. It was not run again, and nothing more will happen. Steps it had already "
                  "started may have completed, so if you asked to prepare a review, check your waiting "
                  "proposals before asking again. Start a new request to try again."),
    CANCELLED: ("Cancelled. The run had been interrupted (the agent restarted or its database was unavailable) "
                "before it could stop on its own, and nothing more will happen. Check your waiting proposals "
                "before asking again."),
}


def _settle(store: RunStore, run: StoredRun, stale_after: timedelta) -> StoredRun:
    """
        A run still "running" long after any live run would have ended was cut
        off by a crash or an outage. It is marked interrupted (or cancelled, if
        the user asked), never run again: a step it started may have created a
        workflow or a proposal, and repeating it could repeat that.
    """
    if run.status != RUNNING:
        return run
    stale_before = datetime.now(timezone.utc) - stale_after
    if store.interrupt_if_stale(run.id, stale_before, INTERRUPTED_ANSWERS):
        settled = store.get(run.id, run.user_id) or run
        catalog.AGENT_RUNS_FINISHED.inc(outcome=settled.status, stop_reason="interrupted")
        events.emit("agent", "run_interrupted", run_id=run.id, outcome=settled.status)
        return settled
    return run


def _load(store: RunStore, run_id: str, user_id: str, stale_after: timedelta) -> StoredRun | None:
    run = store.get(run_id, user_id)
    return None if run is None else _settle(store, run, stale_after)


def settle_stale_runs(store: RunStore, stale_after: timedelta = STALE_AFTER) -> int:
    """At startup: end every run that a crash left running. Returns how many."""
    stale_before = datetime.now(timezone.utc) - stale_after
    settled = 0
    for run_id in store.stale_running(stale_before):
        if store.interrupt_if_stale(run_id, stale_before, INTERRUPTED_ANSWERS):
            settled += 1
            catalog.AGENT_RUNS_FINISHED.inc(outcome=INTERRUPTED, stop_reason="interrupted")
            events.emit("agent", "run_interrupted", run_id=run_id, outcome=INTERRUPTED)
    return settled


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
        "cancel_requested": run.cancel_requested,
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
    if not store.save(run):
        # The run was declared stuck and settled while this process was still
        # working. The settled record stands; the user sees it, not this result.
        return store.get(run.id, run.user_id) or run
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


def find_run(store: RunStore, api: ExecutionApi, client_request_id: str,
             stale_after: timedelta = STALE_AFTER) -> dict[str, Any] | None:
    """
        The caller's existing run for this client_request_id, or None. Checked
        before admission, so a retry of an accepted request gets its run back
        even when every slot is busy or the agent is paused: it is a read, not
        new work.
    """
    user_id = api.whoami()
    run = _load(store, run_id_for(user_id, client_request_id), user_id, stale_after)
    if run is None:
        return None
    catalog.AGENT_DUPLICATES.inc(entrypoint="new")
    events.emit("agent", "run_retry_returned_existing", run_id=run.id)
    return view(run)


def start_run(
    store: RunStore, api: ExecutionApi, model: Model, message: str, limits: RunLimits,
    client_request_id: str | None = None, stale_after: timedelta = STALE_AFTER,
) -> tuple[dict[str, Any], bool]:
    """Returns the run and whether it was created now (False for a retry)."""
    user_id = api.whoami()  # 401 here means the caller is not signed in
    run_id = run_id_for(user_id, client_request_id)
    existing = _load(store, run_id, user_id, stale_after)
    if existing is not None:
        # A retry: the run is not counted or run again.
        catalog.AGENT_DUPLICATES.inc(entrypoint="new")
        events.emit("agent", "run_retry_returned_existing", run_id=run_id)
        return view(existing), False
    run = StoredRun(
        id=run_id, user_id=user_id, status=RUNNING, stop_reason="", messages=[], trace=[],
        proposal_id=None, workflow_ids=[], tool_calls=0, model=model.name,
        prompt_version="", tool_version="", input_tokens=0, output_tokens=0,
    )
    # Saved before any work, so the run can be read and cancelled while it works.
    store.save(run)
    started = time.monotonic()
    catalog.AGENT_RUNS_STARTED.inc(entrypoint="new")
    events.emit("agent", "run_started", run_id=run.id, entrypoint="new", model=model.name)
    result = run_agent(model, api, message, run.id, limits=limits,
                       cancelled=lambda: store.heartbeat(run.id))
    settled = _settled_meanwhile(store, run)
    if settled is not None:
        return view(settled), True
    _withdraw_if_cancelled(api, result)
    saved = _save(store, run, result, 0)
    if saved.status != result.status:
        # Settled meanwhile, and already counted as interrupted: not counted twice.
        return view(saved), True
    _record(run.id, "new", result, started)
    return view(run, result.answer), True


def continue_run(
    store: RunStore, api: ExecutionApi, model: Model, run_id: str, message: str, limits: RunLimits,
    stale_after: timedelta = STALE_AFTER,
) -> dict[str, Any]:
    user_id = api.whoami()
    run = _load(store, run_id, user_id, stale_after)
    if run is None:
        raise RunNotFound(run_id)
    # Only a run that asked the user something takes a follow-up. A finished
    # run is not silently reopened; the client starts a new one.
    if run.status != AWAITING_CLARIFICATION:
        raise RunNotOpen(run_id)
    run.status = RUNNING
    store.save(run)
    started = time.monotonic()
    catalog.AGENT_RUNS_STARTED.inc(entrypoint="follow_up")
    events.emit("agent", "run_started", run_id=run.id, entrypoint="follow_up", model=model.name)
    result = run_agent(model, api, message, run.id, history=run.messages, limits=limits,
                       first_call_number=run.tool_calls, cancelled=lambda: store.heartbeat(run.id))
    settled = _settled_meanwhile(store, run)
    if settled is not None:
        return view(settled)
    _withdraw_if_cancelled(api, result)
    saved = _save(store, run, result, run.tool_calls)
    if saved.status != result.status:
        return view(saved)
    _record(run.id, "follow_up", result, started)
    return view(run, result.answer)


def _settled_meanwhile(store: RunStore, run: StoredRun) -> StoredRun | None:
    """
        The stored run, if another request settled it as interrupted while this
        process was working (the heartbeat then stopped the loop). That record
        stands and was already counted; its proposal, if any, is left for the
        user to decide, as the interrupted answer says.
    """
    current = store.get(run.id, run.user_id)
    if current is not None and current.stop_reason == "interrupted":
        return current
    return None


def _withdraw_if_cancelled(api: ExecutionApi, result: AgentResult) -> None:
    """
        A proposal made before the cancel is withdrawn (its workflow is
        cancelled in the API), so it cannot be approved later by mistake. If
        the user already decided it, that decision stands and is reported.
    """
    if result.status != CANCELLED or not result.proposal_id:
        return
    try:
        workflow_id = str(api.get_proposal(result.proposal_id).get("workflow_id"))
        api.cancel_workflow(workflow_id)
        line = f"Proposal {result.proposal_id} was withdrawn. Nothing was saved."
    except ApiError as exc:
        line = f"Proposal {result.proposal_id} could not be withdrawn ({exc.code}); check it before approving anything."
    result.answer = f"{result.answer}\n\n{line}"


def cancel_run(store: RunStore, api: ExecutionApi, run_id: str,
               stale_after: timedelta = STALE_AFTER) -> dict[str, Any]:
    """
        Cancel a run. A run that is working stops before its next model or
        tool call; one waiting for the user's answer ends now; one that a
        crash left running ends now as cancelled. A run that has already ended
        cannot be cancelled: a waiting proposal is rejected in the CLI or
        Slack instead.
    """
    user_id = api.whoami()
    run = store.get(run_id, user_id)
    if run is None:
        raise RunNotFound(run_id)
    if run.status == RUNNING:
        # Record the cancel first, so a stuck run settles as cancelled.
        store.request_cancel(run.id, user_id)
        run = _settle(store, store.get(run_id, user_id) or run, stale_after)
    if run.status == CANCELLED:
        return view(run)
    if run.status == AWAITING_CLARIFICATION:
        run.status, run.stop_reason, run.cancel_requested = CANCELLED, "cancelled", True
        run.messages = run.messages + [{"role": "assistant", "tool_calls": [],
                                        "text": "Cancelled. Nothing else will run."}]
        store.save(run)
        catalog.AGENT_RUNS_FINISHED.inc(outcome=CANCELLED, stop_reason="cancelled")
        events.emit("agent", "run_cancelled", run_id=run.id, outcome=CANCELLED)
        return view(run)
    if run.status != RUNNING:
        raise RunFinished(run.status)
    store.request_cancel(run.id, user_id)
    events.emit("agent", "run_cancel_requested", run_id=run.id)
    run.cancel_requested = True
    return view(run, "Cancel requested. The run stops before its next step; read the run for what had already happened.")


def get_run(store: RunStore, api: ExecutionApi, run_id: str, stale_after: timedelta = STALE_AFTER) -> dict[str, Any]:
    user_id = api.whoami()
    run = _load(store, run_id, user_id, stale_after)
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


__all__ = ["AWAITING_APPROVAL", "STALE_AFTER", "ApiError", "RunFinished", "RunNotFound", "RunNotOpen", "cancel_run",
           "continue_run", "find_run", "get_run", "settle_stale_runs", "start_run", "view"]
