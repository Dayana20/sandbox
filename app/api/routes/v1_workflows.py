"""
    Fixed workflows (C1) and proposals/approvals (C5) for the Project Review
    Agent. The CLI calls these directly; the agent service calls them on the
    user's behalf. The acting user always comes from get_api_user, never
    from the request body.
"""

from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any, Literal

from calendar_contract import CalendarService
from fastapi import APIRouter, Depends, Request, Response
from issue_tracker_contract import IssueProvider
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.responses import error_responses
from app.auth.deps import CurrentUser, get_api_user
from app.db.models import Proposal, Workflow
from app.db.session import get_db
from app.errors import InvalidRequestError, WritesPausedError
from app.observability import catalog, controls
from app.dependencies import get_document_storage
from app.integrations.calendar import get_calendar_service
from app.integrations.issue_tracker import get_issue_provider
from app.providers.base import DocumentStorage
from app.workflows import engine, review

router = APIRouter(prefix="/v1", tags=["workflows"])


# Providers are built only when a step needs them, so a partner that is not
# configured shows up as that step's error instead of failing the request.
def storage_factory() -> Callable[[], DocumentStorage]:
    return get_document_storage


def calendar_factory() -> Callable[[], CalendarService]:
    return get_calendar_service


def issues_factory() -> Callable[[], IssueProvider]:
    return get_issue_provider


class WorkflowRequest(BaseModel):
    scenario: Literal["prepare_project_review", "review_readiness"]
    inputs: dict[str, Any]
    idempotency_key: str = Field(min_length=1, max_length=128)


class StepOut(BaseModel):
    name: str
    status: str
    error: dict[str, Any] | None = None


class WorkflowOut(BaseModel):
    workflow_id: str
    scenario: str
    status: str
    steps: list[StepOut]
    proposal_id: str | None
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    created_at: datetime


class ProposalOut(BaseModel):
    proposal_id: str
    workflow_id: str | None
    status: str
    version: int
    proposal_hash: str
    # The exact change that approval would make: target paths, full document
    # content and meeting times.
    payload: dict[str, Any]
    expires_at: datetime
    outcome: dict[str, Any] | None


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    proposal_version: int
    proposal_hash: str = Field(min_length=64, max_length=64)


def workflow_out(db: Session, workflow: Workflow) -> WorkflowOut:
    proposal = engine.proposal_of(db, workflow)
    return WorkflowOut(
        workflow_id=workflow.id,
        scenario=workflow.scenario,
        status=workflow.status,
        steps=[StepOut(name=s.name, status=s.status, error=s.error) for s in engine.steps_of(db, workflow)],
        proposal_id=proposal.id if proposal else None,
        result=workflow.result,
        error=workflow.error,
        created_at=workflow.created_at,
    )


def proposal_out(proposal: Proposal) -> ProposalOut:
    return ProposalOut(
        proposal_id=proposal.id,
        workflow_id=proposal.workflow_id,
        status=proposal.status,
        version=proposal.version,
        proposal_hash=proposal.payload_hash,
        payload=proposal.payload,
        expires_at=proposal.expires_at,
        outcome=proposal.outcome,
    )


