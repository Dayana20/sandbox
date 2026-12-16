"""Browser consent and native-client token exchange."""

import secrets
from urllib.parse import parse_qsl, urlencode

from authlib.oauth2.rfc6749.errors import OAuth2Error
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.auth.cli_oauth_protocol import CLIENT_ID, validate_authorization_request
from app.auth.cli_oauth_store import CliOAuthStore
from app.auth.errors import Unauthenticated
from app.auth.provider_oauth import require_csrf
from app.auth.slack import SESSION_COOKIE, current_session

router = APIRouter(prefix="/v1/auth/cli")
HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer"}
PENDING = "cli_authorization"


def _validate(pairs: list[tuple[str, str]], uri: str) -> dict[str, str]:
    try:
        grant = validate_authorization_request(pairs, uri)
    except OAuth2Error:
        raise HTTPException(400, "Invalid CLI authorization request.") from None
    return dict(grant.request.payload.data)


@router.get("/authorize")
def authorize(request: Request) -> Response:
    pairs = list(request.query_params.multi_items())
    params = _validate(pairs, str(request.url.replace(query="")))
    request.session[PENDING] = params
    try:
        current_session(request)
    except Unauthenticated:
        return RedirectResponse("/v1/auth/slack/start", status_code=303, headers=HEADERS)
    return RedirectResponse("/v1/auth/cli/consent", status_code=303, headers=HEADERS)


@router.get("/consent")
def consent(request: Request) -> Response:
    session = current_session(request)
    pending = request.session.get(PENDING)
    if not isinstance(pending, dict):
        raise HTTPException(400, "CLI authorization request is missing.")
    _validate(list(pending.items()), str(request.url))
    cookie = request.cookies.get(SESSION_COOKIE)
    if not cookie:
        raise Unauthenticated()
    store: CliOAuthStore = request.app.state.cli_oauth_store
    request.session["cli_consent"] = store.start_consent(cookie, session.user_id)
    nonce = secrets.token_urlsafe(24)
    html = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Authorize CLI</title></head><body><main><h1>Authorize the CLI</h1>
<p>Allow this CLI to act on your behalf?</p><button id="approve">Authorize</button>
<p id="status" role="status"></p></main><script nonce="NONCE">
document.getElementById("approve").onclick = async () => {
  const button = document.getElementById("approve");
  button.disabled = true;
  try {
    const me = await fetch("/v1/me", {cache: "no-store"});
    if (!me.ok) throw new Error("Please sign in again.");
    const result = await fetch("/v1/auth/cli/approve", {
      method: "POST", cache: "no-store",
      headers: {"X-CSRF-Token": (await me.json()).csrf_token}
    });
    if (!result.ok) throw new Error("Authorization failed; restart CLI sign-in.");
    window.location.assign((await result.json()).redirect_uri);
  } catch (error) {
    document.getElementById("status").textContent = error.message;
    button.disabled = false;
  }
};
</script></body></html>""".replace("NONCE", nonce)
    return HTMLResponse(html, headers={
        **HEADERS,
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        ),
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/approve")
def approve(request: Request) -> JSONResponse:
    if "authorization" in request.headers:
        raise Unauthenticated()
    session = current_session(request)
    require_csrf(request, session.csrf_token)
    pending = request.session.get(PENDING)
    if not isinstance(pending, dict):
        raise HTTPException(400, "CLI authorization request is missing.")
    params = _validate(list(pending.items()), str(request.url))
    cookie = request.cookies.get(SESSION_COOKIE)
    if not cookie:
        raise Unauthenticated()
    consent_token = request.session.get("cli_consent")
    if not isinstance(consent_token, str):
        raise HTTPException(400, "CLI consent is missing.")
    store: CliOAuthStore = request.app.state.cli_oauth_store
    code = store.issue_code(
        cookie, session.user_id, params["redirect_uri"], params["code_challenge"], consent_token
    )
    request.session.pop(PENDING, None)
    request.session.pop("cli_consent", None)
    target = params["redirect_uri"] + "?" + urlencode({"code": code, "state": params["state"]})
    return JSONResponse({"redirect_uri": target}, headers=HEADERS)


async def _form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != (
        "application/x-www-form-urlencoded"
    ):
        raise HTTPException(400, "Form encoding required.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 8192:
            raise HTTPException(413, "Request too large.")
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=16)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid form.") from None
    result: dict[str, str] = {}
    for key, value in pairs:
        if key in result:
            raise HTTPException(400, "Duplicate form parameter.")
        result[key] = value
    return result


@router.post("/token")
async def token(request: Request) -> JSONResponse:
    form = await _form(request)
    if "authorization" in request.headers or form.get("client_id") != CLIENT_ID:
        return JSONResponse({"error": "invalid_client"}, status_code=400, headers=HEADERS)
    store: CliOAuthStore = request.app.state.cli_oauth_store
    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        if not all(form.get(k) for k in ("code", "redirect_uri", "code_verifier")):
            return JSONResponse({"error": "invalid_request"}, status_code=400, headers=HEADERS)
        tokens = await run_in_threadpool(
            store.exchange_code, form["code"], form["redirect_uri"], form["code_verifier"],
            request.app.state.slack_allowed_workspace_ids,
        )
    elif grant_type == "refresh_token":
        if not form.get("refresh_token") or form.get("scope"):
            return JSONResponse({"error": "invalid_request"}, status_code=400, headers=HEADERS)
        tokens = await run_in_threadpool(
            store.refresh, form["refresh_token"], request.app.state.slack_allowed_workspace_ids
        )
    else:
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400, headers=HEADERS)
    if tokens is None:
        return JSONResponse({"error": "invalid_grant"}, status_code=400, headers=HEADERS)
    return JSONResponse({
        "access_token": tokens.access_token, "refresh_token": tokens.refresh_token,
        "token_type": "Bearer", "expires_in": tokens.expires_in,
    }, headers=HEADERS)


@router.post("/revoke")
async def revoke(request: Request) -> Response:
    form = await _form(request)
    if "authorization" in request.headers or form.get("client_id") != CLIENT_ID:
        return JSONResponse({"error": "invalid_client"}, status_code=400, headers=HEADERS)
    if not form.get("token"):
        return JSONResponse({"error": "invalid_request"}, status_code=400, headers=HEADERS)
    store: CliOAuthStore = request.app.state.cli_oauth_store
    await run_in_threadpool(store.revoke_refresh, form["token"])
    return Response(status_code=200, headers=HEADERS)
