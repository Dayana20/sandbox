# Local authentication testing

Provider OAuth has a local prototype and separately gated production Dropbox,
Trello, and Google Calendar routes. By default, local Slack sessions, provider connections, and
pending authorizations are stored in memory and disappear when the server
restarts. An opt-in database-backed local mode is described below.
Connecting a provider locally does not make legacy Dropbox or calendar
operations use that user's credentials. With local Trello OAuth enabled,
review-readiness requests that select a list use that user's Trello and Dropbox
connections. Other local workflow paths may still use shared providers.
The opt-in production workflow path has separate user-scoped provider adapters, but does not yet
provide a complete connection-management flow. It requires deployment review
and end-to-end testing before use.

## What changed in the database

We are extending Shini's database infrastructure, not replacing it. The API
reuses the existing SQLAlchemy database setup and `users` table:

| Migration | Purpose |
| --- | --- |
| `0004` | Shini's infrastructure migration grants the agent role access to `agent_runs` on PostgreSQL. |
| `0005` | Adds Slack identities, sessions, provider connections, and Slack/provider OAuth transaction tables linked to existing users. |
| `0006` | Adds `revoked_at` to provider connections. This is a separate migration because some local test databases had already applied `0005`; changing `0005` would not update them. |
| `0007` | Adds independent, hashed CLI credentials with expiry and revocation. |
| `0008` | Serializes provider lifecycle changes and invalidates earlier authorization starts. |
| `0009` | Adds persistent CLI consent, authorization-code, and refresh-token storage. |

`0005` creates the tables; it does not transfer connections from the
in-memory prototype. Those accounts must be connected again when first using
database-backed mode. `0006` leaves existing connections intact and gives
them a null `revoked_at` value. The store ignores revoked records and clears
that value when a connection is saved again. Disconnect behavior and its
provider-specific limitations are described below.

Session tokens and OAuth state are stored as hashes. Provider credentials,
CSRF tokens, and OAuth verifier material are encrypted with
`TOKEN_ENCRYPTION_KEY`, which must be kept separate from the database.
Verifiers must be recoverable for the provider token exchange, so they are
encrypted rather than only hashed. OAuth transactions use one-time
consumption timestamps; sessions use revocation timestamps instead of
database deletes.

The database-backed provider connection mode needs review with the database
owner. In session mode, `/v1/whoami` and `/v1` workflow and
proposal endpoints also accept the Slack session cookie. Their state-changing
requests require the `X-CSRF-Token` returned by `/v1/me`. CLI bearer
credentials are separate from browser sessions; development bearer tokens
remain available only in explicitly configured dev mode, forbidden in production.

## CLI credentials and project discovery

The CLI can use browser-based authorization-code login with PKCE S256.
These routes are implemented and tested locally, but are **not deployed**.
The deployment gateway must forward CLI bearer credentials rather than strip
the Authorization header before API/agent integration can work.

1. Generate a cryptographically random `state` and PKCE verifier; derive the
   S256 challenge. Open `GET /v1/auth/cli/authorize` in the system browser with
   `response_type=code`, `client_id=syncflow-cli`, `redirect_uri`,
   `state`, `code_challenge`, and `code_challenge_method=S256`. The redirect
   URI must be exactly `http://127.0.0.1:<port>/callback`, with no query or
   fragment. Sign in to Slack if needed and approve the request.
2. The browser redirects to the loopback URI with `code` and `state`. The CLI
   must verify `state` against the value it generated before exchanging the
   code.
3. Send `POST /v1/auth/cli/token` as `application/x-www-form-urlencoded`
   with `client_id=syncflow-cli`, `grant_type=authorization_code`, `code`,
   the identical `redirect_uri`, and `code_verifier`. The response contains
   `access_token`, `token_type=Bearer`, `expires_in`, and `refresh_token`.
   Authorization codes expire in five minutes and are single-use.
4. Store the refresh token in the OS keychain. Access tokens last at most
   15 minutes. To refresh, POST to the same token endpoint with
   `client_id=syncflow-cli`, `grant_type=refresh_token`, and `refresh_token`.
   Replace the stored refresh token with the new one. Families expire after
   30 days; reuse of a rotated token revokes the family and its access tokens.
   Serialize refresh requests: a concurrent retry or retry after a lost response
   can trigger replay detection and require signing in again.
