from typing import Any, Protocol

import requests

from app.observability.events import current_request_id
from services.agent.auth import SESSION_COOKIE, Credential, current_origin


class ApiError(Exception):
    """
        The execution API answered with an error, or could not be reached.

        status is the HTTP status (None if the API was unreachable) and code
        is the API's error code, e.g. "not_found". The message never contains
        the user's token.
    """

    def __init__(self, status: int | None, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ExecutionApi(Protocol):
    """The calls the agent's tools make. Tests replace it with a fake."""

    def whoami(self) -> str: ...

    def start_workflow(self, scenario: str, inputs: dict[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    def get_workflow(self, workflow_id: str) -> dict[str, Any]: ...

    def get_proposal(self, proposal_id: str) -> dict[str, Any]: ...

    def list_projects(self) -> list[str]: ...

    def trello_lists(self) -> list[dict[str, str]] | None: ...

    def cancel_workflow(self, workflow_id: str) -> dict[str, Any]: ...

    def csrf_token(self) -> str: ...


class HttpExecutionApi:
    """
        Calls the execution API as the signed-in user.

        The user's credential is forwarded unchanged: the Authorization
        header, or only the API's session cookie with its CSRF token
        (services/agent/auth.py). The agent has no credentials of its own, so
        it can only do what that user could do through the API, and the API
        decides who the user is.
    """

    def __init__(self, base_url: str, credential: "str | Credential", timeout: int = 30,
                 shared_storage: bool = False):
        self.base_url = base_url
        self.timeout = timeout
        # Only for local and evaluation stacks, whose API reads the shared
        # Dropbox account. Production lists the signed-in user's own projects.
        self.shared_storage = shared_storage
        self.session = requests.Session()
        if isinstance(credential, str):
            credential = Credential(authorization=credential)
        if credential.authorization:
            self.session.headers["Authorization"] = credential.authorization
        elif credential.session_cookie:
            # Only this one cookie, set as a header so no other cookie goes along.
            self.session.headers["Cookie"] = f"{SESSION_COOKIE}={credential.session_cookie}"
            if credential.csrf_token:
                self.session.headers["X-CSRF-Token"] = credential.csrf_token

    def whoami(self) -> str:
        return str(self._call("GET", "/v1/whoami")["id"])

    def start_workflow(self, scenario: str, inputs: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        return self._call(
            "POST",
            "/v1/workflows",
            json={"scenario": scenario, "inputs": inputs, "idempotency_key": idempotency_key},
        )

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        return self._call("GET", f"/v1/workflows/{workflow_id}")

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        return self._call("GET", f"/v1/proposals/{proposal_id}")

    def list_projects(self) -> list[str]:
        """
            The project keys: the folders under /projects in the signed-in
            user's own Dropbox (GET /v1/projects). A user who has not connected
            Dropbox gets the API's error, never the shared account's projects.
        """
        if self.shared_storage:
            try:
                entries = self._call("GET", "/files", params={"path": "/projects"})
            except ApiError as exc:
                if exc.status == 404:
                    return []
                raise
            return sorted(str(e["name"]) for e in entries if isinstance(e, dict) and e.get("type") == "folder")
        body = self._call("GET", "/v1/projects")
        projects = body.get("projects") if isinstance(body, dict) else None
        if not isinstance(projects, list):
            raise ApiError(None, "bad_response", "Execution API returned an unexpected project list")
        return sorted(str(p) for p in projects)

    def trello_lists(self) -> list[dict[str, str]] | None:
        """
            The signed-in user's open Trello lists (id, name, board), from
            their own Trello connection. In production every workflow reads
            one of them, so the agent must pass its id. None for local and
            evaluation stacks, whose workflows read the shared issue tracker.
        """
        if self.shared_storage:
            return None
        body = self._call("GET", "/v1/connections/trello/lists")
        lists = body.get("lists") if isinstance(body, dict) else None
        if not isinstance(lists, list) or not all(
            isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("id", "name", "board"))
            for item in lists
        ):
            raise ApiError(None, "bad_response", "Execution API returned an unexpected Trello list")
        return [{"id": item["id"], "name": item["name"], "board": item["board"]} for item in lists]

    def cancel_workflow(self, workflow_id: str) -> dict[str, Any]:
        return self._call("POST", f"/v1/workflows/{workflow_id}/cancel")

    def csrf_token(self) -> str:
        """The session's CSRF token, from GET /v1/me (cookie sessions only)."""
        token = self._call("GET", "/v1/me").get("csrf_token")
        if not isinstance(token, str) or not token:
            raise ApiError(None, "bad_response", "The API did not return a CSRF token")
        return token

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        # The agent's request id goes along, so the API's access line for this
        # call carries the same id as the agent's events for the run.
        request_id = current_request_id.get()
        headers = {"X-Request-ID": request_id} if request_id else {}
        origin = current_origin.get()
        if origin is not None:
            # The request this call is made for (services/agent/auth.py).
            headers["Host"] = origin.host
            headers["X-Forwarded-Proto"] = "https"
            if origin.client:
                headers["X-Forwarded-For"] = origin.client
        try:
            response = self.session.request(method, self.base_url + path, timeout=self.timeout,
                                            headers=headers, **kwargs)
        except requests.RequestException as exc:
            # Exception type only: the message can contain the URL.
            raise ApiError(None, "api_unreachable", f"Execution API unreachable ({type(exc).__name__})") from None

        if response.status_code >= 400:
            code, message = "http_error", f"Execution API returned {response.status_code}"
            try:
                error = response.json().get("error") or {}
                code = str(error.get("code") or code)
                message = str(error.get("message") or message)
            except ValueError:
                pass
            raise ApiError(response.status_code, code, message)

        try:
            body = response.json()
        except ValueError:
            raise ApiError(response.status_code, "bad_response", "Execution API returned an unexpected body") from None
        # Every route the agent calls answers with an object, except the
        # folder listing, which is a list.
        if not isinstance(body, (dict, list)):
            raise ApiError(response.status_code, "bad_response", "Execution API returned an unexpected body")
        return body
