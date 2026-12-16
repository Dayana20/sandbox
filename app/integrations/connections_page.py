"""A browser page to connect Dropbox, Google Calendar and Trello with buttons.

It only calls the existing endpoints: GET /v1/me for the CSRF token,
GET /v1/connections/<provider> for each status, and
POST /v1/connections/<provider>/start, whose authorization_url it opens.
After allowing access, the provider returns here with ?connected=<provider>,
which shows a short confirmation. Slack sign-in also lands here, so a
browser that is not signed in is sent to sign in and comes back.
A provider whose routes are not mounted (its flag is off) shows as unavailable.
"""

import secrets

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth.errors import Unauthenticated
from app.auth.slack import current_session

router = APIRouter(prefix="/v1", tags=["Provider connections"])


@router.get("/connections", response_class=HTMLResponse)
def connections_page(request: Request) -> Response:
    try:
        current_session(request)
    except Unauthenticated:
        # Sign-in finishes on this page (app/auth/slack.py), so one click brings the user back.
        return RedirectResponse(
            "/v1/auth/slack/start", status_code=303, headers={"Cache-Control": "no-store"}
        )
    nonce = secrets.token_urlsafe(24)
    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Connect your accounts</title>
<style nonce="NONCE">
body { font-family: system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; padding: 0 1rem; }
li { display: flex; align-items: center; gap: 1rem; padding: .75rem 0; border-bottom: 1px solid #ddd; }
li strong { flex: 1; }
.state { min-width: 9rem; }
.connected { color: #17702f; }
.attention { color: #a4420a; }
button { padding: .4rem 1rem; }
.notice { padding: .75rem 1rem; border-radius: .4rem; background: #e7f5ea; color: #17702f; }
#done { padding: 1rem; border: 1px solid #17702f; border-radius: .4rem; }
code { background: #f2f2f2; padding: .1rem .3rem; border-radius: .2rem; }
pre { background: #f2f2f2; padding: .75rem; overflow-x: auto; }
</style></head>
<body><main><h1>Connect your accounts</h1>
<p>The Project Review Agent reads your notes from Dropbox, your issues from Trello and the
review meetings it scheduled in Google Calendar. Connect all three, then go back to the
terminal client. Each button takes you to that provider to allow access, then back here.</p>
<p>Trello access lasts one day and Google Calendar access seven days (the Google app is in
testing); after that, come back here and click <strong>Reconnect</strong>.</p>
<p id="notice" class="notice" role="status" hidden></p>
<ul id="providers"></ul>
<p id="status" role="status"></p>
<section id="done" hidden>
<h2>All set</h2>
<p>All three accounts are connected. Next, open the terminal client. Install it once:</p>
<pre>uv tool install https://github.com/Dayana20/sandbox/releases/download/hw3-m2-1.2.0/documentagent-1.2.0-py3-none-any.whl</pre>
<p>then run <code>documentagent</code>, choose <strong>1 (sign in)</strong> and try
<em>Prepare my Friday review for ATLAS</em>. No <code>uv</code>? See
<a href="https://docs.astral.sh/uv/getting-started/installation/">how to install it</a>.
If the terminal then says <code>documentagent</code> is not found, run <code>uv tool update-shell</code>
and open a new terminal.</p>
</section>
</main><script nonce="NONCE">
const PROVIDERS = [["dropbox", "Dropbox"], ["calendar", "Google Calendar"], ["trello", "Trello"]];
const LABELS = {
  connected: ["Connected", "connected"],
  not_connected: ["Not connected", ""],
  reauth_required: ["Needs reconnecting", "attention"],
  revocation_pending: ["Disconnecting...", "attention"],
};
const list = document.getElementById("providers");
const status = document.getElementById("status");
const SIGNED_OUT = "signed out";
let connectedCount = 0;

// Back from a provider (?connected=dropbox): say so once, then drop the query.
const justConnected = new URLSearchParams(window.location.search).get("connected");
const justConnectedName = (PROVIDERS.find(([provider]) => provider === justConnected) || [])[1];
if (justConnectedName) {
  const notice = document.getElementById("notice");
  notice.textContent = "\u2713 " + justConnectedName + " connected.";
  notice.hidden = false;
}
if (window.location.search) history.replaceState(null, "", window.location.pathname);

function showSignIn() {
  status.textContent = "Your sign-in has ended. ";
  const link = document.createElement("a");
  link.href = "/v1/auth/slack/start";
  link.textContent = "Sign in with Slack";
  status.append(link);
}

async function csrf() {
  const me = await fetch("/v1/me", {cache: "no-store"});
  if (!me.ok) throw new Error(SIGNED_OUT);
  return (await me.json()).csrf_token;
}

async function connect(provider, button) {
  button.disabled = true;
  status.textContent = "Opening " + provider + "...";
  try {
    const response = await fetch("/v1/connections/" + provider + "/start", {
      method: "POST", cache: "no-store", headers: {"X-CSRF-Token": await csrf()},
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "Could not start the connection.");
    window.location.assign(data.authorization_url);
  } catch (error) {
    if (error.message === SIGNED_OUT) showSignIn(); else status.textContent = error.message;
    button.disabled = false;
  }
}

async function row(provider, name) {
  const item = document.createElement("li");
  const title = document.createElement("strong");
  title.textContent = name;
  const state = document.createElement("span");
  state.className = "state";
  const button = document.createElement("button");
  button.type = "button";
  item.append(title, state, button);
  list.append(item);
  const response = await fetch("/v1/connections/" + provider, {cache: "no-store"});
  if (response.status === 401) throw new Error(SIGNED_OUT);
  if (!response.ok) {
    state.textContent = "Not available";
    button.remove();
    return;
  }
  const data = await response.json();
  const [label, style] = LABELS[data.status] || [data.status, "attention"];
  state.textContent = label;
  state.className = "state " + style;
  if (data.status === "connected") connectedCount += 1;
  button.textContent = data.status === "connected" ? "Reconnect" : "Connect";
  button.disabled = data.status === "revocation_pending";
  button.addEventListener("click", () => connect(provider, button));
}

(async () => {
  try {
    for (const [provider, name] of PROVIDERS) await row(provider, name);
    document.getElementById("done").hidden = connectedCount !== PROVIDERS.length;
  } catch (error) {
    if (error.message === SIGNED_OUT) showSignIn(); else status.textContent = error.message;
  }
})();
</script></body></html>""".replace("NONCE", nonce)
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        ),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })
