"""Discover and select Trello lists for a signed-in workflow user."""

import json
import secrets
from typing import Any

import requests
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse

from app.auth.deps import CurrentUser, get_api_user
from app.auth.errors import ProviderReauthRequired
from app.auth.slack import current_session
from app.errors import PermissionDeniedError, ProviderError
from app.integrations.user_trello import LIST_ID, user_trello_client

router = APIRouter(prefix="/v1", tags=["Trello list selection"])
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_LISTS = 1000


@router.get("/connections/trello/lists")
def available_trello_lists(
    request: Request, response: Response, user: CurrentUser = Depends(get_api_user)
) -> dict[str, Any]:
    oauth = user_trello_client(request.app.state.user_connection_store, user.id)
    try:
        with oauth.get(
            "https://api.trello.com/1/members/me/boards",
            params={"filter": "open", "fields": "name", "lists": "open"},
            timeout=15, allow_redirects=False, stream=True,
        ) as upstream:
            if upstream.status_code == 401:
                raise ProviderReauthRequired()
            if upstream.status_code == 403:
                raise PermissionDeniedError("Trello denied access to your boards.")
            if upstream.status_code != 200:
                raise ProviderError("Trello list discovery failed.")
            body = bytearray()
            for chunk in upstream.iter_content(chunk_size=65536):
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ProviderError("Trello returned too much list data.")
    except requests.RequestException:
        raise ProviderError("Trello list discovery failed.") from None
    finally:
        oauth.close()
    try:
        boards = json.loads(body)
        if not isinstance(boards, list):
            raise ValueError
        lists = []
        for board in boards:
            if not isinstance(board, dict) or not isinstance(board.get("name"), str):
                raise ValueError
            board_lists = board.get("lists")
            if not isinstance(board_lists, list):
                raise ValueError
            for item in board_lists:
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("id"), str)
                    or not LIST_ID.fullmatch(item["id"])
                    or not isinstance(item.get("name"), str)
                ):
                    raise ValueError
                lists.append({"id": item["id"], "name": item["name"], "board": board["name"]})
                if len(lists) > MAX_LISTS:
                    raise ProviderError("Trello returned too many lists.")
    except (ValueError, UnicodeDecodeError):
        raise ProviderError("Trello returned invalid list data.") from None
    response.headers["Cache-Control"] = "no-store"
    return {"lists": lists}


@router.get("/trello-picker", response_class=HTMLResponse)
def trello_picker(request: Request) -> HTMLResponse:
    current_session(request)
    nonce = secrets.token_urlsafe(24)
    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Select a Trello list</title></head>
<body><main><h1>Review readiness</h1>
<p>Choose an open Trello list for this workflow. Your selection applies only to this request.</p>
<form id="review"><label>Project key <input id="project" required maxlength="32"
pattern="[A-Za-z0-9_-]{1,32}"></label>
<label>Trello list <select id="lists" required disabled></select></label>
<button id="submit" disabled>Run review</button></form>
<p id="status" role="status">Loading your lists...</p><pre id="result"></pre></main>
<script nonce="NONCE">
const form = document.getElementById("review");
const lists = document.getElementById("lists");
const status = document.getElementById("status");
const result = document.getElementById("result");
const button = document.getElementById("submit");
let csrf;
async function load() {
  try {
    const me = await fetch("/v1/me", {cache: "no-store"});
    if (!me.ok) throw new Error("Please sign in again.");
    csrf = (await me.json()).csrf_token;
    const response = await fetch("/v1/connections/trello/lists", {cache: "no-store"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "Could not load Trello lists.");
    for (const list of data.lists) {
      const option = document.createElement("option");
      option.value = list.id;
      option.textContent = list.board + " / " + list.name;
      lists.append(option);
    }
    if (!data.lists.length) throw new Error("No open Trello lists are available.");
    lists.disabled = false;
    button.disabled = false;
    status.textContent = "";
  } catch (error) { status.textContent = error.message; }
}
form.addEventListener("submit", async event => {
  event.preventDefault();
  button.disabled = true;
  status.textContent = "Running review...";
  try {
    const response = await fetch("/v1/workflows", {
      method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
      body: JSON.stringify({scenario: "review_readiness", idempotency_key: crypto.randomUUID(),
        inputs: {project_key: document.getElementById("project").value, trello_list_id: lists.value}})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "Review failed.");
    status.textContent = "Review finished. Check the step statuses below.";
    result.textContent = JSON.stringify(data, null, 2);
  } catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; }
});
load();
</script></body></html>""".replace("NONCE", nonce)
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        ),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })
