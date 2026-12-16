"""
    How a caller's credential reaches the agent, and the CSRF check for
    browser requests.

    The agent never decides who the caller is. It takes the credential the
    client sent and forwards it to the execution API, which answers
    GET /v1/whoami on every request. Two kinds are accepted:

    - Authorization header (the CLI): forwarded unchanged. Wins if both are sent.
    - The API's session cookie (the browser): only that one cookie is
      forwarded, never the others. Because a browser sends a cookie on its
      own, every POST with a cookie must also carry X-CSRF-Token, the token
      GET /v1/me returns for that session. The agent checks it before doing
      any work and forwards it, so the API checks it again on each write.

    Nothing here is stored or logged.

    In production the API also refuses a call that did not arrive over HTTPS
    for its own domain. The agent's calls to it are plain HTTP inside the
    Docker network, so for a request that reached the agent over HTTPS the
    agent says which request it is acting for: the Host it was asked for and
    X-Forwarded-Proto: https (ForwardedOrigin). The API believes that only from
    the agent's fixed address (FORWARDED_ALLOW_IPS), and still checks the host
    and the caller's own credential.
"""

import secrets
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Protocol

# Set by the execution API at Slack sign-in (app/auth/slack.py).
SESSION_COOKIE = "local_slack_session"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Credential:
    authorization: str | None = None
    session_cookie: str | None = field(default=None, repr=False)
    csrf_token: str | None = field(default=None, repr=False)

    @property
    def is_cookie(self) -> bool:
        return self.authorization is None and self.session_cookie is not None


class CsrfFailed(Exception):
    """A browser POST without the session's CSRF token."""


class CsrfSource(Protocol):
    def csrf_token(self) -> str: ...


def credential_from(authorization: str | None, cookies: Mapping[str, str],
                    csrf_header: str | None) -> Credential | None:
    if authorization:
        return Credential(authorization=authorization)
    cookie = cookies.get(SESSION_COOKIE)
    if cookie:
        return Credential(session_cookie=cookie, csrf_token=csrf_header or None)
    return None


def check_csrf(credential: Credential, api: CsrfSource, method: str) -> None:
    """Refuse a cookie POST whose X-CSRF-Token is not this session's token."""
    if not credential.is_cookie or method.upper() in SAFE_METHODS:
        return
    if not credential.csrf_token:
        raise CsrfFailed()
    expected = api.csrf_token()  # GET /v1/me with the same cookie; 401 if the session is gone
    if not secrets.compare_digest(credential.csrf_token.encode(), expected.encode()):
        raise CsrfFailed()


@dataclass(frozen=True)
class ForwardedOrigin:
    """The HTTPS request the agent is serving: the host it was asked for and the caller's address."""

    host: str
    client: str | None = None


# Set for each request that reached the agent over HTTPS (services/agent/app.py).
current_origin: ContextVar[ForwardedOrigin | None] = ContextVar("agent_forwarded_origin", default=None)


def origin_from(scheme: str, host: str | None, client: str | None) -> ForwardedOrigin | None:
    """
        Only a request that reached the agent over HTTPS is passed on as one.
        The scheme is https only if the agent's server trusts the gateway that
        set X-Forwarded-Proto (FORWARDED_ALLOW_IPS in the agent's settings).
    """
    if scheme != "https" or not host:
        return None
    return ForwardedOrigin(host=host, client=client)
