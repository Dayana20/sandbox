# The Slack bot: deployment (optional, extra credit)

Merged into `hw3-milestone2` with PR #137 (stacked on PR #105, the Slack bot, also merged). **Nothing
here is deployed.** The bot stays optional: a release without its env file is exactly the two-service release it was before, and the
core CLI release does not depend on any of this.

**Packaged again for `hw3-m2-1.1.0`.** Publication run 47015776035 failed on the bot's smoke test: `docbot.blocks` imports
`documentagent.formatter`, which needs `rich`, which the image did not install, so `hw3-m2-1.0.0` shipped without the bot. The image now
pins `rich==15.0.0` (the version CI tests the bot with) and carries the bot and its label again. `hw3-m2-1.0.0` is unchanged and has no
bot; the release tool refuses `--slack-env` for an image without the label.

## 1. Architecture

| Decision | Choice | Why |
| --- | --- | --- |
| Packaging | **The same immutable image** as the API and the agent: `clients/slack/docbot` and the CLI's package `clients/cli/documentagent` are copied in (`Dockerfile`, `.dockerignore`; not their tests or `pyproject.toml`); label `org.docstore.slack-bot=1` | One digest is one release: identity, publication, rollback and evidence stay as they are. Outside the standard library the bot imports `httpx`, `fastapi`, `uvicorn` and, through `documentagent.formatter`, `rich`; all are pinned in `requirements-runtime.txt`. `tests/test_slack_deployment.py` follows the imports module by module, and publication runs `pip check` on the image. `rich` adds `markdown-it-py`, `mdurl` and `pygments` and about 13 MB; the CLI's `keyring` is not on the bot's path and is not installed. `idna` and `opentelemetry-api` are held at the published 1.0.0 image's versions, so the image's other packages are exactly 1.0.0's. Idle memory with `rich` loaded: 50.6 MiB of 128 MiB (Docker Desktop, the overlay's limits; the lab measurement in section 4 is the reference) |
| Service | `slack` in **`compose.slack.yaml`**, an overlay the release tool passes as a second `--file` only with `--slack-env` | `compose.production.yaml` is unchanged, so two-service deployments and their known-good records are byte-for-byte as before; uid 10001, `127.0.0.1:8002`, 128 MiB (65.5 MiB measured at idle), 0.25 CPU, 64 processes, read-only root, no capabilities, no volumes, health check on `/health` |
| Token exchange | Network `slack-api` (internal, `10.254.254.8/29`): the API at `.10` under the name `execution-api`, the bot at `.11`. `DOCBOT_TOKEN_URL=http://execution-api:8000` is set by Compose | `POST /v1/auth/slack/bot-token` is outside the API's HTTPS-origin check and verifies the bot's secret and Slack's signature itself. **From the bot's address the API serves nothing else** (`SLACK_BOT_PEER_ADDRESSES`, set by the overlay; `403` before routing), so this connection cannot reach `/files` or any other route only the gateway's login protects. The gateway answers the token route `404`, even with a valid login |
| User calls | `DOCBOT_API_URL` / `DOCBOT_AGENT_URL` = the production origin and `/agent` (the HTTPS gateway), over the bot's own network `slack-egress` | The API's origin check and the gateway's Bearer forwarding apply exactly as for the CLI. No new trusted address: `FORWARDED_ALLOW_IPS` is unchanged on both services |
| Isolation | The bot is **not** on `backend` (database), `agent-api` or the default network; nothing else is on `slack-egress` | The release tool refuses a rendered Compose that puts the bot anywhere else |

**The bot's internal reach is the token exchange only.** The API refuses every other request from the bot's exact address
(`tests/test_slack_bot_peer_restriction.py`), and the release tool refuses a runtime that would trust that address for forwarded headers.
**Still open, outside this change:** the agent's `agent-api` connection can reach the legacy shared-account routes (`/files`,
`/workflows/meeting`) the same way, because those routes have no authentication in the API.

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
| `/v1/auth/slack/bot-token` (any spelling Nginx normalises to it) | **`404` on both names, even with a valid gateway login**, before the login is checked or anything is forwarded (`location ^~` in both server files; class `GATEWAY_BLOCKED_ROUTES`). The bot reaches it only on its internal network |
| A body over 64 KiB | `413` from the gateway: the most the API verifies (`MAX_BODY_BYTES`, `app/auth/slack_bot.py`) |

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
| Off | The compatibility record, Compose files (`compose.production.yaml` alone), interpolation and started services are **byte-for-byte as before**, so known-good records made before the bot stay compatible |
| On | One digest starts `api`, `agent` and `slack`; identity, readiness (`/health`) and the known-good record cover all three; the record gains the overlay's digest and the bot's env path, names, keyed fingerprint, container and port; `deploy-image-oci.yml` carries the overlay in every bundle |
| Image capability | The bot is started only from an image labelled `org.docstore.slack-bot=1`; checked before replacement and before a rebaseline turns it on |
| Env file | Only `SLACK_SIGNING_SECRET`, `SLACK_BOT_API_SECRET`, `DOCBOT_API_URL` (= the production origin), `DOCBOT_AGENT_URL` (= origin + `/agent`). Refused: a database URL, provider, model or agent settings, other `SLACK_*` secrets, `DOCBOT_TOKEN_URL`, `DOCBOT_DEV_SIGN_IN`; secrets that differ from the API's (compared, never printed); production sign-in off |
| Rendered Compose | Bot on `slack-api` and `slack-egress` only, no volumes, read-only root, fixed token URL, dev sign-in `0`; the API's `SLACK_BOT_PEER_ADDRESSES` equals the bot's address; when off, neither the bot nor the restriction may be rendered |
| Rollback | Replacement and rollback remove every release container the target does not run. Rolling back the **first** release to Milestone 1 removes the agent and the bot. A rollback target recorded without the bot never gets it back. A leftover bot that no release recorded stops a release before anything changes |
| Turning it on or off later | A configuration change: `rebaseline`. It records the current configuration and runs what it says (it removes the bot when turned off) |
| Publication | `publish-image.yml`'s smoke test runs `pip check` on the exact image, checks the label, imports the bot, starts it as uid 10001 (local sign-in, throwaway secret) and requires `/health`; `scripts/recovery/smoke.sh` checks the import when the label is present |

