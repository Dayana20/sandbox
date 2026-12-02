# The Slack bot: gateway routing and deployment assessment (optional, extra credit)

Written 2026-12-02 from PR #105 (`laya/slack-bot`, `adecd9c`) and PR #103's gateway. **Nothing here is deployed, and the bot is not part of
the core release:** the terminal client and everything in [HW3-M2-GATEWAY-AUTH.md](HW3-M2-GATEWAY-AUTH.md) work without it. This branch
(`yashwanth-hw3-m2-slack-gateway`, no pull request) holds only the gateway side, until the authentication contract in section 2 is agreed with
Laya and Annie.

## 1. What is prepared: two POST routes, one optional file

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

## 2. The authentication contract (to agree before this is merged)

1. **`/v1/auth/slack/bot-token` is internal.** The bot reaches it on the host's loopback (or the Docker network) with `X-Bot-Secret` plus
   Slack's own signed request. The API's production origin check does not cover that path, so it works over plain HTTP. This is why no
   gateway exemption exists or is needed.
2. **Finding: the bot's calls after that are refused in production mode, the same way as the agent's.** The bot sends the 5-minute credential
   to `DOCBOT_API_URL` and `DOCBOT_AGENT_URL`, both `http://127.0.0.1:...` by default and by its README. The API refuses a workflow,
   proposal or whoami request that did not arrive as HTTPS for the production host (`403`), exactly as in
   `test_the_api_refuses_the_agents_plain_http_call_to_the_container_address`. The bot's local stack uses development sign-in (its README), which is why this does not show there.
3. **Do not fix it with a trusted network.** No address, network or "internal" flag may stand in for the origin check or the credential.
4. **Recommended: split the bot's URLs, so it needs nothing from Annie's change.** Everything the bot calls with a user's credential is a
   route the gateway already forwards a Bearer token to (`POST /v1/workflows`, `GET /v1/proposals/{id}`, `POST .../decision`, and the agent's
   `POST /v1/agent/runs` and `.../messages`; the token is an ordinary `sfcli_` credential). So:
   `DOCBOT_API_URL=https://<domain>` and `DOCBOT_AGENT_URL=https://<domain>/agent` for the user's calls, and a **new** setting for the token
   call that stays internal (for example `DOCBOT_TOKEN_URL=http://127.0.0.1:8000`). That is a small change to `clients/slack/docbot` (Laya).
   It adds no trusted address and no bypass, and the bot then behaves like the CLI.
5. **If Annie's design is adopted instead** (the caller says which request it is acting for, and the API trusts the caller's address), the
   bot would need the same, plus its own address in `FORWARDED_ALLOW_IPS`. That widens trust to one more process; prefer 4.
6. **Open questions:** Annie, which of 4 or 5 does the agent's fix use (the bot should not differ)? Laya, will the bot take a separate token
   URL? Shini, the replay table (below).

## 3. Deployment assessment: the minimum reliable approach

**Facts, measured or read from the code:**

