"""Execution API (Shini): files, fixed workflows, proposals and approvals.

Matches the routes on hw3-milestone2 (docs/WORKFLOW_API.md):

    GET  /health, GET /files?path=, POST /workflows/meeting   (HW2 / Milestone 1)
    GET  /v1/whoami                                          who the token belongs to
    POST /v1/auth/cli/logout                                 revoke this CLI credential (#87)
    GET  /v1/projects                                        the user's project keys (#87)
    GET  /v1/connections/trello/lists                        the user's Trello lists (#87)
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

    # --- sign-in and discovery (Dayana's #87) ------------------------------

    def revoke_cli_credential(self) -> None:
        """Revoke the CLI credential this request is signed with (204)."""
        self.http.request("POST", "/v1/auth/cli/logout")

    def projects(self) -> list[str]:
        result: dict[str, Any] = self.http.request("GET", "/v1/projects")
        return [str(key) for key in result.get("projects", [])]

    def trello_lists(self) -> list[dict[str, Any]]:
        """[{id, name, board}]. Today the server accepts only a browser session here."""
        result: dict[str, Any] = self.http.request("GET", "/v1/connections/trello/lists")
        lists: list[dict[str, Any]] = result.get("lists", [])
        return lists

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
