"""
    Runs workflows and executes approved proposals, with all state in the
    database (HW3-04, HW3-05, C5).

    Rules this module guarantees:
    - Every query is scoped to the acting user; another user's id is "not found".
    - The same idempotency key returns the same workflow; a different request
      with that key is refused.
    - A proposal executes at most once, and only after an approval that names
      its exact version and hash, before it expires.
    - A write is verified by reading it back. A write whose result is unknown
      is reconciled against the provider, never retried blindly.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import timedelta, timezone
from typing import Any

from calendar_contract import CalendarService, CreateEvent
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.auth.errors import AuthError
from app.db.models import (
    Approval,
    AuditEvent,
    Proposal,
    TrackedEvent,
    User,
    Workflow,
    WorkflowStep,
    new_id,
    utcnow,
)
from app.errors import (
    FileConflictError,
    FileNotFoundError,
    InvalidRequestError,
    ProviderError,
    StorageError,
)
from app.observability import providers as provider_metrics
from app.observability.events import Stopwatch
from app.providers.base import DocumentStorage
from app.workflows import review

logger = logging.getLogger(__name__)

SCENARIO_STEPS = {
    "prepare_project_review": ["read_storage", "read_issues", "read_calendar"],
    "review_readiness": ["read_storage", "read_issues", "read_calendar"],
}


def digest(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def error_body(exc: Exception) -> dict[str, Any]:
    """The HW1 error code plus whether trying again could help. No provider text."""
    # Imported here: app.main imports the routes, which import this module.
    from app.main import ERRORS

    if isinstance(exc, AuthError):
        status, code, message = exc.status_code, exc.code, exc.message
    elif isinstance(exc, StorageError):
        status, code = ERRORS.get(type(exc), (502, "provider_error"))
        message = str(exc)
    else:
        status, code, message = 502, "provider_error", "Unexpected failure"
    return {"code": code, "status": status, "message": message, "retryable": isinstance(exc, ProviderError)}


def ensure_user(db: Session, user_id: str) -> None:
    if db.get(User, user_id) is None:
        db.add(User(id=user_id))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # created by a concurrent request


def audit(db: Session, user_id: str, action: str, target: str, outcome: str, request_id: str | None) -> None:
    db.add(AuditEvent(user_id=user_id, action=action, target=target, outcome=outcome, request_id=request_id))


# --- workflows -----------------------------------------------------------------


def get_workflow(db: Session, user_id: str, workflow_id: str) -> Workflow:
    workflow = db.scalar(select(Workflow).where(Workflow.id == workflow_id, Workflow.user_id == user_id))
    if workflow is None:
        raise FileNotFoundError("Workflow not found")
    return workflow


def steps_of(db: Session, workflow: Workflow) -> list[WorkflowStep]:
    return list(db.scalars(select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id).order_by(WorkflowStep.ordinal)))


def proposal_of(db: Session, workflow: Workflow) -> Proposal | None:
    return db.scalar(select(Proposal).where(Proposal.workflow_id == workflow.id))


def start_workflow(
    db: Session,
    user_id: str,
    scenario: str,
    inputs: dict[str, Any],
    idempotency_key: str,
    storage: Callable[[], DocumentStorage],
    calendar: Callable[[], CalendarService],
    issues: Callable[[], review.IssueReader],
    request_id: str | None = None,
) -> tuple[Workflow, bool]:
    """Return (workflow, created). A repeated request returns the first workflow."""
    if not idempotency_key or len(idempotency_key) > 128:
        raise InvalidRequestError("idempotency_key must be 1-128 characters")
    clean = review.validate_inputs(scenario, inputs)
    request_digest = digest({"scenario": scenario, "inputs": clean})

    ensure_user(db, user_id)
    existing = db.scalar(select(Workflow).where(Workflow.user_id == user_id, Workflow.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.request_digest != request_digest:
            raise FileConflictError("idempotency_key was already used for a different request")
        return existing, False

    workflow = Workflow(
        id=new_id("wf"),
        user_id=user_id,
        scenario=scenario,
        inputs=clean,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        status="running",
    )
    db.add(workflow)
    for ordinal, name in enumerate(SCENARIO_STEPS[scenario]):
        db.add(WorkflowStep(workflow_id=workflow.id, ordinal=ordinal, name=name, status="queued"))
    try:
        db.commit()
    except IntegrityError:
        # A concurrent request with the same key committed first.
        db.rollback()
        return start_workflow(db, user_id, scenario, inputs, idempotency_key, storage, calendar, issues, request_id)

    run_reads(db, workflow, storage, calendar, issues)
    if scenario == "prepare_project_review":
        finish_review(db, workflow)
    else:
        finish_readiness(db, workflow)
    audit(db, user_id, f"workflow.{scenario}", workflow.id, workflow.status, request_id)
    db.commit()
    return workflow, True


def run_reads(
    db: Session,
    workflow: Workflow,
    storage: Callable[[], DocumentStorage],
    calendar: Callable[[], CalendarService],
    issues: Callable[[], review.IssueReader],
) -> None:
    key = workflow.inputs["project_key"]
    tracked = list(db.scalars(
        select(TrackedEvent.event_id).where(TrackedEvent.user_id == workflow.user_id, TrackedEvent.project_key == key)
    ))
    readers: dict[str, Callable[[], dict[str, Any]]] = {
        "read_storage": lambda: review.read_notes(storage(), key),
        "read_issues": lambda: review.read_issues(issues(), key),
        "read_calendar": lambda: review.read_meetings(calendar(), tracked),
    }
    for step in steps_of(db, workflow):
        step.status = "running"
        db.commit()
        watch = Stopwatch()
        try:
            step.result = readers[step.name]()
            step.status = "completed"
        except Exception as exc:  # each step reports its own failure
            logger.warning("workflow_step_failed step=%s error=%s", step.name, type(exc).__name__)
            step.error = error_body(exc)
            step.status = "failed"
        provider_metrics.record_read(step.name, step.status == "completed", watch)
        db.commit()


def finish_readiness(db: Session, workflow: Workflow) -> None:
    results = {s.name: s.result for s in steps_of(db, workflow)}
    workflow.result = review.readiness(
        workflow.inputs["project_key"], results["read_storage"], results["read_issues"], results["read_calendar"]
    )
    failed = [name for name, value in results.items() if value is None]
    workflow.status = "partially_completed" if failed else "completed"
    workflow.completed_at = utcnow()


def finish_review(db: Session, workflow: Workflow) -> None:
    steps = steps_of(db, workflow)
    failed = [s for s in steps if s.status == "failed"]
    if failed:
        # A review built on missing reads would look complete but not be.
        workflow.status = "failed"
        workflow.error = {"step": failed[0].name, **(failed[0].error or {})}
        workflow.completed_at = utcnow()
        return

    results = {s.name: s.result or {} for s in steps}
    key, date = workflow.inputs["project_key"], workflow.inputs["review_date"]
    actions: list[dict[str, Any]] = [{
        "type": "storage.create",
        "path": review.review_path(key, date),
        "content": review.review_pack(key, date, results["read_storage"], results["read_issues"], results["read_calendar"]),
    }]
    meeting = workflow.inputs.get("schedule_meeting")
    if meeting is not None:
        actions.append({"type": "calendar.create", "title": f"{key} project review", **meeting})
    create_proposal(db, workflow, actions)
    workflow.status = "awaiting_approval"


def create_proposal(db: Session, workflow: Workflow, actions: list[dict[str, Any]]) -> Proposal:
    payload = {"project_key": workflow.inputs["project_key"], "actions": actions}
    proposal = Proposal(
        user_id=workflow.user_id,
        workflow_id=workflow.id,
        action="+".join(a["type"] for a in actions),
        payload=payload,
        version=1,
        payload_hash=digest(payload),
        status="awaiting_approval",
        expires_at=utcnow() + timedelta(seconds=settings.proposal_ttl_seconds),
    )
    db.add(proposal)
    return proposal


def cancel_workflow(db: Session, user_id: str, workflow_id: str, request_id: str | None = None) -> Workflow:
    """Stop a workflow that is waiting for approval. Completed writes are never undone."""
    workflow = get_workflow(db, user_id, workflow_id)
    if workflow.status == "cancelled":
        return workflow
    if workflow.status != "awaiting_approval":
        raise FileConflictError(f"Workflow is {workflow.status} and can no longer be cancelled")
    # Same claim as a decision, so cancel and approve cannot both win.
    claimed = db.execute(
        update(Proposal)
        .where(Proposal.workflow_id == workflow.id, Proposal.status == "awaiting_approval")
        .values(status="cancelled", decided_at=utcnow())
    ).rowcount  # type: ignore[attr-defined]
    if claimed != 1:
        db.rollback()
        db.refresh(workflow)
        raise FileConflictError(f"Workflow is {workflow.status} and can no longer be cancelled")
    workflow.status = "cancelled"
    workflow.completed_at = utcnow()
    audit(db, user_id, "workflow.cancel", workflow.id, "cancelled", request_id)
    db.commit()
    return workflow


# --- proposals -----------------------------------------------------------------


def get_proposal(db: Session, user_id: str, proposal_id: str) -> Proposal:
    proposal = db.scalar(select(Proposal).where(Proposal.id == proposal_id, Proposal.user_id == user_id))
    if proposal is None:
        raise FileNotFoundError("Proposal not found")
    return proposal


def decide(
    db: Session,
    user_id: str,
    proposal_id: str,
    decision: str,
    version: int,
    payload_hash: str,
    storage: Callable[[], DocumentStorage],
    calendar: Callable[[], CalendarService],
    request_id: str | None = None,
) -> Proposal:
    if decision not in ("approve", "reject"):
        raise InvalidRequestError("decision must be 'approve' or 'reject'")
    proposal = get_proposal(db, user_id, proposal_id)

    if version != proposal.version or payload_hash != proposal.payload_hash:
        raise FileConflictError("The proposal changed; review the current version and decide again")

    previous = db.scalar(select(Approval).where(Approval.proposal_id == proposal.id))
    if previous is not None:
        if previous.decision == decision:
            return proposal  # a repeated click returns the recorded result
        raise FileConflictError(f"The proposal was already {previous.decision}d")

    if proposal.status != "awaiting_approval":
        raise FileConflictError(f"The proposal is {proposal.status}")
    if proposal.expires_at.replace(tzinfo=proposal.expires_at.tzinfo or timezone.utc) < utcnow():
        db.execute(update(Proposal).where(Proposal.id == proposal.id, Proposal.status == "awaiting_approval").values(status="expired"))
        db.commit()
        raise FileConflictError("The proposal expired; run the workflow again")

    # Claim the proposal: exactly one request moves it out of awaiting_approval.
    target = "executing" if decision == "approve" else "rejected"
    claimed = db.execute(
        update(Proposal)
        .where(Proposal.id == proposal.id, Proposal.status == "awaiting_approval")
        .values(status=target, decided_at=utcnow())
    ).rowcount  # type: ignore[attr-defined]
    if claimed != 1:
        db.rollback()
        db.refresh(proposal)
        return proposal
    db.add(Approval(proposal_id=proposal.id, user_id=user_id, decision=decision, proposal_version=version, proposal_hash=payload_hash))
    db.commit()
    db.refresh(proposal)

    workflow = db.get(Workflow, proposal.workflow_id) if proposal.workflow_id else None
    if decision == "reject":
        if workflow is not None:
            workflow.status = "cancelled"
            workflow.result = {"saved": False, "reason": "rejected"}
            workflow.completed_at = utcnow()
        audit(db, user_id, "proposal.reject", proposal.id, "rejected", request_id)
        db.commit()
        return proposal

    execute(db, proposal, storage, calendar)
    if workflow is not None:
        workflow.status = {"verified_completed": "completed"}.get(proposal.status, proposal.status)
        workflow.result = proposal.outcome
        workflow.completed_at = utcnow()
    audit(db, user_id, "proposal.execute", proposal.id, proposal.status, request_id)
    db.commit()
    return proposal


def execute(
    db: Session,
    proposal: Proposal,
    storage: Callable[[], DocumentStorage],
    calendar: Callable[[], CalendarService],
) -> None:
    """Run each action once, verify it, and record the per-action outcome."""
    results: list[dict[str, Any]] = []
    for action in proposal.payload["actions"]:
        if any(r["status"] != "verified" for r in results):
            results.append({"type": action["type"], "status": "not_attempted"})
            continue
        watch = Stopwatch()
        try:
            if action["type"] == "storage.create":
                results.append(save_document(storage(), action["path"], action["content"]))
            elif action["type"] == "calendar.create":
                result = schedule_meeting(calendar(), action)
                if result["status"] == "verified":
                    db.add(TrackedEvent(user_id=proposal.user_id, project_key=proposal.payload["project_key"], event_id=result["id"]))
                results.append(result)
            else:
                continue
        except (AuthError, StorageError) as exc:
            results.append({"type": action["type"], "status": "failed", "error": error_body(exc)})
        provider_metrics.record_write(results[-1], watch)

    statuses = {r["status"] for r in results}
    if statuses == {"verified"}:
        proposal.status = "verified_completed"
    elif "unknown" in statuses:
        proposal.status = "uncertain"
    elif "verified" in statuses:
        proposal.status = "partially_completed"
    else:
        proposal.status = "failed"
    proposal.outcome = {"actions": results}
    proposal.executed_at = utcnow()


def save_document(storage: DocumentStorage, path: str, content: str) -> dict[str, Any]:
    data = content.encode()
    try:
        storage.upload(path, data)
    except FileConflictError:
        # Already there: ours from an earlier uncertain attempt if the bytes match.
        return reconcile_document(storage, path, data, conflict=True)
    except ProviderError:
        # The upload may or may not have happened. Look before deciding.
        return reconcile_document(storage, path, data, conflict=False)
    except StorageError as exc:
        return {"type": "storage.create", "status": "failed", "path": path, "error": error_body(exc)}
    return reconcile_document(storage, path, data, conflict=False)


def reconcile_document(storage: DocumentStorage, path: str, data: bytes, conflict: bool) -> dict[str, Any]:
    try:
        stored = storage.download(path)
        info = storage.get_metadata(path)
    except FileNotFoundError:
        return {"type": "storage.create", "status": "failed", "path": path, "error": {"code": "not_found", "message": "The document was not saved"}}
    except StorageError:
        return {"type": "storage.create", "status": "unknown", "path": path}
    if stored == data:
        return {"type": "storage.create", "status": "verified", "path": info.path, "id": info.id}
    message = "A different file already exists at this path" if conflict else "The saved file does not match"
    return {"type": "storage.create", "status": "failed", "path": path, "error": {"code": "conflict", "message": message}}


def schedule_meeting(calendar: CalendarService, action: dict[str, Any]) -> dict[str, Any]:
    try:
        request = CreateEvent(title=action["title"], start=action["start"], end=action["end"])
    except (ValidationError, ValueError):
        return {"type": "calendar.create", "status": "failed", "error": {"code": "invalid_request", "message": "Invalid meeting time"}}
    try:
        event = calendar.create(request)
    except ProviderError:
        # The calendar contract has no way to look the event up without its id.
        return {"type": "calendar.create", "status": "unknown"}
    except StorageError as exc:
        return {"type": "calendar.create", "status": "failed", "error": error_body(exc)}
    try:
        calendar.get(event.id)
    except (AuthError, StorageError):
        return {"type": "calendar.create", "status": "unknown", "id": event.id}
    return {"type": "calendar.create", "status": "verified", "id": event.id, "start": event.start, "end": event.end}