5. To log out even after the access token expires, POST to
   `/v1/auth/cli/revoke` with form fields `client_id=syncflow-cli` and
   `token=<refresh_token>`. A successful response is `200`; discard local
   credentials. Revocation invalidates the family and its access tokens.

The lost-device action also revokes pending consent, authorization codes and
CLI refresh-token families. It does not undo already authorized operations.
Production deployment and CLI-to-agent integration tests remain pending. The
gateway forwards a Bearer credential only on the routes that use one
([docs/HW3-M2-GATEWAY-AUTH.md](docs/HW3-M2-GATEWAY-AUTH.md)).

After Slack sign-in, a user can visit `/v1/auth/cli` and explicitly generate a
credential. The page displays it once, without caching it; the user can paste
it into the CLI's `/login --token` command. The API stores only a SHA-256 hash,
not the token. Each token expires seven days after issuance and remains valid
across restarts until revoked, expired, the user is disabled, or the Slack
workspace is no longer allowed.

The page calls `POST /v1/auth/cli/credentials` with the browser session cookie
and `X-CSRF-Token`. The JSON response contains `token` and `expires_at`; never
log or persist the response. The CLI must store the token in its OS keychain and
send `Authorization: Bearer <token>` on requests. Bearer requests do not need a
CSRF token. If both credentials are sent, the explicit Authorization header is
used and an invalid header does not fall back to the cookie.

`POST /v1/auth/cli/logout` revokes the presented bearer credential. It does not
revoke the browser session; browser logout does not revoke CLI credentials.
The CLI must discard its stored credential after a successful logout.

If a device is lost, sign in from a trusted browser and visit `/v1/auth/cli`.
Choose **Sign out other devices** and confirm. This revokes all CLI credentials
and all other browser sessions for the current user, while keeping the current
browser signed in. Provider connections and other users' credentials are not
affected. The button calls `POST /v1/auth/cli/revoke-other-devices` with the
browser session cookie and CSRF token; a CLI bearer credential alone cannot
perform this action. Each affected device must sign in or obtain a new CLI
credential. Database-backed authentication is required.

Revocation blocks subsequent credential checks at the API, but cannot undo
operations already authorized or cancel in-flight requests. It does not revoke
the user's Slack account or prevent a new Slack sign-in; recover a compromised
Slack account through Slack. Agent-side replay rejection and deployed gateway
behavior must also be verified in the integrated two-user test.

`GET /v1/projects` accepts the session cookie or CLI bearer and returns
`{"projects": ["ATLAS", ...]}`: valid project-key folder names under
`/projects` in that user's Dropbox. A missing `/projects` folder returns an
empty list; a missing user connection fails without using the shared account.
The agent must adopt this endpoint instead of the legacy `/files` route.

`GET /v1/connections/trello/lists` accepts the browser session or CLI bearer
credential and returns `{"lists": [{"id": "...", "name": "...", "board": "..."}]}`.
The lists come from the authenticated user's Trello connection. An invalid
Authorization header does not fall back to a browser cookie. The browser
picker page itself still requires a session.

These routes require the database-backed Slack store and migration `0007`.
Production use additionally requires reviewed gateway routing for the browser
page and bearer header; the current Nginx configuration strips Authorization.
The separate CLI-to-agent integration, agent-to-API routing, and live logout
replay tests remain pending.

## Production Slack sign-in (not yet deployed)

Production Slack sign-in is separately gated by `PRODUCTION_SLACK_SIGN_IN=1`.
It requires `ENV=production`, `AUTH_MODE=session`, PostgreSQL `DATABASE_URL`,
valid `TOKEN_ENCRYPTION_KEY`, Slack credentials, a session secret of at least
32 characters, and a nonempty `SLACK_ALLOWED_WORKSPACE_IDS`. Set
`PRODUCTION_AUTH_ORIGIN` to the exact HTTPS origin (without a path) and set
`SLACK_REDIRECT_URI` to that origin followed by `/v1/auth/slack/callback`.
Register the exact callback in the Slack app's **OAuth & Permissions** settings.
The existing IP origin remains the default; replace it with the team's domain
once DNS and TLS are configured. Keep secrets in deployment-managed
configuration, not version control.

