# The Slack bot: deployment (optional, extra credit)

Branch `yashwanth-hw3-m2-slack-deployment`, stacked on PR #105 (`laya/slack-bot`, `6eb945f`) with `hw3-milestone2` merged in. **Nothing
here is deployed.** The bot stays optional: a release without its env file is exactly the two-service release it was before, and the
core CLI release does not depend on any of this.

## 1. Architecture

| Decision | Choice | Why |
| --- | --- | --- |
| Packaging | **The same immutable image** as the API and the agent: `clients/slack/docbot` and the CLI's HTTP clients (`clients/cli/documentagent`) are copied in (`Dockerfile`, `.dockerignore`); label `org.docstore.slack-bot=1` | One digest is one release: identity, publication, rollback and evidence stay as they are. The bot imports only `httpx`, `fastapi` and `uvicorn`, already pinned runtime dependencies (`tests/test_slack_deployment.py` checks it), so no dependency or provenance change. The earlier separate-image option assumed a new dependency (`rich`) and a release tool that knew two services; neither holds now |
| Service | `slack` in `compose.production.yaml`, behind the `slack` profile | Not rendered or started unless the release tool is given `--slack-env`; uid 10001, `127.0.0.1:8002`, 128 MiB (65.5 MiB measured at idle), 0.25 CPU, 64 processes, read-only root, no capabilities, no volumes, health check on `/health` |
| Token exchange | Network `slack-api` (internal, `10.254.254.8/29`): the API at `.10` under the name `execution-api`, the bot at `.11`. `DOCBOT_TOKEN_URL=http://execution-api:8000` is set by Compose | `POST /v1/auth/slack/bot-token` is outside the API's HTTPS-origin check and verifies the bot's secret and Slack's signature itself. The gateway keeps it behind its login |
| User calls | `DOCBOT_API_URL` / `DOCBOT_AGENT_URL` = the production origin and `/agent` (the HTTPS gateway), over the bot's own network `slack-egress` | The API's origin check and the gateway's Bearer forwarding apply exactly as for the CLI. No new trusted address: `FORWARDED_ALLOW_IPS` is unchanged on both services |
| Isolation | The bot is **not** on `backend` (database), `agent-api` or the default network; nothing else is on `slack-egress` | The release tool refuses a rendered Compose that puts the bot anywhere else |

**Known limitation (same as the agent's today):** on `slack-api` the bot can reach any API route, including the legacy shared-account
routes the gateway protects with its login (`/files`, `/workflows/meeting`), which have no authentication in the API. The agent has the same
reach on `agent-api`. Closing it means authenticating those routes in the API: a separate decision.

## 2. Gateway: two POST routes, one optional file

`infra/nginx/optional/slack-bot.conf` is **not installed by default**. Both 443 servers `include /etc/nginx/docstore-optional/*.conf;`
(an empty or missing directory is fine; Nginx 1.24 tested), so the committed gateway is the same with or without the bot, and removing
the file plus `nginx -t` and a reload turns the routes off.

| Request | Result |
| --- | --- |
| `POST /slack/commands`, `POST /slack/interactions`, exactly as written | To the bot on `127.0.0.1:8002`, **no gateway login** (Slack cannot send one). Slack's headers and body untouched; the caller's `Authorization`, cookie, CSRF token, `X-Bot-Secret`, `Forwarded`, `X-Forwarded-Host/-Port` removed; the protocol header is the gateway's own |
| Any other method on those paths | `405`, `Allow: POST`, never the bot, never a login prompt |
| Any other spelling (`//slack/commands`, `/slack/commands?x=1`, `%63ommands`, `/slack/./commands`, a doubled slash, a trailing slash, other case) | Never the bot: `404` where Nginx's cleaned-up path would have matched, otherwise the gateway login |
| Any other `/slack/...` path | Not routed: the gateway login |
| `/v1/auth/slack/bot-token` | **Not exempt and not routed.** Keeps the Basic login on both names, with or without Slack's headers and the bot secret. The bot calls it on the host, never through the gateway |
| A body over 256 KiB | `413` from the gateway |

The authentication on these two routes is Slack's request signature, checked by the bot on every request and again by the API before any
credential is issued. Nothing here exempts anything else from the login.

**Verified** (`tests/test_nginx_slack_bot_routes.py`, real Nginx 1.24.0, both names): the cases above, plus nine mutations of the snippet,
each caught. **Verified against PR #105's real bot behind the real gateway** (the tests run it when its code is on the branch; skipped
until then): a correctly signed request is accepted; unsigned, wrong secret, stale, future, tampered body, bad timestamp and empty
signature are all `401`; spoofed `Authorization`, cookie, bot secret and forwarded headers, or a valid gateway login, do not make an
unsigned request acceptable. `scripts/lab_gateway_checks.sh` with `CHECK_SLACK_BOT=1` checks the same from outside with no secret.

