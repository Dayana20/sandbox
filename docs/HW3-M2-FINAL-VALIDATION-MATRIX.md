# HW3 Milestone 2: final live validation matrix

Companion to [HW3-M2-FINAL-EXECUTION-RUNBOOK.md](HW3-M2-FINAL-EXECUTION-RUNBOOK.md) (section numbers below refer to it).
Written 2026-12-02 at `721326a`. **No row has been run.** The **Result** column is empty on purpose; whoever runs a row
fills it in with the date, the release identity (commit and image ID) and `pass`, `fail` or `not run (why)`. A row is never
marked `pass` because a script or a unit test exists.

## How to read this

| Column | Meaning |
| --- | --- |
| **ID** | Stable identifier. `M` = mandatory for the core release; `O` = optional (Slack bot extra credit) |
| **Env** | `Lab` (Phase 5C), `6B` (repeat on the published digest), `Prod` (Phase 6D) |
| **Pre** | Prerequisites beyond the phase's own |
| **Steps** | Exact actions. Labels as in the runbook: `[browser]`, `[Git Bash]`, `[lab SSH]`, `[prod SSH]` |
| **Expected** | What passes |
| **Evidence** | What to keep (sanitized: no address, token, cookie, password or raw log) |
| **On failure** | What to do; who owns the fix |
| **Existing evidence** | What exists today, so the row can be judged against it |

**Common rules.** Use only the two dedicated test users (`U1`, `U2`) from an allowed Slack workspace, each with their
own Dropbox, Trello and Google test accounts and a dedicated test project folder (`/projects/<TESTKEY>/`) and Trello
board. Never connect a real person's account, never approve a proposal that writes outside the test folder, never
delete provider data. Browser checks use the browser's developer tools; **do not copy a cookie or token into a terminal**.
Database checks run as the schema owner over the local socket and print counts or booleans:

```bash
# [lab SSH] or [prod SSH]
q() { sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' <<< "$1"; }
```

`<U1-id>` is the user id `GET /v1/whoami` returns for `U1` (a pseudonymous id; keep it out of the repository).

## 1. Authentication