`LOCAL_SLACK_SIGN_IN`, `LOCAL_AUTH_DATABASE`, and all local provider OAuth
flags must remain disabled. The production flag uses the database-backed
Slack session store; it does not by itself enable provider connection routes. Existing
legacy provider routes continue using their configured service accounts.
Production `/v1` workflows resolve Dropbox credentials from the signed-in
user's stored connection, without falling back to the shared Dropbox account.
Calendar workflows refresh the signed-in user's stored credential. Trello
workflow reads use the signed-in user's OAuth connection and require an
explicit `trello_list_id` in each workflow request; this list ID is recorded
with the workflow. Trello checks that user's access to the selected list.
The `/v1/trello-picker` page offers a list selector and runs the read-only
review-readiness workflow. Its `/v1/connections/trello/lists` endpoint discovers
open lists using the signed-in user's credentials.
Production Dropbox, Trello, and Google Calendar OAuth routes are separately gated by
`PRODUCTION_USER_DROPBOX_OAUTH`, `PRODUCTION_USER_TRELLO_OAUTH`, and
`PRODUCTION_USER_CALENDAR_OAUTH` (all default to `0`). If enabled, set their
app credentials and register their exact `DROPBOX_USER_REDIRECT_URI`,
`TRELLO_USER_REDIRECT_URI`, and `GOOGLE_CALENDAR_REDIRECT_URI` callbacks on the
same HTTPS origin as Slack. The routes check session, CSRF, user and transaction
binding and store encrypted credentials in the database. Restart the app after
changing configuration. Provider disconnect is implemented as described below,
but real-provider revocation and the agent's real-session flow need integrated testing;
**do not treat this as a complete production-ready user flow**.

