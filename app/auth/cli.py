"""Issue and revoke independent CLI credentials."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import HTMLResponse

from app.auth.deps import CurrentUser, get_api_user
from app.auth.errors import Unauthenticated
from app.auth.provider_oauth import require_csrf
from app.auth.slack import SESSION_COOKIE, current_session

router = APIRouter(prefix="/v1", tags=["CLI authentication"])


@router.get("/auth/cli", response_class=HTMLResponse)
def cli_page(request: Request) -> HTMLResponse:
    current_session(request)
    nonce = secrets.token_urlsafe(24)
    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>CLI sign-in</title></head>
<body><main><h1>Sign in to the CLI</h1>
<p>Generate a credential, then paste it into the CLI with /login --token.
It expires after seven days. Treat it like a password.</p>
<button id="generate">Generate credential</button>
<p id="status" role="status"></p><pre id="token"></pre>
<h2>Lost device</h2>
<p>Sign out all other browsers and revoke all CLI credentials. This browser stays signed in.
Provider connections are not disconnected.</p>
<button id="revoke">Sign out other devices</button>
<p id="revoke-status" role="status"></p>
</main><script nonce="NONCE">
document.getElementById("generate").addEventListener("click", async () => {
  const button = document.getElementById("generate");
  const status = document.getElementById("status");
  const token = document.getElementById("token");
  button.disabled = true;
  token.textContent = "";
  try {
    const me = await fetch("/v1/me", {cache: "no-store"});
    if (!me.ok) throw new Error("Please sign in again.");
    const response = await fetch("/v1/auth/cli/credentials", {
      method: "POST", cache: "no-store",
      headers: {"X-CSRF-Token": (await me.json()).csrf_token}
    });
    if (!response.ok) throw new Error("Could not create a CLI credential.");
    const data = await response.json();
    token.textContent = data.token;
    status.textContent = "Copy this credential now. It cannot be shown again.";
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
});
document.getElementById("revoke").addEventListener("click", async () => {
  if (!confirm("Sign out all other browsers and revoke all CLI credentials?")) return;
  const button = document.getElementById("revoke");
  const status = document.getElementById("revoke-status");
  button.disabled = true;
  try {
    const me = await fetch("/v1/me", {cache: "no-store"});
    if (!me.ok) throw new Error("Please sign in again.");
    const response = await fetch("/v1/auth/cli/revoke-other-devices", {
      method: "POST", cache: "no-store",
      headers: {"X-CSRF-Token": (await me.json()).csrf_token}
    });
    if (!response.ok) throw new Error("Could not sign out other devices.");
    document.getElementById("token").textContent = "";
    document.getElementById("status").textContent = "";
    status.textContent = "Other browser sessions and all CLI credentials were revoked.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
</script></body></html>""".replace("NONCE", nonce)
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        ),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/auth/cli/credentials")
def issue_cli_credential(request: Request, response: Response) -> dict[str, str]:
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    session_token = request.cookies.get(SESSION_COOKIE)
    if not session_token:
        raise Unauthenticated()
    token, expires = request.app.state.cli_credential_store.create_cli_credential(
        session_token, session.user_id
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {"token": token, "expires_at": expires.isoformat()}


@router.post("/auth/cli/revoke-other-devices", status_code=204)
def revoke_other_devices(request: Request) -> Response:
    if "authorization" in request.headers:
        raise Unauthenticated()
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    session_token = request.cookies.get(SESSION_COOKIE)
    if not session_token:
        raise Unauthenticated()
    request.app.state.cli_credential_store.revoke_other_credentials(
        session_token, session.user_id, getattr(request.state, "request_id", None)
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/auth/cli/logout", status_code=204)
def cli_logout(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    user: CurrentUser = Depends(get_api_user),
) -> Response:
    if not authorization or not authorization.startswith("Bearer sfcli_"):
        raise Unauthenticated()
    request.app.state.cli_credential_store.revoke_cli_credential(authorization[7:])
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
