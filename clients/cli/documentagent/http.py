"""Shared HTTP plumbing: JSON requests, bearer token, error envelope."""

from collections.abc import Callable
from typing import Any

import httpx

from documentagent.errors import ApiError

REQUEST_ID_HEADER = "X-Request-ID"

TokenSource = Callable[[], str | None]


class HttpService:
    def __init__(
        self,
        base_url: str,
        *,
        token: TokenSource = lambda: None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        try:
            response = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.TimeoutException:
            raise ApiError(None, "timeout", f"{self.base_url} did not answer in time.") from None
        except httpx.TransportError:
            raise ApiError(None, "connection_failed", f"Could not connect to {self.base_url}.") from None

        request_id = response.headers.get(REQUEST_ID_HEADER)
        if response.status_code == 204:
            return None
        body = _json_or_none(response)

        if response.is_success:
            if body is None:
                raise ApiError(response.status_code, "bad_response", "Expected a JSON body.", request_id)
            return body

        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and "code" in error:
            code, message = str(error["code"]), str(error.get("message", ""))
            # The API answers unknown routes with not_found + "No such endpoint".
            if code == "not_found" and message.startswith("No such endpoint"):
                code = "endpoint_missing"
            raise ApiError(response.status_code, code, message, request_id)

        if response.status_code == 401:
            raise ApiError(401, "unauthenticated", "You need to sign in.", request_id)
        raise ApiError(
            response.status_code,
            "bad_response",
            f"{self.base_url} returned HTTP {response.status_code} without an error body.",
            request_id,
        )


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None