Google prohibits raw non-localhost IP addresses in production OAuth redirect
hosts, so Calendar requires a publicly hosted HTTPS domain and registered
callback. For the team's domain, configure
`GOOGLE_CALENDAR_REDIRECT_URI=https://syncflow.duckdns.org/v1/auth/calendar/callback`
and `PRODUCTION_AUTH_ORIGIN=https://syncflow.duckdns.org`. Enable the Google
Calendar API, configure the OAuth consent screen and test users as needed,
and register the exact redirect URI on a Web application OAuth client. The
client requests `openid`, `email`, and
`https://www.googleapis.com/auth/calendar.events` (read and write events); public
use may require Google verification. For an external app in Testing, Google
expires Calendar test-user authorizations and refresh tokens after seven days;
users must reconnect. Keep `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in deployment-managed configuration. Google must accept
the registered callback and a real flow must be tested before rollout.
See [Google's redirect URI rules](https://developers.google.com/identity/protocols/oauth2/web-server#uri-validation).

HTTPS is terminated by Nginx. The API rejects authentication and selected
workflow requests unless its ASGI scope reports the production HTTPS origin.
The deployment owner must configure Uvicorn to trust forwarded headers only
from the verified Nginx peer address and confirm that address is stable and
not reachable by untrusted senders. Do not use wildcard proxy trust. Nginx
overwrites `X-Forwarded-Proto` on every proxied request, and drops a client's
own `Forwarded`, `X-Forwarded-Host` and `X-Forwarded-Port`. Set
`FORWARDED_ALLOW_IPS` (read by Uvicorn) in the runtime environment file to the
gateway's exact address as the API container sees it; `scripts/deploy_release.py`
refuses a wildcard, a name or a network there, and refuses production sign-in
without it. How to find the address and prove it is in
[docs/HW3-M2-GATEWAY-AUTH.md](docs/HW3-M2-GATEWAY-AUTH.md).

The gateway's own map is [`infra/nginx/document-storage.conf`](infra/nginx/document-storage.conf)
(the former opt-in `slack-auth-map.conf` is folded into it, so there is one map
and nothing to install separately). It bypasses Basic auth only for Slack login,
session identity/logout, CLI credential and project routes, Dropbox, Trello, and
Calendar connection routes, the list picker, the specified `/v1` workflow and
proposal methods, and the five agent run routes; the API (or the agent, which asks
the API) must enforce session and CSRF checks on those paths. All other paths
retain the gateway login. A second map lets the terminal client's
`Authorization: Bearer sfcli_...` header through, only on the routes that use it,
and only in exactly that shape; the gateway's Basic login is never forwarded.
The session cookie and `X-CSRF-Token` pass through as sent. Those routes are
reachable without the gateway login, so enable them only on an API in production
session mode (`PRODUCTION_SLACK_SIGN_IN=1`): on an API running development
authentication, do not expose them.

Before any rollout, register callbacks on the chosen origin, confirm the
providers accept them, and verify
real Slack sign-in, allowed and rejected workspaces, HTTPS proxy handling,
secure cookies, CSRF, logout, session expiry, and restart persistence with
the deployment PostgreSQL version. Roll back the gateway map and disable the
production flag if verification fails. Production readiness is not established
by the local test suite.

The production session tests use SQLite by default. To run them against
PostgreSQL, set `AUTH_TEST_DATABASE_URL` to a **disposable** PostgreSQL database
whose user can create and drop test schemas, then run
`pytest -q tests/auth/test_production_slack.py tests/auth/test_database_slack.py`.
CI uses its disposable PostgreSQL 17 service for these tests.

## 1. Prepare

From the repository root, install the dependencies in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

In your local `.env`, configure `ENV=development`, `LOCAL_SLACK_SIGN_IN=1`,
the Slack client ID, client secret, session secret, callback URL, and
`SLACK_ALLOWED_WORKSPACE_IDS` to a comma-separated list of permitted Slack
workspace IDs (not workspace names). At least one ID is required. After
verifying Slack's identity response, sign-in rejects workspaces outside the
list. Each session request also checks the list; restarting with an ID removed
blocks its existing sessions. Set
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

Keep `.env`, credentials, generated keys, tokens, cookies, authorization URLs,
and database files private and out of version control. See
[.env.example](.env.example) for the setting names; do not overwrite an
existing `.env`.

### Enable and migrate the local database

Stop the API first. From the repository root, in the same Terminal where you
will start the API, select a **local test database**:

```bash
export DATABASE_URL="sqlite:///./auth-local-test.db"
export ENV=development
export LOCAL_SLACK_SIGN_IN=1
export LOCAL_DROPBOX_OAUTH=0
export LOCAL_AUTH_DATABASE=1
export LOCAL_USER_DROPBOX_OAUTH=1
export LOCAL_USER_CALENDAR_OAUTH=1
export LOCAL_USER_TRELLO_OAUTH=1
```

The file name above is an example. If you already tested with it, these steps
upgrade that existing database and preserve its records. If you prefer a
fresh test, choose a **different, unused file name** in `DATABASE_URL`; do not
delete or overwrite an existing database. Keep the same
`TOKEN_ENCRYPTION_KEY` to read credentials and sessions already stored in it.
Only enable providers for which you have configured the credentials and
callbacks above; set any other provider flag to `0`.

Check and apply migrations to that exact SQLite URL:

```bash
.venv/bin/alembic heads
.venv/bin/alembic -x "url=$DATABASE_URL" current
.venv/bin/alembic -x "url=$DATABASE_URL" upgrade head
.venv/bin/alembic -x "url=$DATABASE_URL" current
```

`heads` should show `0008 (head)`, and the final `current` should show
`0008 (head)`. An existing `0007` database needs the additive `0008`
upgrades. A fresh database runs all earlier migrations in order. The explicit
`-x` URL ensures Alembic targets this test database even if
`MIGRATION_DATABASE_URL` is set elsewhere. Never use these local commands on
a shared or production database; coordinate those migrations with the
database owner.

## 2. Start the server and sign in

Create a local HTTPS certificate if you do not already have one; the commands
are in the [Slack setup instructions](README.md#local-slack-sign-in-prototype).
Then start the API from the repository root:

```bash
.venv/bin/python -m uvicorn app.main:app --no-access-log \
  --ssl-keyfile "$HOME/.local-slack-https/key.pem" \
  --ssl-certfile "$HOME/.local-slack-https/cert.pem"
```

Do not use `--reload` during sign-in. In default in-memory mode, restarting
loses the state; the opt-in database mode retains sessions and connections.
Open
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

With Trello and Dropbox connected, open `https://localhost:8000/v1/trello-picker`
to select an open board/list and run review readiness. Trello and Dropbox reads
use the signed-in user's connections and do not fall back to shared credentials.
Calendar still uses the configured service provider; this local picker is not
a fully isolated multi-provider flow. Existing local workflow requests without
`trello_list_id` continue to use configured shared providers.

Dropbox, Google Calendar, and Trello have been connected with real accounts
in local testing. If Trello reports `App not found`, check that the API key
and OAuth app secret belong to the same Trello app.

### Disconnect and reconnect

The enabled provider routes accept `POST /v1/connections/{provider}/disconnect`
for `dropbox`, `calendar`, or `trello`. Browser requests require a Slack session
and CSRF token; database-backed CLI bearer credentials are also accepted.
Disconnect blocks subsequent user-scoped access and invalidates earlier OAuth
transactions, including callbacks already exchanging credentials. Operations
that already obtained credentials or started provider requests are not cancelled.

