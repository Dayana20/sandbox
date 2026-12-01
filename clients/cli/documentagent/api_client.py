"""Execution API (Shini): files, fixed workflows, proposals and approvals.

Matches the routes on hw3-milestone2 (docs/WORKFLOW_API.md):

    GET  /health, GET /files?path=, POST /workflows/meeting   (HW2 / Milestone 1)
    GET  /v1/whoami                                          who the token belongs to
    POST /v1/workflows                                       C1: run a fixed workflow
    GET  /v1/workflows/{id}, POST /v1/workflows/{id}/cancel
    GET  /v1/proposals/{id}                                  C5: the exact change
    POST /v1/proposals/{id}/decision                         approve or reject it
"""

from typing import Any

from documentagent.http import HttpService

SCENARIOS = ("prepare_project_review", "review_readiness")


class ApiClient:
    def __init__(self, http: HttpService) -> None:
        self.http = http

    @property
    def base_url(self) -> str:
        return self.http.base_url

    def health(self, timeout: float | None = None) -> dict[str, Any]:
        extra: dict[str, Any] = {"timeout": timeout} if timeout else {}
        result: dict[str, Any] = self.http.request("GET", "/health", **extra)
        return result

    def list_files(self, path: str = "/") -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self.http.request("GET", "/files", params={"path": path})
        return result

    def create_meeting(self, title: str, start: str, end: str) -> dict[str, Any]:
        """Milestone 1 composed workflow: event -> notes doc -> issue."""
        result: dict[str, Any] = self.http.request(
            "POST", "/workflows/meeting", json={"title": title, "start": start, "end": end}
        )
        return result

    def whoami(self) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("GET", "/v1/whoami")
        return result

    # --- fixed workflows (C1) ------------------------------------------------

    def start_workflow(self, scenario: str, inputs: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        """Runs the read steps inside the request and returns the finished workflow."""
        result: dict[str, Any] = self.http.request(
            "POST",
            "/v1/workflows",
            json={"scenario": scenario, "inputs": inputs, "idempotency_key": idempotency_key},
        )
        return result

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("GET", f"/v1/workflows/{workflow_id}")
        return result

    def cancel_workflow(self, workflow_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("POST", f"/v1/workflows/{workflow_id}/cancel")
        return result

    # --- proposals and approvals (C5) ------------------------------------------

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("GET", f"/v1/proposals/{proposal_id}")
        return result

    def decide(self, proposal_id: str, decision: str, version: int, proposal_hash: str) -> dict[str, Any]:
        """The API checks the version and hash; a changed proposal is refused there."""
        result: dict[str, Any] = self.http.request(
            "POST",
            f"/v1/proposals/{proposal_id}/decision",
            json={"decision": decision, "proposal_version": version, "proposal_hash": proposal_hash},
        )
        return result