## 4. Lab deployment (after a Slack-capable image is published; not before)

All on the lab VM unless marked. Production follows the same steps after the lab passes.

1. **Subnet overlap (read-only).** The final runbook's check (section 8.4) with this subnet; it must print `no overlap`:

   ```bash
   python3 - <<'PY'
   import ipaddress, json, subprocess
   target = ipaddress.ip_network("10.254.254.8/29")
   run = lambda *a: subprocess.run(list(a), capture_output=True, text=True, check=True).stdout
   seen = [(json.loads(run("sudo", "docker", "network", "inspect", n))[0]["Name"], c["Subnet"])
           for n in run("sudo", "docker", "network", "ls", "-q").split()
           for c in (json.loads(run("sudo", "docker", "network", "inspect", n))[0].get("IPAM") or {}).get("Config") or []
           if c.get("Subnet")]
   seen += [("route", line.split()[0]) for line in run("ip", "-4", "-o", "route", "show").splitlines() if not line.startswith("default")]
   bad = [(n, s) for n, s in seen if ipaddress.ip_network(s, strict=False).overlaps(target)]
   print("CONFLICT" if bad else "no overlap with 10.254.254.8/29", bad or "")
   PY
   ```

2. **Settings.** `SLACK_SIGNING_SECRET` and `SLACK_BOT_API_SECRET` in `~/sandbox/.env`; `~/sandbox/slack.env` from
   `infra/lab/slack.env.example` with the same two values and the lab origin. Both mode 600. Generate the bot secret on the VM, never on
   screen, into both files at once (the signing secret is typed into both from Slack's app page with an editor):

   ```bash
   s=$(openssl rand -hex 32); for f in ~/sandbox/.env ~/sandbox/slack.env; do printf 'SLACK_BOT_API_SECRET=%s\n' "$s" >> "$f"; done; unset s
   grep -c '^SLACK_BOT_API_SECRET=.\{64\}$' ~/sandbox/.env ~/sandbox/slack.env      # 1 each; never cat the files
   ```
3. **Rebaseline** the current release (it must be the Slack-capable image): the usual `rebaseline` command plus
   `--slack-env ~/sandbox/slack.env`. Expected: `rebaselined`; `sudo docker ps` shows `document-storage-slack` healthy.
4. **Restriction proof (read-only).** From the bot's container the API answers only the token route:

   ```bash
   sudo docker exec document-storage-slack python -c "import urllib.request as u, urllib.error as e
   for path in ('/files?path=/projects', '/health'):
       try: u.urlopen('http://execution-api:8000' + path, timeout=5); print(path, 'SERVED: stop')
       except e.HTTPError as x: print(path, x.code)"
   ```

   Expected `403` for both. Anything else: remove `slack.env`, rebaseline, investigate.
5. **Outbound HTTPS from the bot (read-only).** The host firewall must let the Docker bridge reach port 443:

   ```bash
   sudo docker exec document-storage-slack python -c "import urllib.request as u; print(u.urlopen('https://<lab domain>/health', timeout=10).status)"
   ```

   Expected `200`. A timeout means the host's firewall blocks the bridge: fix that before going on (owner: Yashwanth).
6. **Gateway.** Install `infra/nginx/optional/slack-bot.conf` into `/etc/nginx/docstore-optional/`, `nginx -t`, reload; from the laptop
   `CHECK_SLACK_BOT=1 bash scripts/lab_gateway_checks.sh <lab domain>`: every line `PASS` (unsigned callbacks `401` from the bot, the token
   route `404`).
7. **Slack app.** Request URLs `https://<lab domain>/slack/commands` and `/slack/interactions`; users sign in with Slack once.
8. **Memory.** Record the bot's memory at idle and after use, against the 128 MiB limit:

   ```bash
   sudo docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' document-storage-slack     # idle
   # then in Slack: /docagent help, a readiness question, a review with Approve and one with Reject (about 20 requests)
   sudo docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' document-storage-slack     # after
   sudo docker exec document-storage-slack cat /sys/fs/cgroup/memory.peak                       # peak bytes (cgroup v2)
   ```

   Record the three values in `docs/evidence/` (no addresses). A peak above about 100 MiB is a reason to raise the limit before production.
9. **Turning it off.** Remove `slack.env`, rebaseline (the bot container is removed), remove `slack-bot.conf` and reload.

## 5. Integration dependencies

**Resolved:**
- **Token URL.** The bot accepts exactly `DOCBOT_TOKEN_URL=http://execution-api:8000` and nothing broader (commit `5237874`;
  `tests/test_slack_deployment.py::test_the_bot_accepts_the_token_address_compose_gives_it`).
- **#105.** Merged against `hw3-milestone2`, with migration `0011`'s role-existence guard.
- **Publication.** It installs the Slack client exactly as CI does, before type checking.
- **Packaging.** See the note at the top.

**Still open:**

| Owner | Dependency |
| --- | --- |
| **Laya** | The Slack app's `/docagent` command and Interactivity request URLs, and its signing secret |
| **Dayana or Shini** | Approvals for the `ghcr-publishing` and `oci-m2-digest-deployment` environments |
| **Yashwanth** | After the Slack-capable image is published: the lab steps in section 4, then production |
