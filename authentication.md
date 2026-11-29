# Local authentication testing

These are local-only prototypes. Slack sessions, provider connections, and
pending authorizations are stored in memory and disappear when the server
restarts. Connecting a provider does not yet make the existing Dropbox,
calendar, or issue operations use that user's credentials. Do not deploy this
setup or use real users' data.

## 1. Prepare

From the repository root, install the dependencies in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

In your local `.env`, configure `ENV=development`, `LOCAL_SLACK_SIGN_IN=1`,
the Slack client ID, client secret, session secret, and callback URL. Set
`LOCAL_DROPBOX_OAUTH=0` and configure `TOKEN_ENCRYPTION_KEY` for provider
connections. Enable only the providers you want to test:

| Provider | Enable flag | Additional settings | Callback |
| --- | --- | --- | --- |
| Dropbox | `LOCAL_USER_DROPBOX_OAUTH=1` | `DROPBOX_APP_KEY`, `DROPBOX_USER_REDIRECT_URI` | `https://localhost:8000/v1/auth/dropbox/callback` |
| Google Calendar | `LOCAL_USER_CALENDAR_OAUTH=1` | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_CALENDAR_REDIRECT_URI` | `https://localhost:8000/v1/auth/calendar/callback` |
| Trello | `LOCAL_USER_TRELLO_OAUTH=1` | `TRELLO_API_KEY`, `TRELLO_APP_SECRET`, `TRELLO_USER_REDIRECT_URI` | `https://localhost:8000/v1/auth/trello/callback` |

Set each callback setting to the URL in the table; use
`https://localhost:8000/v1/auth/slack/callback` for `SLACK_REDIRECT_URI`.
All callbacks must use the same local HTTPS origin. Register the callbacks
and required permissions with the providers as described in the
[README](README.md#local-slack-sign-in-prototype). For Google, also enable
the Calendar API and add your account as a test user if needed.

Keep `.env`, credentials, generated keys, tokens, cookies, and authorization
URLs private and out of version control. See [.env.example](.env.example)
for the setting names; do not overwrite an existing `.env`.

## 2. Start the server and sign in

Create a local HTTPS certificate if you do not already have one; the commands
are in the [Slack setup instructions](README.md#local-slack-sign-in-prototype).
Then start the API from the repository root:

```bash
.venv/bin/python -m uvicorn app.main:app --no-access-log \
  --ssl-keyfile "$HOME/.local-slack-https/key.pem" \
  --ssl-certfile "$HOME/.local-slack-https/cert.pem"
```

Do not use `--reload`: restarting loses the in-memory state. Open
`https://localhost:8000/v1/auth/slack/start` in a browser. If using the
self-signed certificate, only proceed past its warning after verifying the
address is `localhost` and you created the certificate.

Approve Slack sign-in. The browser should return to `/v1/me` with your Slack
workspace and user IDs and a CSRF token. A fresh browser without a session
should receive `401` from `/v1/me`. Do not share the CSRF token.

## 3. Connect and check a provider

In the signed-in browser, while on `https://localhost:8000/v1/me`, open the
developer console. Choose `dropbox`, `calendar`, or `trello` below and run
the snippet. The `/start` endpoints are **POST** requests, not pages to open
directly.

```javascript
(async () => {
  const provider = "dropbox"; // Change to "calendar" or "trello".
  const meResponse = await fetch("/v1/me");
  if (!meResponse.ok) throw new Error(`Slack session failed: ${meResponse.status}`);
  const me = await meResponse.json();
  const result = await fetch(`/v1/connections/${provider}/start`, {
    method: "POST",
    headers: { "X-CSRF-Token": me.csrf_token }
  });
  if (!result.ok) {
    const body = await result.json();
    console.error("Connection failed:", result.status, body.error?.message);
    return;
  }
  window.location.assign((await result.json()).authorization_url);
})();
```

Sign in to the provider and approve access. The browser should return to
`/v1/connections/dropbox`, `/v1/connections/calendar`, or
`/v1/connections/trello` with `status: connected` and an account name.
Before connecting, the corresponding status endpoint returns
`status: not_connected`. Repeat the snippet for each enabled provider.
Trello requests a one-day token; its status becomes `reauth_required` after
the locally recorded expiry.

Dropbox and Trello have been tested successfully with real accounts. Google
Calendar has automated coverage but a successful live connection has not been
confirmed. If Trello reports `App not found`, check that the API key and OAuth
app secret belong to the same Trello app.

## 4. Run automated checks

These do not require live provider authorization:

```bash
.venv/bin/pytest -q tests/auth
.venv/bin/ruff check .
```

To run the full suite with local OAuth routes disabled, regardless of `.env`:

```bash
LOCAL_SLACK_SIGN_IN=0 LOCAL_DROPBOX_OAUTH=0 LOCAL_USER_DROPBOX_OAUTH=0 \
  LOCAL_USER_CALENDAR_OAUTH=0 LOCAL_USER_TRELLO_OAUTH=0 .venv/bin/pytest -q
```

## Troubleshooting

- **Startup fails:** check that enabled providers have their required settings,
  the callback URLs match the Slack HTTPS origin, and the shared Dropbox
  mode is off.
- **401:** sign in with Slack again in the same browser; a server restart
  clears the session.
- **403 on `/start`:** obtain the current CSRF token from `/v1/me` and use
  the snippet above.
- **503:** check that `TOKEN_ENCRYPTION_KEY` is a valid Fernet key; generate
  one using the [Dropbox setup instructions](README.md#local-dropbox-connection-for-a-slack-session).
- **502:** the provider request or account verification failed. Check the
  response's fixed error message in the Network tab and verify the app
  configuration. Do not share response headers, tokens, or authorization URLs.

To sign out, run this from the same browser:

```javascript
(async () => {
  const me = await (await fetch("/v1/me")).json();
  const result = await fetch("/v1/auth/logout", {
    method: "POST", headers: { "X-CSRF-Token": me.csrf_token }
  });
  console.log("Logout status:", result.status); // 204 on success
})();
```
