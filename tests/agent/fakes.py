"""A fake execution API for the agent tests. No network, no database."""

from typing import Any

from services.agent.api_client import ApiError


def workflow(scenario: str, status: str = "completed", proposal_id: str | None = None,
             result: dict[str, Any] | None = None, workflow_id: str = "wf_1") -> dict[str, Any]:
    return {
        "workflow_id": workflow_id,
        "scenario": scenario,
        "status": status,
        "steps": [
            {"name": "read_storage", "status": "completed", "error": None},
            {"name": "read_issues", "status": "completed", "error": None},
            {"name": "read_calendar", "status": "completed", "error": None},
        ],
        "proposal_id": proposal_id,
        "result": result or {},
        "error": None,
        "created_at": "2026-11-30T12:00:00Z",
    }


READINESS = workflow("review_readiness", result={
    "project_key": "ATLAS", "open_issues": 2, "notes": 0, "meetings": [],
    "missing": ["No notes in /projects/ATLAS/notes", "No review meeting scheduled through this service"],
})

PREPARED = workflow("prepare_project_review", status="awaiting_approval", proposal_id="pr_1", workflow_id="wf_2")

PROPOSAL = {
    "proposal_id": "pr_1",
    "workflow_id": "wf_2",
    "status": "awaiting_approval",
    "version": 1,
    "proposal_hash": "a" * 64,
    "payload": {"save_document": {"path": "/projects/ATLAS/reviews/2026-12-04.md", "content": "# ATLAS review"}},
    "expires_at": "2026-12-01T12:00:00Z",
    "outcome": None,
}


class FakeApi:
    """
        Records every call. There is deliberately no decision/approve method:
        if the agent ever tried to approve, the test would fail with an
        AttributeError.
    """

    def __init__(self, user: str = "alice", workflows: dict[str, dict[str, Any]] | None = None,
                 error: ApiError | None = None, whoami_error: ApiError | None = None):
        self.user = user
        self.workflows = workflows or {"review_readiness": READINESS, "prepare_project_review": PREPARED}
        self.error = error
        self.whoami_error = whoami_error
        self.calls: list[tuple[str, Any]] = []
        self.proposal_status = "awaiting_approval"
        self.projects = ["ATLAS", "ORION-API", "ORION-WEB", "ZEUS"]
        # None: like a local stack, no Trello list is needed (and nothing is recorded).
        self.lists: list[dict[str, str]] | None = None

    def whoami(self) -> str:
        if self.whoami_error:
            raise self.whoami_error
        return self.user

    def start_workflow(self, scenario: str, inputs: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        self.calls.append(("start_workflow", {"scenario": scenario, "inputs": inputs, "key": idempotency_key}))
        if self.error:
            raise self.error
        return self.workflows[scenario]

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        self.calls.append(("get_workflow", workflow_id))
        if self.error:
            raise self.error
        return READINESS

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        self.calls.append(("get_proposal", proposal_id))
        if self.error:
            raise self.error
        return {**PROPOSAL, "status": self.proposal_status}

    def csrf_token(self) -> str:
        self.calls.append(("csrf_token", None))
        return f"csrf-{self.user}"

    def list_projects(self) -> list[str]:
        self.calls.append(("list_projects", None))
        if self.error:
            raise self.error
        return list(self.projects)

    def trello_lists(self) -> list[dict[str, str]] | None:
        if self.lists is None:
            return None
        self.calls.append(("trello_lists", None))
        if self.error:
            raise self.error
        return [dict(item) for item in self.lists]

    def cancel_workflow(self, workflow_id: str) -> dict[str, Any]:
        self.calls.append(("cancel_workflow", workflow_id))
        if self.proposal_status != "awaiting_approval":
            raise ApiError(409, "conflict", f"Workflow is {self.proposal_status} and can no longer be cancelled")
        self.proposal_status = "cancelled"
        return {"workflow_id": workflow_id, "status": "cancelled"}
