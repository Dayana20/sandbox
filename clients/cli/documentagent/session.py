"""Where the CLI keeps the product session between runs.

Only the product's own credentials are stored (the short access token, the
refresh token, when the access token expires, and who it belongs to); never
provider tokens or passwords. The OS credential store (macOS Keychain,
Windows Credential Manager, Secret Service on Linux) is used through
`keyring`. If none is available, a file readable only by the user is used.
"""

import json
import os
from pathlib import Path
from typing import NotRequired, Protocol, TypedDict

SERVICE_NAME = "documentagent"


class Session(TypedDict):
    token: str  # what is sent as "Authorization: Bearer <token>"
    email: str  # the user id the server returned (shown in the prompt)
    refresh_token: NotRequired[str]  # PKCE sign-in only; rotated on every refresh
    expires_at: NotRequired[float]  # epoch seconds when `token` stops working


class SessionStore(Protocol):
    def load(self, api_url: str) -> Session | None: ...
    def save(self, api_url: str, session: Session) -> None: ...
    def clear(self, api_url: str) -> None: ...


class MemoryStore:
    """For tests and --no-save sessions."""

    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}

    def load(self, api_url: str) -> Session | None:
        return self.sessions.get(api_url)

    def save(self, api_url: str, session: Session) -> None:
        self.sessions[api_url] = session

    def clear(self, api_url: str) -> None:
        self.sessions.pop(api_url, None)


class KeyringStore:
    def load(self, api_url: str) -> Session | None:
        import keyring

        raw = keyring.get_password(SERVICE_NAME, api_url)
        return _parse(raw)

    def save(self, api_url: str, session: Session) -> None:
        import keyring

        keyring.set_password(SERVICE_NAME, api_url, json.dumps(session))

    def clear(self, api_url: str) -> None:
        import keyring
        from keyring.errors import PasswordDeleteError

        try:
            keyring.delete_password(SERVICE_NAME, api_url)
        except PasswordDeleteError:
            pass


class FileStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path.home() / ".config" / "documentagent" / "sessions.json"

    def _read(self) -> dict[str, Session]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, Session]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle)

    def load(self, api_url: str) -> Session | None:
        return self._read().get(api_url)

    def save(self, api_url: str, session: Session) -> None:
        data = self._read()
        data[api_url] = session
        self._write(data)

    def clear(self, api_url: str) -> None:
        data = self._read()
        if data.pop(api_url, None) is not None:
            self._write(data)


def default_store() -> SessionStore:
    """Keychain when available; DOCUMENTAGENT_SESSION_STORE=file forces the private file."""
    if os.environ.get("DOCUMENTAGENT_SESSION_STORE") == "file":
        return FileStore()
    try:
        import keyring
        from keyring.backends.fail import Keyring as FailKeyring

        if not isinstance(keyring.get_keyring(), FailKeyring):
            return KeyringStore()
    except Exception:
        pass
    return FileStore()


def _parse(raw: str | None) -> Session | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("token"), str):
        return None
    session = Session(token=data["token"], email=str(data.get("email", "")))
    if isinstance(data.get("refresh_token"), str):
        session["refresh_token"] = data["refresh_token"]
    if isinstance(data.get("expires_at"), (int, float)):
        session["expires_at"] = float(data["expires_at"])
    return session
