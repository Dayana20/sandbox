"""Agent service (Annie), contract C2 in docs/AGENT.md.

POST /v1/agent/runs runs the agent inside the request and returns the run:
running -> completed | awaiting_approval | awaiting_clarification | failed |
stopped | cancelled. The CLI sends a client_request_id with every run so that
Ctrl+C can cancel it before the run id is known.
"""

from typing import Any

from documentagent.http import HttpService

# A run can use up to AGENT_MAX_SECONDS (60 s) inside one request.
RUN_TIMEOUT_SECONDS = 90.0


class AgentClient:
    def __init__(self, http: HttpService) -> None:
        self.http = http

    @property
    def base_url(self) -> str:
        return self.http.base_url

    def health(self, timeout: float | None = None) -> dict[str, Any]:
        extra: dict[str, Any] = {"timeout": timeout} if timeout else {}
        result: dict[str, Any] = self.http.request("GET", "/health", **extra)
        return result

    def start_run(self, message: str, client_request_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request(
            "POST", "/v1/agent/runs", json={"message": message, "client_request_id": client_request_id}
        )
        return result

    def get_run(self, run_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("GET", f"/v1/agent/runs/{run_id}")
        return result

    def answer(self, run_id: str, message: str) -> dict[str, Any]:
        """Answer the agent's clarifying question."""
        result: dict[str, Any] = self.http.request("POST", f"/v1/agent/runs/{run_id}/messages", json={"message": message})
        return result

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.http.request("POST", f"/v1/agent/runs/{run_id}/cancel")
        return result

    def cancel_request(self, client_request_id: str) -> dict[str, Any]:
        """Cancel a run whose id the CLI doesn't know yet (Ctrl+C while waiting)."""
        result: dict[str, Any] = self.http.request(
            "POST", "/v1/agent/runs/cancel", json={"client_request_id": client_request_id}
        )
        return result