def request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@router.post("/workflows", status_code=201, responses=error_responses(400, 401, 409))
def start_workflow(
    body: WorkflowRequest,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(get_api_user),
    db: Session = Depends(get_db),
    storage: Callable[[], DocumentStorage] = Depends(storage_factory),
    calendar: Callable[[], CalendarService] = Depends(calendar_factory),
    issues: Callable[[], IssueProvider] = Depends(issues_factory),
) -> WorkflowOut:
    '''
    Run a fixed workflow. Read steps run now; prepare_project_review ends
    awaiting approval of a proposal, review_readiness ends with its result.
    Repeating the same idempotency_key returns the first workflow (200).
    '''
    user_issues: Callable[[], review.IssueReader] = issues
    if request.app.state.production_slack_sign_in or (
        request.app.state.user_trello_workflows and "trello_list_id" in body.inputs
    ):
        from app.integrations.user_trello import LIST_ID, UserTrelloList

        store = request.app.state.user_connection_store
        list_id = body.inputs.get("trello_list_id")
        if not isinstance(list_id, str) or not LIST_ID.fullmatch(list_id):
            raise InvalidRequestError("Select a valid Trello list ID.")
        user_issues = partial(UserTrelloList, store, user.id, list_id)
    if request.app.state.production_slack_sign_in:
        from app.auth.provider_clients import user_dropbox_storage
        from app.integrations.user_calendar import UserGoogleCalendar

        store = request.app.state.user_connection_store
        storage = partial(user_dropbox_storage, store, user.id)
        calendar = partial(UserGoogleCalendar, store, user.id)
    elif (
        request.app.state.user_trello_workflows
        and body.scenario == "review_readiness"
        and "trello_list_id" in body.inputs
    ):
        from app.auth.provider_clients import user_dropbox_storage

        storage = partial(user_dropbox_storage, request.app.state.user_connection_store, user.id)
    workflow, created = engine.start_workflow(
        db, user.id, body.scenario, body.inputs, body.idempotency_key,
        storage, calendar, user_issues, request_id(request),
    )
    if not created:
        response.status_code = 200
    return workflow_out(db, workflow)


@router.get("/workflows/{workflow_id}", responses=error_responses(401, 404))
def get_workflow(
    workflow_id: str,
    user: CurrentUser = Depends(get_api_user),
    db: Session = Depends(get_db),
) -> WorkflowOut:
    return workflow_out(db, engine.get_workflow(db, user.id, workflow_id))


@router.post("/workflows/{workflow_id}/cancel", responses=error_responses(401, 404, 409))
def cancel_workflow(
    workflow_id: str,
    request: Request,
    user: CurrentUser = Depends(get_api_user),
    db: Session = Depends(get_db),
) -> WorkflowOut:
    '''Cancel a workflow that is waiting for approval. Completed writes are not undone.'''
    return workflow_out(db, engine.cancel_workflow(db, user.id, workflow_id, request_id(request)))


@router.get("/proposals/{proposal_id}", responses=error_responses(401, 404))
def get_proposal(
    proposal_id: str,
    user: CurrentUser = Depends(get_api_user),
    db: Session = Depends(get_db),
) -> ProposalOut:
    return proposal_out(engine.get_proposal(db, user.id, proposal_id))


@router.post("/proposals/{proposal_id}/decision", responses=error_responses(400, 401, 404, 409, 503))
def decide(
    proposal_id: str,
    body: DecisionRequest,
    request: Request,
    user: CurrentUser = Depends(get_api_user),
    db: Session = Depends(get_db),
    storage: Callable[[], DocumentStorage] = Depends(storage_factory),
    calendar: Callable[[], CalendarService] = Depends(calendar_factory),
) -> ProposalOut:
    '''
    Approve or reject the exact proposal version. Approval executes each action
    once, verifies it by reading it back, and records the outcome. Repeating
    the same decision returns the recorded result.
    '''
    # The operator's stop switch for risky writes. Checked here, where the
    # write starts, so no client or model can get around it. The proposal is
    # left as it is: the user can approve it after writes resume. Rejecting
    # writes nothing, so it still works.
    if body.decision == "approve" and controls.writes_paused():
        catalog.DECISIONS.inc(decision="approve", outcome="paused")
        raise WritesPausedError(
            "Saving is paused by the operator. Nothing was changed; approve again once it resumes."
        )
    if request.app.state.production_slack_sign_in:
        from app.auth.provider_clients import user_dropbox_storage
        from app.integrations.user_calendar import UserGoogleCalendar

        store = request.app.state.user_connection_store
        storage = partial(user_dropbox_storage, store, user.id)
        calendar = partial(UserGoogleCalendar, store, user.id)
    proposal = engine.decide(
        db, user.id, proposal_id, body.decision, body.proposal_version, body.proposal_hash,
        storage, calendar, request_id(request),
    )
    catalog.DECISIONS.inc(decision=body.decision, outcome=proposal.status)
    return proposal_out(proposal)
