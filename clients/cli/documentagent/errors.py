"""Errors from the team's services, and what the user should do next.

Codes come from the execution API (app/main.py ERRORS, app/errors.py,
app/auth/errors.py), the agent service (services/agent/app.py) and the CLI
itself. tests/test_errors.py fails if a known code has no entry here.
"""

from dataclasses import dataclass


@dataclass
class ApiError(Exception):
    """An error response from a service, or a failure to reach it."""

    status: int | None
    code: str
    message: str
    request_id: str | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


# code -> what to do next, in the user's terms. {api_url} is filled in.
NEXT_STEPS: dict[str, str] = {
    # Execution API (app/main.py ERRORS, app/errors.py, app/auth/errors.py)
    "invalid_request": "Check the values you entered (/help shows the format) and try again.",
    "unauthenticated": "You're not signed in, or your session ended. Run /login (or pick Sign in from the menu).",
    "forbidden": "Your account isn't allowed to do that.",
    "permission_denied": "The provider refused access. Check that your account can use that folder or board.",
    "not_found": "That item doesn't exist, or it belongs to another user. Check the ID and try again.",
    "conflict": "It changed or was already decided. Run /runs <id> to see where it stands now.",
    "file_too_large": "The file is larger than 150 MiB. Use a smaller file.",
    "invalid_operation": "That action isn't possible on this item.",
    "provider_error": "A connected service failed. Check which step failed above, then try again.",
    "provider_unavailable": "A connected service is temporarily down. Nothing was saved. Try again in a minute.",
    "provider_not_configured": "The server isn't connected to that service yet. Tell the team (see README).",
    "provider_not_connected": "Connect that service in your browser first (see README: Signing in on a server).",
    "provider_reauth_required": "Your connection to that service expired. Reconnect it in your browser.",
    "writes_paused": "Saving is paused by the operator. Nothing changed; approve again later with /approve <id>.",
    "database_unavailable": "The server's database is down. Nothing changed. Try again in a few minutes.",
    "idempotency_error": "The server couldn't check for a duplicate request. Run it again.",
    "idempotency_conflict": "This request key was already used for a different request. Run it again.",
    "idempotency_in_progress": "The same request is still running. Check it with /runs.",
    "idempotency_outcome_unknown": "The earlier attempt may have completed. Check /runs before retrying.",
    "idempotency_unavailable": "The server can't prevent duplicates right now, so nothing changed. Try later.",
    "method_not_allowed": "The server doesn't support this yet. Update the CLI or check the API URL.",
    "http_error": "The server rejected the request. Try again, or report it with the request ID.",
    "internal_error": "The server hit an unexpected error. Report it with the request ID below.",
    # Agent service (services/agent/app.py)
    "overloaded": "The agent is busy. Wait a few seconds and send the same request again.",
    "agent_paused": "The agent is paused by the operator. Use the fixed workflow instead: /review or /readiness.",
    "execution_api_error": "The agent couldn't reach the execution API. Try /readiness directly, or try later.",
    # Raised by the CLI itself
    "connection_failed": "Couldn't reach {api_url}. Is the service running? Check the URL (/help).",
    "timeout": "The service took too long to answer. It may still finish; check /runs before retrying.",
    "bad_response": "The service sent a response the CLI doesn't understand. Update the CLI or report it.",
    "endpoint_missing": "This server doesn't have that feature yet. Check the URL or update the server.",
}


def next_step(error: ApiError, api_url: str = "") -> str:
    hint = NEXT_STEPS.get(error.code, "Try again, or report it with the request ID.")
    return hint.replace("{api_url}", api_url or "the service")