Dropbox and Trello attempt provider-side revocation. The API returns
`{"status":"disconnected","provider_revocation":"confirmed"}` only when the
provider confirms success, and then erases the stored encrypted credential.
On an error or uncertain outcome, it returns `502`, keeps local access blocked,
and retains the encrypted credential for retry. The status endpoint returns
`revocation_pending`; repeat the disconnect request to retry. Reconnection is
blocked while revocation is pending. A provider may reject a retry after it
already processed a request whose response was lost; in that case, the API
cannot safely claim success and an operator must investigate rather than bypass
the pending state. Revoking a grant can affect other uses of the same provider
account or grant. Test with disposable accounts first.

Calendar disconnect is **local only** and erases the local credential. Its
response says `provider_revocation: "manual"`; to remove Google's project-wide
grant, use [Google account third-party connections](https://myaccount.google.com/connections).
Removing that grant can affect other clients and scopes in the same Google
Cloud project. An already-running OAuth callback can still receive credentials
from the provider after local disconnect, although it cannot save them.

In the signed-in browser, on `https://localhost:8000/v1/me`, open the developer
console and run the following for an account you are willing to disconnect:

```javascript
(async () => {
  const provider = "dropbox"; // Change to "trello" or "calendar".
  const me = await fetch("/v1/me", {cache: "no-store"}).then(r => r.json());
  const result = await fetch(`/v1/connections/${provider}/disconnect`, {
    method: "POST",
    headers: {"X-CSRF-Token": me.csrf_token}
  });
  console.log(result.status, await result.json());
})();
```

Open the corresponding `/v1/connections/{provider}` status page afterward.
It should show `not_connected` on success or `revocation_pending` on an
unconfirmed Dropbox/Trello revocation. Repeat the connection snippet above to
reconnect only after disconnect succeeds. Real provider behavior, especially
Trello's OAuth 1.0 token deletion, must still be verified with a disposable
account; mocked tests do not establish that the provider accepted a request.

### Verify the database-backed flow survives a restart

With `LOCAL_AUTH_DATABASE=1`, stop the API with Ctrl+C and restart it using
the same Terminal, database URL, and encryption key. In the same browser,
open `/v1/me` and each enabled status page:

- `https://localhost:8000/v1/connections/dropbox`
- `https://localhost:8000/v1/connections/calendar`
- `https://localhost:8000/v1/connections/trello`

Your session and previously connected accounts should still appear, provided
the session has not expired or been revoked. A different signed-in Slack
user should not see those connections. This checks persistence and status,
not whether provider file, calendar, or issue operations use that user's
credentials.

## 4. Run automated checks

These do not require live provider authorization:

```bash
.venv/bin/pytest -q tests/auth
.venv/bin/ruff check .
```

For the migration and database-backed store tests specifically:

```bash
.venv/bin/pytest -q \
  tests/auth/test_auth_schema.py \
  tests/auth/test_auth_migration_upgrade.py \
  tests/auth/test_database_connection_store.py \
  tests/auth/test_database_slack.py \
  tests/test_migrations.py
```

These commands use temporary SQLite databases by default. The migration test
can use `MIGRATION_TEST_DATABASE_URL` and the database Slack test can use
`AUTH_TEST_DATABASE_URL` for PostgreSQL; point them **only to disposable test
databases**, since the migration test upgrades and downgrades its target.
PostgreSQL 15 has been tested; PostgreSQL 17 verification remains outstanding.

To run the full suite with local OAuth routes disabled, regardless of `.env`:

```bash
LOCAL_SLACK_SIGN_IN=0 LOCAL_DROPBOX_OAUTH=0 LOCAL_USER_DROPBOX_OAUTH=0 \
  LOCAL_USER_CALENDAR_OAUTH=0 LOCAL_USER_TRELLO_OAUTH=0 \
  LOCAL_AUTH_DATABASE=0 .venv/bin/pytest -q
```

## Troubleshooting

- **Startup fails:** check that enabled providers have their required settings,
  the callback URLs match the Slack HTTPS origin, and the shared Dropbox
  mode is off.
- **401:** sign in with Slack again in the same browser. In-memory sessions
  are cleared by a restart; database sessions can expire or be revoked.
- **Missing table or column:** stop the API and check that the selected test
  database is at migration `0006`, following the steps above.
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