| Fact | Value |
| --- | --- |
| Bot memory (PR #105's code, Python 3.14.10, `uvicorn[standard]` 0.54.0, one worker) | **65.5 MiB resident at idle, unchanged after 60 signed requests** (measured locally; made-up secrets, no network). Allow 128 MiB |
| Memory on the 1 GB VM (952 MiB) | Measured peaks: API 364 of 512, agent 127 of 192, database 61 of 192, at least 349 MiB available under load ([capacity](HW3-M2-CAPACITY.md)). The limits already add up to 896 MiB; a 128 MiB bot makes 1024 MiB on paper, about 620 MiB of real peaks |
| What the bot needs | Python 3.14 (its `requires-python`), `fastapi`, `uvicorn`, `httpx` (already in the image) and **`rich`** (the CLI's formatter, which the bot imports) and the `documentagent` and `docbot` packages |
| What the release image holds | `app`, `services`, a few scripts. **Not** `clients/`, **not** `rich`. The production host's Python is 3.12.3 (seen in the preflight), so a host-side virtual environment needs a Python 3.14 that is not installed |
| The release tool | Knows exactly two services (`api`, `agent`): identity, readiness, known-good record and rollback are written for those two (`deploy_release.py`, `api_service`, `agent_service`) |
| The bot's health | `GET /health` on its own port; the gateway never exposes it |

| | A. A service on the host (systemd, a virtual environment) | B. A third service in `compose.production.yaml` (extend the digest-pinned architecture) | C. A separate optional Compose project, its own small image pinned by digest |
| --- | --- | --- | --- |
| Release identity | None: a checkout and whatever `pip` installed | Same digest as the API: good, **but** the image must gain `clients/`, `rich` and a Dockerfile change, so the **core** release image changes for an extra-credit feature, and the tool does not record or verify the third container | Its own digest, recorded by hand in the evidence; the core image is untouched |
| Supervision | systemd `Restart=on-failure` | Docker `restart: unless-stopped` | Docker `restart: unless-stopped` |
| Health | A `curl` on `127.0.0.1:8002/health` by hand | The same in Compose; the tool would ignore it | Compose healthcheck on `/health`; the external check is `CHECK_SLACK_BOT=1` |
| Rollback | Stop the unit; downgrade the checkout by hand | Needs new code in the release tool and its tests (readiness, known-good, rollback for a third service) | `docker compose -p ... down` for the bot; the core release is untouched; the bot's image changes only by pinning a previous digest |
| Can it block the core release? | Needs a new interpreter on the host | **Yes**: image, tool and tests change | **No** |
| Work before the lab | A Python 3.14 install, a unit file, a checkout on the host | A Dockerfile change, a runtime dependency and provenance update, tool changes, tests | One small Dockerfile for `clients/slack` + `clients/cli`, one Compose file, a manual `docker save`/`load` like the rehearsal image |

**Recommendation: C.** It is the only option that cannot delay or change the core CLI release, gives the bot an immutable identity, a
supervisor and a health check, and rolls back by removing one project. B is the right long-term shape if the bot becomes core, and is
not minimal tonight; A adds a host dependency (a second Python) that the platform deliberately avoids. **Not built here:** the
Dockerfile and Compose file for C are written once the contract in section 2 is settled, because the URLs and secrets in them depend on it.

## 4. Exact requirements to run it on the lab (all optional; none is on the core path)

1. **Contract** (section 2) agreed, and the bot's token URL split (Laya).
2. **Database:** migration `0010_slack_request_replays` reviewed by Shini and applied; **and `DELETE` on `slack_request_replays` granted to the API's
   role** (the bot's replay cleanup deletes rows, and `docstore_app` has no `DELETE`; the same defect as for `provider_oauth_transactions`,
   [GATEWAY-AUTH section 9](HW3-M2-GATEWAY-AUTH.md)). Check: `SELECT has_table_privilege('docstore_app','slack_request_replays','DELETE')` prints `t`.
3. **API settings** (in the runtime environment file, never in git): `SLACK_SIGNING_SECRET` (16+ characters) **and** `SLACK_BOT_API_SECRET`
   (32+ characters), both or neither (the API refuses to start with one), on top of the production sign-in settings. Then `rebaseline`.
4. **The bot's own settings:** the same two secrets, the public API and agent URLs, the internal token URL; no `DOCBOT_DEV_SIGN_IN`. Mode 600.
5. **The bot container:** its own image by digest, `user 10001`, `mem_limit 128m`, `pids_limit 64`, `restart: unless-stopped`, port
   `127.0.0.1:8002:8002`, healthcheck on `/health`, joined to the core project's default network (external) and able to reach the public
   name (`extra_hosts: <domain>:host-gateway`, and the firewall must allow the bridge to reach port 443).
6. **Gateway:** `install -d /etc/nginx/docstore-optional`, install `slack-bot.conf` there, `nginx -t`, reload. Then
   `CHECK_SLACK_BOT=1 bash scripts/lab_gateway_checks.sh <domain>`.
7. **Slack app:** Request URLs `https://<domain>/slack/commands` and `/slack/interactions`; scope `commands`; reinstall. Each user signs in with
   Slack once (`/v1/auth/slack/start`).
8. **Verify by hand** in the workspace: `/docagent help`, `readiness <project>`, a review with Approve and Reject, and a user who has not
   signed in (they get the sign-in link).
9. **Rollback:** stop the bot project; remove `slack-bot.conf` and reload (the two routes disappear); unset the two secrets in the API's file and
   `rebaseline` only if the API's routes should go too. The core release is not touched by any step.

## 5. Blockers by owner

| Owner | Blocker |
| --- | --- |
| **Laya** | Split the bot's token URL from its user-call URLs (section 2, item 4); agree the contract; `rich` and the `clients/` packages in whatever image carries the bot |
| **Annie** | The agent's origin-check fix and which mechanism it uses (the bot must not need a different one) |
| **Shini** | Review `0010`; the `DELETE` grants (this and `provider_oauth_transactions`) |
| **Yashwanth** | After the contract: the Dockerfile and Compose file for option C, merge this branch with #103 |
| **Dayana** | Nothing new: Slack sign-in and the allowed-workspace list the bot reuses are hers and already built |