## 3. Release tool (`scripts/deploy_release.py`)

| Behaviour | Detail |
| --- | --- |
| Turning it on | `--slack-env <file>`; `run_digest_deployment.sh` passes `~/sandbox/slack.env` when that file exists, for every mode, so a deployment, its finalization and its rollback agree |
| Off | The compatibility record, Compose commands (no `--profile`), interpolation and started services are **byte-for-byte as before**, so known-good records made before the bot stay compatible |
| On | One digest starts `api`, `agent` and `slack`; identity, readiness (`/health`) and the known-good record cover all three; the record gains the bot's env path, names, keyed fingerprint, container and port |
| Image capability | The bot is started only from an image labelled `org.docstore.slack-bot=1`; checked before replacement and before a rebaseline turns it on |
| Env file | Only `SLACK_SIGNING_SECRET`, `SLACK_BOT_API_SECRET`, `DOCBOT_API_URL` (= the production origin), `DOCBOT_AGENT_URL` (= origin + `/agent`). Refused: a database URL, provider, model or agent settings, other `SLACK_*` secrets, `DOCBOT_TOKEN_URL`, `DOCBOT_DEV_SIGN_IN`; secrets that differ from the API's (compared, never printed); production sign-in off |
| Rendered Compose | Bot on `slack-api` and `slack-egress` only, no volumes, read-only root, fixed token URL, dev sign-in `0`; when off, the bot must not be rendered at all |
| Rollback | Replacement and rollback remove every release container the target does not run. Rolling back the **first** release to Milestone 1 removes the agent and the bot. A rollback target recorded without the bot never gets it back. A leftover bot that no release recorded stops a release before anything changes |
| Turning it on or off later | A configuration change: `rebaseline`. It records the current configuration and runs what it says (it removes the bot when turned off) |
| Publication | `publish-image.yml`'s smoke test checks the label, imports the bot, starts it as uid 10001 (local sign-in, throwaway secret) and requires `/health`; `scripts/recovery/smoke.sh` checks the import when the label is present |

## 4. Enabling it on a host (after #105 is merged and released; not before)

1. **Subnet:** `10.254.254.8/29` must not overlap anything on the VM: the read-only check in the final runbook (section 8.4) with this subnet.
2. **API settings:** `SLACK_SIGNING_SECRET` and `SLACK_BOT_API_SECRET` in `~/sandbox/.env` (mode 600), both or neither.
3. **Bot settings:** `~/sandbox/slack.env` from `infra/lab/slack.env.example`, mode 600, the same two values, the host's origin.
4. **Rebaseline** the current release (it must be a Slack-capable image). The tool refuses otherwise and says why.
5. **Gateway:** install `infra/nginx/optional/slack-bot.conf` into `/etc/nginx/docstore-optional/`, `nginx -t`, reload; then
   `CHECK_SLACK_BOT=1 bash scripts/lab_gateway_checks.sh <domain>`.
6. **Egress:** from the bot container, `https://<domain>/health` must answer (the host firewall must let the Docker bridge reach port 443).
7. **Slack app:** Request URLs `https://<domain>/slack/commands` and `/slack/interactions`; users sign in with Slack once.
8. **Turning it off:** remove `slack.env`, rebaseline (the bot is removed), remove `slack-bot.conf` and reload.

## 5. Integration dependencies (not done here)

| Owner | Dependency |
| --- | --- |
| **Laya** | `clients/slack/docbot/config.py` accepts only a loopback or HTTPS token URL, so it **refuses** `DOCBOT_TOKEN_URL=http://execution-api:8000` and the containerised bot will not start. Needed: accept the internal API name (for example plain HTTP to the host `execution-api` only). Not changed here |
| **Laya, Shini** | PR #105 updated against `hw3-milestone2`; migration `0011`'s role-existence guard; privilege tests |
| **Laya, Shini** | Publication validation dependencies for the Slack client, if the bot's own tests join the root suite (today they run in their own CI step) |
| **Yashwanth** | After #105's final version: merge it into this branch, rerun `tests/test_slack_deployment.py` and the Nginx suite (the real bot behind the real gateway runs when its code is present), then the lab steps in section 4 |