| ID | Env | Objective | Pre | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AUTH-01 M | Lab, 6B, Prod | Slack browser sign-in through the gateway | Sign-in rebaselined (runbook 6.10 / 11.4); Slack callback registered for the origin | `[browser]` open `https://<origin>/v1/auth/slack/start`, sign in as `U1`, approve; then open `/v1/me` | Redirect back to the origin; `/v1/me` `200` with `U1`'s identity and a `csrf_token` field; no gateway login box at any point | Screenshot of `/v1/me` with ids blurred; timestamp | Check `PRODUCTION_AUTH_ORIGIN`, `SLACK_REDIRECT_URI`, the callback in Slack, `FORWARDED_ALLOW_IPS` (403 "Production HTTPS origin required" means the proxy trust is wrong). Dayana, Yashwanth | None live. Tests with made-up settings (`tests/test_gateway_end_to_end.py`) | |
| AUTH-02 M | Lab, Prod | Unauthorized workspace refused | A Slack account in a workspace **not** in `SLACK_ALLOWED_WORKSPACE_IDS` | `[browser]` private window: `/v1/auth/slack/start`, sign in with that account; then `/v1/whoami` | Sign-in refused with an error page or `403`; no session cookie set; `/v1/whoami` `401` | Screenshot of the refusal; cookie list empty for the origin | **Security stop.** Do not open to users. Dayana | None live | |
| AUTH-03 M | Lab, Prod | Session cookie attributes | AUTH-01 | `[browser]` developer tools, Application, Cookies, the origin | `local_slack_session`: `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`; expiry at most 8 h after sign-in; no cookie for the other name | Screenshot of the attribute row (value hidden) | Dayana | Tests (gateway end-to-end) | |
| AUTH-04 M | Lab, Prod | HTTPS origin enforcement | AUTH-01; on the VM | `[lab SSH]`/`[prod SSH]`: the three requests of [GATEWAY-AUTH stage B step 9](HW3-M2-GATEWAY-AUTH.md#stage-b-production-sign-in-with-slack-only-provider-flags-stay-0) with the origin's host. `[browser]` Prod only: open `https://<production address>/v1/auth/slack/start` (the address name) | `401`, `403`, `403`. The address name is refused by the API (`403`), because only the domain is the production origin | The three status codes; screenshot of the 403 | First code `403`: proxy address not trusted (runbook 6.9/11.4). Last code `401`: trust too broad, **stop**. Yashwanth | Tests only | |
| AUTH-05 M | Lab, Prod | CSRF protection on writes | AUTH-01 | `[browser]` console on the origin: `fetch('/v1/workflows',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.status)`; then with the token: `fetch('/v1/me').then(r=>r.json()).then(m=>fetch('/v1/workflows',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':m.csrf_token},body:'{}'})).then(r=>r.status)` | First `403` (CSRF); second **not** `403` (a validation error such as `422` shows CSRF passed and nothing was created) | The two status codes | Dayana | Tests | |
| AUTH-06 M | Lab, 6B, Prod | CLI PKCE sign-in | CLI installed (`pip install -e clients/cli`); AUTH-01 user | `[Git Bash]` `DOCUMENTAGENT_API_URL=https://<origin> DOCUMENTAGENT_AGENT_URL=https://<origin>/agent documentagent login`, approve in the browser; then `documentagent whoami` | Browser consent page, redirect to `http://127.0.0.1:<port>/callback`, "signed in"; `whoami` prints `U1`'s id | Terminal lines with the id masked | `401` on `whoami`: check the gateway forwards `Bearer sfcli_...` (`lab_gateway_checks.sh`). Laya, Dayana | Server side tested; client tested against the in-process stack (`clients/cli/tests`) | |
| AUTH-07 M | Lab | CLI token refresh | AUTH-06 | Wait at least 16 minutes after login (access token lasts 15); `documentagent whoami`; `[lab SSH]` `q "select count(*) from cli_refresh_tokens r join cli_token_families f on f.id=r.family_id where f.user_id='<U1-id>' and r.consumed_at is not null;"` before and after | `whoami` works with no new browser step; the consumed count rises by one | Counts and timestamps | Laya | Tests | |
| AUTH-08 M | Lab, Prod | CLI logout revokes the family | AUTH-06 | `documentagent logout`; `documentagent whoami`; `q "select count(*) from cli_token_families where user_id='<U1-id>' and revoked_at is null;"` | `whoami` reports not signed in (or `401`); open families for `U1` fall by one. **Lost device:** sign in again on a second terminal, then `[browser]` `/v1/auth/cli`, **Sign out other devices**: that terminal's next `whoami` is `401` | Counts; terminal lines | **Security stop** if a revoked credential still works. Laya, Dayana | Tests | |
| AUTH-09 M | Lab | Expired and malformed credentials | Lab only (changes a test user's row) | Malformed and made-up: `bash scripts/lab_gateway_checks.sh "$LAB_DOMAIN"` rows for a made-up token, a `dev:` token and a wrong Basic login. Expired: `q "update auth_sessions set expires_at = now() - interval '1 minute' where user_id='<U2-id>';"` then `[browser]` as `U2`: `/v1/me` | Script rows `PASS`; `U2` gets `401` and must sign in again | Script output; status | **Never run the `update` on production.** Dayana | Tests | |
| AUTH-10 M | Lab, Prod | Sessions and CLI credentials survive a restart | AUTH-01, AUTH-06 | `[lab SSH]` `sudo docker restart document-storage-api`; wait for `/health/ready` `200`; `[browser]` `/v1/me`; `documentagent whoami` | Both still signed in (database-backed) | Status lines | Dayana | Local only (authentication.md) | |
| AUTH-11 M | Lab, Prod | Gateway login is not user authentication | Gateway password known to the operator | `[Git Bash]` `curl -s -o /dev/null -w '%{http_code} ' -u <gateway login> https://<origin>/v1/whoami; curl -s -D - -o /dev/null https://<origin>/files \| grep -i www-authenticate` | `/v1/whoami` with a valid gateway login: `401` JSON from the API (no `WWW-Authenticate: Basic`); `/files` without login: `WWW-Authenticate: Basic` | Two lines | **Security stop** if the gateway login reaches user data. Yashwanth | Tests and lab script | |
| AUTH-12 M | Lab, Prod | Browser logout | AUTH-01 | `[browser]` sign out (UI, `POST /v1/auth/logout`); then `/v1/whoami` | `401`; the old cookie is refused | Status | Dayana | Tests | |

## 2. Provider integrations

Turn on one provider at a time, in this order: **Dropbox, Trello, Google Calendar** (runbook 7 and 11.5). With sign-in on,
**workflows use only the caller's own connections**. The legacy routes (`/files`, `/workflows/meeting`, `/health/provider`)
use the **shared** accounts and stay behind the gateway login; they are tested only as "still protected, still working".

| ID | Env | Objective | Pre | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PROV-00 M | Lab, Prod | Real role permissions, before any connect | Database at `0010` | `q "select has_table_privilege('docstore_app','provider_oauth_transactions','DELETE'), has_table_privilege('docstore_app','provider_connections','DELETE'), has_table_privilege('docstore_agent','provider_connections','SELECT'), has_table_privilege('docstore_agent','agent_runs','SELECT');"` and `scripts/db/health.sh` (with `COMPOSE_FILE=compose.data.yaml`) | `t\|f\|f\|t`; health five `ok` (app role not superuser, cannot create tables; agent role reads only `agent_runs`) | The line | `f` first: migration `0010` missing; stop. Shini | `tests/test_db_role_privileges.py` (PostgreSQL in CI) | |
| PROV-01 M | Lab, Prod | Dropbox: connect | `PRODUCTION_USER_DROPBOX_OAUTH=1` rebaselined; callback registered | `[browser]` as `U1`, start the Dropbox connection (`POST /v1/connections/dropbox/start` from the UI), approve with `U1`'s Dropbox; then `GET /v1/connections/dropbox`; `q "select provider,status,count(*) from provider_connections group by 1,2;"` | Status connected; one `storage` row `connected`; `provider_oauth_transactions` for `U1` cleared (`q "select count(*) from provider_oauth_transactions where user_id='<U1-id>';"` is `0`) | Status JSON (account name masked); counts | A database error on completion: the `DELETE` grant (PROV-00). Dayana | None live | |
| PROV-02 M | Lab, Prod | Dropbox: use | PROV-01; `/projects/<TESTKEY>/` exists in `U1`'s Dropbox | `GET /v1/projects` (browser or `documentagent` menu); run `documentagent readiness <TESTKEY> --list <U1 list id>` once Trello is on (before that, expect `400 Select a valid Trello list ID.`) | `/v1/projects` lists `U1`'s folders, not the shared account's | Project names list (test names only) | Dayana | None live | |
| PROV-03 M | Lab, 6B, Prod | Dropbox: disconnect, reconnect, persistence | PROV-01 | Disconnect (`POST /v1/connections/dropbox/disconnect` via the UI); `GET /v1/connections/dropbox`; `GET /v1/projects`; reconnect; restart the API; `GET /v1/connections/dropbox` | Disconnected → `/v1/projects` refuses (not connected); `revoked_at` set (`q "select count(*) from provider_connections where user_id='<U1-id>' and provider='storage' and revoked_at is not null;"` ≥ 1); reconnect works; still connected after restart (encrypted with `TOKEN_ENCRYPTION_KEY`) | Statuses; counts | Reconnect fails with a database error: grants. Persistence fails: `TOKEN_ENCRYPTION_KEY` changed. Dayana | None live | |
| PROV-04 M | Lab, Prod | Trello: connect, list picker through the gateway | `PRODUCTION_USER_TRELLO_OAUTH=1` rebaselined; callback registered | Connect as `U1`; `[browser]` `/v1/trello-picker`; CLI menu list picker (`GET /v1/connections/trello/lists` with the Bearer token through the gateway) | Lists from `U1`'s test board; the CLI shows the same lists; `/v1/connections/trello/lists` with a made-up token is `401` from the API | Screenshot of picker (board names only); CLI output | `401` with `WWW-Authenticate: Basic` on the list route: gateway map. Yashwanth, Dayana | Gateway tests (PR #103) | |
| PROV-05 M | Lab, Prod | Trello: use, disconnect, reconnect, persistence | PROV-04 | `documentagent readiness <TESTKEY> --list <id>`; disconnect; repeat (expect the issues step to fail); reconnect; restart; repeat | Readiness reads `U1`'s cards; after disconnect the workflow ends `partially_completed` with the issues step failed; works again after reconnect and restart | Workflow statuses | Dayana | None live | |
| PROV-06 M | Lab, Prod | Google Calendar: connect, use, disconnect, reconnect, persistence | `PRODUCTION_USER_CALENDAR_OAUTH=1` rebaselined; callback registered on the **domain**; consent screen in Testing with both test users added | As PROV-03 for `calendar`; use = a review with `schedule_meeting` in the test calendar, approved by `U1`, then the event deleted by hand in the test calendar | Event appears in `U1`'s test calendar only after approval; disconnect makes the calendar step fail; reconnect works. Note: Google may expire Testing-mode grants after 7 days | Statuses; event screenshot (title only) | Dayana | None live | |
| PROV-07 M | Lab, Prod | Legacy shared routes unchanged and protected | Gateway login | `[Git Bash]` `curl -s -o /dev/null -w '%{http_code}\n' https://<origin>/files` (no login) and `curl -s -o /dev/null -w '%{http_code}\n' -u <gateway login> https://<origin>/health/provider` | `401` with Basic; `200` with the login (shared Dropbox works) | Two codes | Prod: B-4 (shared values). Yashwanth, Dayana | 20/20 production checks before and after the Docker migration | |
| PROV-08 M | Lab, Prod | Workflows never fall back to the shared accounts | All three providers on; `U2` has **not** connected Dropbox | As `U2`: `documentagent readiness <TESTKEY> --list <U2 list id>` | Storage step fails as not connected; nothing is read from the shared account (`U1`'s or the team's folders never appear) | Workflow JSON (ids masked) | **Security stop.** Dayana | Code inspection (`app/api/routes/v1_workflows.py`) | |

## 3. Two-user isolation

Run after section 2, with `U1` and `U2` both fully connected to **different** test accounts. Each negative test uses an
id that belongs to the other user, read from that user's own session.

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ISO-01 M | Lab, 6B, Prod | Provider connections are per user | `GET /v1/connections/{dropbox,trello,calendar}` as `U1` and as `U2` | Each sees only their own account names | Masked screenshots | **Security stop** (all ISO rows). Dayana | None live | |
| ISO-02 M | Lab, Prod | Project discovery is per user | `GET /v1/projects` as each; agent `find_projects` for each ("which projects do I have?") | Each sees only their own folders, through the API and through the agent (B-3 fixed) | Lists | Annie, Dayana | Phase 2: 0 leaks in 40 checks (fake providers) | |
| ISO-03 M | Lab, Prod | Workflows and results | `U1` runs readiness; note `wf_` id. As `U2`: `GET /v1/workflows/<U1 wf id>` | `404` for `U2` (not `403` leaking existence) | Codes | Shini | Phase 2 and Annie's checks (fake providers) | |
| ISO-04 M | Lab, Prod | Pending proposals and approval | `U1` prepares a review (proposal `pr_`). As `U2`: `GET /v1/proposals/<id>` and `POST /v1/proposals/<id>/decision` with `approve` | `404` for both; the proposal stays `awaiting_approval` for `U1` | Codes; status | Shini | `verify_restore.sh` isolation checks; 0 unapproved writes in 33 checks (Annie) | |
| ISO-05 M | Lab, 6B, Prod | Agent runs | `U1` starts an agent run (`documentagent ask "..."`), note `run_` id. As `U2`: `GET /agent/v1/agent/runs/<id>` and `POST .../<id>/cancel` | `404` for `U2`; `U1`'s run unaffected | Codes | Annie | Phase 2 (scripted model) | |
| ISO-06 M | Lab, Prod | CLI credentials | `U1` and `U2` each log in on separate terminals (`DOCUMENTAGENT_SESSION_STORE=file` with different `HOME`s); `U1` logs out | `U2`'s `whoami` unaffected; `U1`'s refused | Lines | Laya | Tests | |
| ISO-07 M | Lab, Prod | Agent acts with the caller's credentials | `U1` and `U2` each ask the agent to prepare a review for their own `<TESTKEY>`; each approves their own proposal | Each document is saved in that user's **own** Dropbox test folder; nothing appears in the shared account or in the other user's; the API access lines for the agent's calls carry the caller's request id (`OBS-01`) | Folder listings (names only); log lines (ids only) | Annie (B-1 to B-3), Dayana | None (blocked by B-1 to B-3) | |
| ISO-08 M | Lab | A proposal approved by its owner writes once | `U1` approves a proposal twice (double click, or the CLI twice) | One document; the second decision is refused or returns the first outcome | Dropbox listing; statuses | Shini | Tests; Annie's approval-safety demo (`docs/evidence/m2-approval-safety.md`) | |

## 4. Agent and recovery

| ID | Env | Objective | Pre | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AGT-01 M | Lab, 6B, Prod | Baseline signed-in run with the fake model | B-1, B-2, B-3 merged; `AGENT_MODEL_PROVIDER=fake` | `documentagent ask "is <TESTKEY> ready for review?"` as `U1` (CLI token) and once through the browser session | Run `completed`; a `review_readiness` workflow started with `U1`'s list id; two former `xfail` tests now pass in CI | Run JSON (ids masked); CI run id | `502 execution_api_error (forbidden)`: B-2 not fixed. `400 Select a valid Trello list ID.`: B-1 not fixed. Annie | Strict `xfail` today (`tests/test_gateway_end_to_end.py`) | |
| AGT-02 M | Lab, Prod | Real model activation | Owner authorization, key, spending limit | runbook 11.6; then AGT-01 again, five questions | Runs `completed`; operations view shows model calls, tokens and estimated cost (prices set) | Status view snapshot | Pause new runs (`touch /tmp/docstore-agent.paused` in the agent container); put the previous `agent.env` back and rebaseline. Annie | Annie's evaluation (laptop): p95 20.6 s, about $0.0006 per task | |
| AGT-03 M | Lab | D1: interrupted run is settled | AGT-01 | Start a run; when its status is `running`, `sudo docker kill -s KILL document-storage-agent`; after restart wait 150 s (`STALE_AFTER`); `GET` the run; `sudo docker logs document-storage-agent 2>&1 \| grep startup_settled` | Run `interrupted` (or `cancelled` if a cancel was requested) with the "interrupted before it finished" answer; it is **not** re-run; a workflow it already started is visible to the user and its proposal is still unapproved | Run JSON; log line (no ids in the repository) | Annie | Measured D1 on `d932d82` (runs stuck forever); fix in PR #92 not yet run live | |
| AGT-04 M | Lab | D2: database outage during a run | AGT-01 | Start a run; `sudo docker stop document-storage-db`; send a follow-up or new run; `sudo docker start document-storage-db`; wait; `GET` the run | Agent answers `503 database_unavailable` JSON (not a bare `500`); after the database returns the run is settled `interrupted`, never repeated; API readiness `503` then `200` | Codes; JSON | Annie, Shini | Measured D2 (bare 500) on `d932d82`; fix in PR #92 not yet run live | |
| AGT-05 M | Lab | Cancellation and retry | AGT-01 | Start a run and cancel it (`Ctrl+C` in the CLI, or `POST /agent/v1/agent/runs/{id}/cancel`); retry the same request with the same client request id | Cancelled run stays cancelled; the retry returns the existing run instead of starting a second | Run ids and statuses | Annie | CLI tests; Phase 2 (0 duplicate runs) | |
| AGT-06 M | Lab | Uncertain write and duplicate side effects | Lab only | As `U1`, approve a proposal while the API container is restarted immediately after the click (`sudo docker restart document-storage-api`); then read the proposal and the test folder | Proposal ends `completed` or `uncertain`; if `uncertain`, the provider is read before any retry and no second document is written; the user is told to check | Statuses; folder listing | **Limitation, not a pass criterion:** exactly-once is **not** claimed. A crash between a provider write and its record can leave an effect the database does not show. Shini, Annie | `tests/test_v1_workflows.py`; LAUNCH-READINESS section 3 | |
| AGT-07 M | Lab | Admission limit | Fake model | Five concurrent runs (four allowed by `AGENT_MAX_CONCURRENT_RUNS=4`) | The fifth gets `429` immediately; accepted runs complete; a retry of an accepted request is not refused (fix `ad6ecb3`) | Counts and codes | Annie | Phase 2 (before `ad6ecb3`); fix not re-measured | |

## 5. Observability and operational limits

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OBS-01 M | Lab, 6B, Prod | Request ids and structured logs | Signed-in request with `X-Request-ID: smoke-<date>` to the agent; `sudo docker logs document-storage-agent 2>&1 \| grep smoke-<date>`; same for the API | Same id in the agent's events and the API's access lines; access lines show method, route template, status, duration, id, **no query string, path, token or file content** | Two lines with values masked | Annie | Local (OBSERVABILITY section 9 step 7) | |
| OBS-02 M | Lab, 6B, Prod | Release identity | `curl -s http://127.0.0.1:8000/metrics \| grep build_info`; same on 8001; known-good record | Both show the deployed commit; equals the manifest | Lines | Yashwanth | Rehearsal records | |
| OBS-03 M | Lab, Prod | Metrics and health | `python -m scripts.observability.status --window 60` through an SSH tunnel (or in the API container with `--agent http://agent:8001`) | Both services healthy with the release; no "UNKNOWN" | Markdown snapshot (`--markdown`) | Annie | Local and Phase 2 | |
| OBS-04 M | Lab, Prod | Alert delivery and clearing | Alert checker running (runbook 11.8); [alert drill](runbooks/observability.md#alert-drill) performed by a **non-author**: stop the agent for 2 minutes | `agent_unavailable` posted to the team channel, acknowledged by a teammate, cleared after restart | Channel screenshot (names masked); `alerts.jsonl` lines | Annie | One local drill by the author (2026-11-30) | |
| OBS-05 M | Lab, Prod | Stop controls | `sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused`; try a run; remove the file. `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused`; try an approval; reject one; remove | Runs `503 agent_paused`, reads work; approvals `503 writes_paused` before any write, rejects work; the same proposal approves once after resume | Codes; Dropbox listing | Annie, Yashwanth | Local and unit tests only | |
| OBS-06 M | Lab | Admission control under load | `scripts/observability/load_test.py` from the laptop with `--allow-remote`, read-only scenarios, `baseline` first | No 5xx at the declared load; refusals are `429`, not timeouts | Load test report | **Never run `overload` against production.** Annie, Yashwanth | Phase 2 (controlled providers) | |
| OBS-07 M | Lab, Prod | Capacity restrictions as operated | Confirm the restrictions are announced to users (10 users, 10 MiB files, one larger upload at a time); check `free -m`, swap, `docker stats --no-stream` during AGT and ISO rows | Memory within limits (API 512, agent 192, database 192 MiB); swap below 1 GiB | Numbers | Yashwanth | Phase 2 measurements; restrictions **not enforced** by the system | |
| OBS-08 M | Lab, Prod | Live model latency and cost | After AGT-02: twenty questions as `U1`/`U2`; operations view model section | p95 first feedback and completion recorded; cost per task recorded. The 5 s first-feedback target is expected to be **missed** (20.6 s measured on a laptop); record it, do not hide it | Snapshot; table in SLO-RESULTS | Annie, Laya | Laptop evaluation only | |
| OBS-09 M | Prod | Health checks after deployment | Deployment workflow summary; `production_external_checks.sh`; `lab_gateway_checks.sh "$PROD_DOMAIN"` after sign-in | All pass | Outputs | Yashwanth | Before/after the Docker migration (M1) | |

## 6. Optional: Slack bot (extra credit, not part of the core release)

Only after PR #105 is fixed (migration renumbered to `0011` revising `0010` with its own `DELETE` grant, B-6), reviewed,
merged, and the optional gateway routes (branch `yashwanth-hw3-m2-slack-gateway`) are reviewed. Then a new release
(publication, lab, production) is required; it is never mixed into the core release.

| ID | Env | Objective | Steps | Expected | Result |
| --- | --- | --- | --- | --- | --- |
| SLK-01 O | Lab | Signed request verification | Slash command `/docagent` from the test workspace; a replayed request | First answered; replay refused | |
| SLK-02 O | Lab | Approve/Reject buttons act as the clicking user | `U1` approves `U1`'s proposal; `U2` tries `U1`'s | First writes once; second refused | |

## 7. Coverage summary

| Area | Rows | Existing evidence today | New live evidence required |
| --- | --- | --- | --- |
| Authentication | AUTH-01 to 12 | Tests with made-up settings; no real Slack | All rows, Lab and Prod |
| Providers | PROV-00 to 08 | None live per user; shared M1 routes verified | All rows |
| Isolation | ISO-01 to 08 | Fake-provider checks (Phase 2, Annie) | All rows with real per-user providers |
| Agent and recovery | AGT-01 to 07 | D1/D2 measured broken on `d932d82`; fixes merged, not run live; agent blocked in production mode (B-1 to B-3) | All rows |
| Observability | OBS-01 to 09 | Local drills; Phase 2 measurements | Deployed alert drill by a non-author, stop switches on a host, model latency |
