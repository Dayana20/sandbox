"""Browser sign-in for the terminal: OAuth authorization code + PKCE (Dayana's #98).

    GET  /v1/auth/cli/authorize   opened in the browser (Slack sign-in, then Approve)
    POST /v1/auth/cli/token       code + verifier -> tokens; also rotates a refresh token
    POST /v1/auth/cli/revoke      revoke the refresh-token family (logout)

The browser returns the code to a one-off listener on http://127.0.0.1:<port>/callback.
Only the access token (15 min) and the refresh token (rotated, 30-day family)
are kept, in the OS keychain. The CLI never sees a password or a provider token.
"""

import base64
import hashlib
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from documentagent.errors import ApiError

CLIENT_ID = "syncflow-cli"


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int


@dataclass(frozen=True)
class Pkce:
    verifier: str
    challenge: str
    state: str

    @classmethod
    def new(cls) -> "Pkce":
        verifier = secrets.token_urlsafe(64)  # 86 characters, within RFC 7636's 43-128
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return cls(verifier, challenge, secrets.token_urlsafe(32))


class AuthClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def authorize_url(self, pkce: Pkce, redirect_uri: str) -> str:
        query = urlencode({
            "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect_uri,
            "state": pkce.state, "code_challenge": pkce.challenge, "code_challenge_method": "S256",
        })
        return f"{self.base_url}/v1/auth/cli/authorize?{query}"

    def exchange_code(self, code: str, redirect_uri: str, verifier: str) -> Tokens:
        body = self._post("/v1/auth/cli/token", {
            "client_id": CLIENT_ID, "grant_type": "authorization_code", "code": code,
            "redirect_uri": redirect_uri, "code_verifier": verifier,
        })
        return _tokens(body)

    def refresh(self, refresh_token: str) -> Tokens:
        body = self._post("/v1/auth/cli/token", {
            "client_id": CLIENT_ID, "grant_type": "refresh_token", "refresh_token": refresh_token,
        })
        return _tokens(body)

    def revoke(self, refresh_token: str) -> None:
        self._post("/v1/auth/cli/revoke", {"client_id": CLIENT_ID, "token": refresh_token})

    def _post(self, path: str, form: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._http.post(path, data=form, headers={"Cache-Control": "no-store"})
        except httpx.TimeoutException:
            raise ApiError(None, "timeout", f"{self.base_url} did not answer in time.") from None
        except httpx.TransportError:
            raise ApiError(None, "connection_failed", f"Could not connect to {self.base_url}.") from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.is_success:
            return body if isinstance(body, dict) else {}
        # These endpoints answer in OAuth form, {"error": "invalid_grant"}; others use the team envelope.
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            raise ApiError(response.status_code, str(error.get("code", "http_error")), str(error.get("message", "")))
        if error == "invalid_grant":
            raise ApiError(response.status_code, "unauthenticated", "Your sign-in expired or was revoked.")
        if response.status_code == 404:
            raise ApiError(404, "endpoint_missing", f"No such endpoint: POST {path}")
        raise ApiError(response.status_code, "invalid_request", f"Sign-in was refused ({error or response.status_code}).")


def _tokens(body: dict[str, Any]) -> Tokens:
    try:
        return Tokens(str(body["access_token"]), str(body["refresh_token"]), int(body["expires_in"]))
    except (KeyError, TypeError, ValueError):
        raise ApiError(None, "bad_response", "The sign-in server sent tokens the CLI doesn't understand.") from None


class LoopbackReceiver:
    """Listens once on http://127.0.0.1:<free port>/callback for the browser's redirect."""

    def __init__(self) -> None:
        self.result: dict[str, str] = {}
        self.done = threading.Event()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (http.server's name)
                url = urlsplit(self.path)
                if url.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                receiver.result = query
                receiver.done.set()
                ok = "code" in query
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                message = ("Signed in. You can close this tab and go back to the terminal." if ok
                           else "Sign-in didn't finish. Go back to the terminal and try /login again.")
                self.wfile.write(f"<!doctype html><title>DocumentAgent</title><p>{message}</p>".encode())

            def log_message(self, format: str, *args: Any) -> None:  # keep the code out of any log
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_address[1]}/callback"
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        while not self.done.is_set():
            self.server.handle_request()

    def __enter__(self) -> "LoopbackReceiver":
        self.server.timeout = 0.5
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.done.set()
        self.server.server_close()

    def wait(self, seconds: float) -> dict[str, str] | None:
        """The callback's query, or None if the user never finished in time."""
        return self.result if self.done.wait(seconds) else None


@contextmanager
def refresh_lock(path: Path | None = None) -> Iterator[None]:
    """One refresh at a time across terminals: reusing a rotated refresh token signs you out."""
    try:
        import fcntl
    except ImportError:  # Windows: no cross-process lock, refreshes are still rare
        yield
        return
    lock = path or Path.home() / ".config" / "documentagent" / "refresh.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
