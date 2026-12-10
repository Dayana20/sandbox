# HW3 Milestone 2: final live validation matrix

**Revision 2, 2026-12-02**, at `3708446` (PR #111 merged); **revision 3, 2026-12-08**: `PROV-07` and the new `ISO-09` for `hw3-m2-1.2.0` (#157). Companion to the
[execution runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md); section numbers below refer to it. **Only the provider rows (PROV) have results so far (2026-12-08, production).** Whoever
runs a row fills in **Result** with the date, the release identity (commit and image ID) and `pass`, `fail` or `not run (why)`.
A row is never marked `pass` because a script or a test exists.

## How to read this

| Column | Meaning |
| --- | --- |
| **ID** | `G` = release gate (runbook 3.3); `M` = mandatory, not a gate; `D` = safe to defer; `O` = optional (Slack) |
| **Env** | `Lab` (runbook 11, on the published digest) and/or `Prod` (runbook 13.7) |
| **Existing evidence** | What exists today, so the row is judged against it. "Sim" = `tests/test_agent_production_workflow.py` and the gateway end-to-end tests: real Nginx, API and agent, **simulated providers and a scripted model**; not live-provider evidence |

**Common rules.** Only the dedicated test users `U1` and `U2`, from an allowed Slack workspace, each with their own Dropbox,
Trello and Google **test** accounts, a `/projects/<TESTKEY>/` folder and a test Trello board with at least two open lists. Never a
real person's account; never approve a write outside the test folder; never delete provider data. Browser checks use the
developer tools; **never copy a cookie or token into a terminal**. Database reads run as the schema owner and print counts:

```bash
# [lab SSH] or [prod SSH]
q() { sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' <<< "$1"; }
```

`<U1-id>` is what `GET /v1/whoami` returns for `U1` (pseudonymous; keep it out of the repository). Owner of every row is
**Dayana** unless the row says otherwise; Yashwanth runs the rebaselines and VM commands.

## 1. Authentication

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AUTH-01 G | Lab, Prod | Slack browser sign-in through the gateway | `[browser]` `https://<origin>/v1/auth/slack/start` as `U1`; then `/v1/me` | Back on the origin; `/v1/me` `200` with `U1` and a `csrf_token`; no gateway login box | Screenshot, ids blurred | `403 Production HTTPS origin required`: trust (AUTH-04). Otherwise origin, callback, Slack app settings | Sim (made-up settings) | |
| AUTH-02 M | Lab | Unauthorized workspace refused | `[browser]` private window, an account from a workspace **not** allowed; then `/v1/whoami` | Refused; no session cookie; `401` | Screenshot | **Security stop** | None live | |
| AUTH-03 G | Lab, Prod | Session cookie attributes | Developer tools, Cookies | `local_slack_session`: `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`; expiry at most 8 h | Screenshot (value hidden) | Dayana | Sim | |
| AUTH-04 G | Lab, Prod | Trust: the gateway and the agent, nobody else | `[lab SSH]`/`[prod SSH]` the four requests of [GATEWAY-AUTH stage B step 9](HW3-M2-GATEWAY-AUTH.md#stage-b-production-sign-in-with-slack-only-provider-flags-stay-0) with the origin's host. Prod also: `[browser]` `https://<production address>/v1/auth/slack/start` | `401`, `403`, `403`, `401`; the address name refused by the API (`403`) | The four codes | First `403`: gateway address wrong. Third `401`: too broad, **stop**. Fourth `403`: `10.254.254.3` missing (runbook 10.3, 13.4). Yashwanth | Sim (`test_forwarded_origin.py`, gateway end-to-end) | |
| AUTH-05 G | Lab, Prod | CSRF on writes | `[browser]` console: `fetch('/v1/workflows',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.status)`; then the same with `'X-CSRF-Token'` from `/v1/me` | First `403`; second not `403` (a validation error such as `422`; nothing created) | Two codes | Dayana | Sim | |
| AUTH-06 G | Lab, Prod | CLI PKCE sign-in | `[Git Bash]` `DOCUMENTAGENT_API_URL=https://<origin> DOCUMENTAGENT_AGENT_URL=https://<origin>/agent documentagent login`, approve; `documentagent whoami` | Consent page, loopback callback, signed in; `whoami` prints `U1` | Masked lines | `401`: Bearer forwarding (`lab_gateway_checks.sh`). Laya | Server tests; CLI tests in-process | |
| AUTH-07 D | Lab | Refresh after 15 min | Wait 16 min; `documentagent whoami`; `q "select count(*) from cli_refresh_tokens r join cli_token_families f on f.id=r.family_id where f.user_id='<U1-id>' and r.consumed_at is not null;"` before and after | Works without a browser; count +1 | Counts | Laya | Tests | |
| AUTH-08 G | Lab, Prod | Logout and lost device revoke | `documentagent logout`; `whoami`; `q "select count(*) from cli_token_families where user_id='<U1-id>' and revoked_at is null;"`. Lost device: a second terminal signed in, then `/v1/auth/cli` **Sign out other devices** | Not signed in; open families −1; the second terminal `401` | Counts | **Security stop** if a revoked credential works | Tests | |
| AUTH-09 D | Lab | Expired and malformed credentials | `lab_gateway_checks.sh` (made-up, `dev:`, wrong Basic rows). Expired, **lab only**: `q "update auth_sessions set expires_at = now() - interval '1 minute' where user_id='<U2-id>';"`, then `/v1/me` as `U2` | Rows `PASS`; `401` | Output | Never on production | Tests | |
| AUTH-10 G | Lab | Sessions and CLI credentials survive a restart | `sudo docker restart document-storage-api`; wait for `/health/ready`; `/v1/me`; `documentagent whoami` | Both still signed in | Codes | Dayana | Local | |
| AUTH-11 G | Lab, Prod | Gateway login is not user authentication | `curl -s -o /dev/null -w '%{http_code}' -u <gateway login> https://<origin>/v1/whoami`; `curl -s -D - -o /dev/null https://<origin>/files \| grep -i www-authenticate` | `401` JSON from the API; Basic challenge on `/files` | Two lines | **Security stop**. Yashwanth | Tests, lab script | |
| AUTH-12 G | Lab, Prod | Browser logout | Sign out (UI, `POST /v1/auth/logout`); `/v1/whoami` | `401` | Code | Dayana | Tests | |

## 2. Providers

One provider per rebaseline, in this order: **Dropbox, Trello, Google Calendar** (runbook 11.1, 13.5). With sign-in on,
workflows use **only** the caller's own connections; until all three are connected they end `partially_completed`. The legacy
routes use the shared accounts and are only checked as still protected and still working.

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PROV-00 G | Lab, Prod | Role permissions (Shini) | `q "select has_table_privilege('docstore_app','provider_oauth_transactions','DELETE'), has_table_privilege('docstore_app','provider_connections','DELETE'), has_table_privilege('docstore_agent','provider_connections','SELECT'), has_table_privilege('docstore_agent','agent_runs','SELECT');"`; `health.sh` with `COMPOSE_FILE=compose.data.yaml` | `t\|f\|f\|t`; five `ok` | Line | First `f`: `0010` missing; stop. Shini | `tests/test_db_role_privileges.py` | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **pass**. Query `t\|f\|f\|t`; `health.sh` five `ok`, schema `0011`. Lab not run |
| PROV-01 G | Lab, Prod | Dropbox connect | Connect from the UI as `U1`; `GET /v1/connections/dropbox`; `q "select provider,status,count(*) from provider_connections group by 1,2;"`; `q "select count(*) from provider_oauth_transactions where user_id='<U1-id>';"` | Connected; one `storage` row `connected`; pending transactions `0` | Status (masked); counts | Database error on completion: grant (PROV-00) | Sim | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **pass**. Connected; three providers `connected`, one row each; pending transactions `0`. Lab not run |
| PROV-02 M | Lab | Projects from the user's own Dropbox | `GET /v1/projects` in the browser; the CLI menu's project list | `U1`'s folders only | Names (test only) | Dayana | Sim | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): lab not run. Prod: one user connected two Dropbox accounts in turn, and `/v1/projects` listed only the connected account's folder each time |
| PROV-03 G | Lab, Prod | Dropbox disconnect, reconnect, persistence | Disconnect; `GET /v1/projects` (refused, not connected); `q "select count(*) from provider_connections where user_id='<U1-id>' and provider='storage' and revoked_at is not null;"`; reconnect; restart the API; status | Refused when disconnected; count ≥ 1; reconnect works; connected after restart | Codes, counts | Persistence: `TOKEN_ENCRYPTION_KEY` changed | Sim | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **pass**. Restart, checked 2026-12-09 on `hw3-m2-1.2.0` (`4c93749`): the API container last started 2026-12-09T14:24Z, after this connection was last saved (2026-12-08, 15:59Z); its status endpoint still reports `connected`. The restart itself was not captured when it ran; this is read from the container and database timestamps afterwards. Before it, on `b24857a`: Disconnect `confirmed` (secondary test account), `/v1/projects` refused `provider_not_connected`, reconnect worked. Revoked-row count not taken while disconnected (reconnecting clears `revoked_at`). Lab not run |
| PROV-04 G | Lab, Prod | Trello connect; list picker through the gateway | Connect; `[browser]` `/v1/trello-picker`; the CLI list picker (`GET /v1/connections/trello/lists`, Bearer) | Lists from `U1`'s board; a made-up token `401` from the API | Board names only | Basic challenge on the list route: gateway map. Yashwanth | Gateway tests | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **pass**. CLI list picker and `/v1/trello-picker` showed the connected account's lists; made-up token `401` from the API. Lab not run |
| PROV-05 M | Lab | Trello use, disconnect, reconnect | `documentagent readiness <TESTKEY> --list <id>`; disconnect; repeat; reconnect; restart; repeat | Reads `U1`'s cards; issues step fails when disconnected; works again | Statuses | Dayana | Sim | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): lab not run. Prod, secondary test account: disconnect `confirmed`; issues step failed `Connect this provider first`; worked after reconnect. Restart not run |
| PROV-06 G | Lab, Prod | Calendar connect, use, disconnect, reconnect | As PROV-03 for `calendar`; use = a review with a meeting, approved by `U1`; delete the test event by hand afterwards | Event only after approval, in `U1`'s test calendar; calendar step fails when disconnected. Testing-mode grants may expire after 7 days | Statuses; event title | Dayana | Sim | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **pass**. Restart, checked 2026-12-09 on `hw3-m2-1.2.0` (`4c93749`): the API container last started 2026-12-09T14:24Z, after this connection was last saved (2026-12-08, 15:32Z); its status endpoint still reports `connected`. The restart itself was not captured when it ran; this is read from the container and database timestamps afterwards. Before it, on `b24857a`: Disconnected: calendar step failed `Connect this provider first`; worked after reconnect. No event before approval, exactly one after. Account used is not a dedicated test account. Lab not run |
| PROV-07 G | Lab, Prod | Legacy routes protected at the gateway; from `hw3-m2-1.2.0`, not served at all | `curl -s -o /dev/null -w '%{http_code}\n' https://<origin>/files`; with `-u <gateway login>` on `/health/provider`. From `1.2.0`: also `-u <gateway login>` on `/files/metadata` | `401` Basic; `200`. From `1.2.0`: `/files/metadata` with the login `404` (`No such endpoint`; routes left out with production sign-in, #157) | Codes | Prod: B-4. Yashwanth | 20/20 production checks | 2026-12-08, Prod `b24857a` (image ID `6e058f49`): **partial**. `/files` `401` Basic and `/health/provider` `401` without a login; `/health/provider` `200` from the VM on loopback. Not run with a gateway login. Lab not run |
| PROV-08 G | Lab | No fallback to shared accounts | `U2` without Dropbox: `documentagent readiness <TESTKEY> --list <U2 list>` | Storage step fails as not connected; nothing from any other account | Workflow JSON (masked) | **Security stop** | Code reading; Sim | |

## 3. Two-user isolation

`U1` and `U2` fully connected to **different** test accounts. Each negative test uses an id read from the other user's session.

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ISO-01 G | Lab, Prod | Provider connections | `GET /v1/connections/{dropbox,trello,calendar}` as each | Own accounts only | Masked screenshots | **Security stop** (every ISO row) | None live | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass**. Second user Shini, as herself, her results relayed by Dayana: `/v1/connections/dropbox`, `/calendar` and `/trello` showed her accounts only. Lab not run |
| ISO-02 G | Lab | Project discovery, API and agent | `GET /v1/projects` as each; `documentagent ask "Which projects do I have?"` as each | Own folders only, both paths | Lists | Dayana | Phase 2 (fake providers); Sim | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass on production** (row is for the lab). Second user Shini, as herself, her results relayed by Dayana: `/v1/projects` showed her folders only. The agent path was not tested separately. Lab not run |
| ISO-03 G | Lab, Prod | Workflows | `U1` runs readiness; as `U2`: `GET /v1/workflows/<U1 wf id>` | `404` | Code | Dayana | Phase 2; Sim | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass**. Second user Shini, as herself, her results relayed by Dayana: opening Dayana's workflow returned `404`. Lab not run |
| ISO-04 G | Lab | Proposals and approval | `U1` prepares a review; as `U2`: `GET /v1/proposals/<id>` and `POST /v1/proposals/<id>/decision` `approve` | `404` both; still `awaiting_approval` for `U1` | Codes | Dayana | Tests; Annie's 33 checks | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass on production** (row is for the lab). Second user Shini, as herself, her results relayed by Dayana: reading Dayana's proposal and approving it both returned `404`; Dayana then confirmed her proposal was still `awaiting_approval`. Lab not run |
| ISO-05 G | Lab, Prod | Agent runs | `U1` runs; as `U2`: `GET /agent/v1/agent/runs/<id>` and `POST /agent/v1/agent/runs/<id>/cancel` | `404`; `U1`'s run unaffected | Codes | Dayana | Phase 2 | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass**. Second user Shini, as herself, her results relayed by Dayana: opening Dayana's agent run and cancelling it both returned `404` (run `run_ca19...`); Dayana then confirmed the run was unchanged. Lab not run |
| ISO-06 D | Lab | CLI credentials | Two terminals (`DOCUMENTAGENT_SESSION_STORE=file`, different `HOME`); `U1` logs out | `U2` unaffected | Lines | Laya | Tests | |
| ISO-07 G | Lab, Prod | The agent acts with the caller's credentials, end to end | Runbook 14.7 and 14.8: `U1` asks to prepare a review, answers which Trello list, approves; check the stored `trello_list_id`; check `U1`'s, `U2`'s and the shared account's folders | One document in `U1`'s Dropbox only, with the chosen list's issues; the stored input is the chosen list | Folder listings (names); the query result | **Security stop** on a wrong account | Sim (same flow, simulated providers) | 2026-12-09 about 5:20 PM EST, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass on production**. A second user (Shini) connected her own Dropbox, Trello and Calendar and asked for the Friday Dec 11 review; the issue and the calendar meeting were created in her accounts, and the Dropbox folder appeared in her Dropbox only (observed by Dayana and Shini). Her document was not in Dayana's Dropbox, which is also the shared account's. Checked by Dayana on the production VM: the Trello list stored on Shini's workflow equals the list she chose, and no other user's workflow stored a list from Dayana's board. Lab not run |
| ISO-08 D | Lab | One approval writes once | `U1` approves twice (double click or the CLI twice) | One document; second refused or returns the first outcome | Listing | Shini | Tests; approval-safety demo | |
| ISO-09 G | Lab, Prod | From `hw3-m2-1.2.0`: the agent's internal connection reaches no legacy shared-account route | Runbook 10.8 (lab) and 13.3 (prod): from the agent container, `GET /files/metadata` and `POST /workflows/meeting` to `http://execution-api:8000`; `openapi.json` paths on the VM's loopback | `404 route absent` twice; `[]`. If the routes were present, neither request would read or write provider data | Three lines | **Security stop**; check `LEGACY_SHARED_ROUTES`, roll back by digest. Yashwanth | `tests/test_legacy_shared_routes.py` (14); production before the change, Dec 8 (Yashwanth, read-only): both routes mounted, shared Dropbox and Trello credentials present, `CALENDAR_IMPL=team5`, `TRACKER_IMPL=team4` ([record](evidence/security/agent-api-isolation-2026-12-08.md)) | |

## 4. Agent and recovery

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AGT-01 G | Lab, Prod | Signed-in agent run through the HTTPS gateway (fake model) | Runbook 14.6: CLI and browser session | `201`, `completed`; `U1`'s own projects | Run JSON (masked) | `502 execution_api_error (forbidden)`: AUTH-04 fourth request or the agent's `FORWARDED_ALLOW_IPS`. `400 Select a valid Trello list ID.`: list choice | Sim; the two former `xfail` tests now pass in CI | |
| AGT-02 M | Lab, Prod | Real model activation | Runbook 13.6 when authorized; AGT-01 again, five questions | `completed`; model calls, tokens and cost in the status view | Status snapshot | Agent stop switch; previous `agent.env` and rebaseline. Yashwanth | Laptop evaluation of the earlier prompt | |
| AGT-03 D | Lab | D1: interrupted run settled | Start a run; `sudo docker kill -s KILL document-storage-agent`; wait 150 s after restart; `GET` the run; `sudo docker logs document-storage-agent 2>&1 \| grep startup_settled` | `interrupted`, never re-run; its workflow visible; proposal unapproved | Run JSON | Annie (later) | PR #92 code, not live | |
| AGT-04 D | Lab | D2: database outage during a run | Start a run; stop and start `document-storage-db`; follow-up; `GET` the run | `503 database_unavailable` JSON; run settled `interrupted` | Codes | Annie, Shini | PR #92 code, not live | |
| AGT-05 D | Lab | Cancel and retry | Cancel a run; retry with the same client request id | Stays cancelled; retry returns the existing run | Ids | Annie | CLI tests | |
| AGT-06 D | Lab | Uncertain write | Approve while the API restarts | `completed` or `uncertain`; provider read before any retry; no second document. **Exactly-once is not claimed** | Statuses | Shini | Tests | |
| AGT-07 D | Lab | Admission limit | Five concurrent runs | Fifth `429` at once; accepted runs complete | Codes | Annie | Phase 2 (before `ad6ecb3`) | |
| AGT-08 G | Lab | Trello list rules | `U1` with two lists: ask to prepare a review without naming a list; then name a list id that is not `U1`'s | The agent asks which list (`trello_list_required`) and starts nothing; an unknown id is refused (`unknown_trello_list`); no workflow starts until a valid choice | Run JSON | Annie (later) | `tests/agent/test_trello_list.py` | |

## 5. Observability and operations

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OBS-01 G | Lab, Prod | Request id across agent and API | Signed-in request with `X-Request-ID: smoke-<date>`; `sudo docker logs document-storage-agent 2>&1 \| grep smoke-<date>`; same for the API | Same id in both; no query string, path, token or content in the lines | Masked lines | Yashwanth | Local | |
| OBS-02 G | Lab, Prod | Release identity | `curl -s http://127.0.0.1:8000/metrics \| grep build_info` (and 8001); `known-good.json` | Equals the manifest | Lines | Yashwanth | Rehearsal records | |
| OBS-03 M | Lab, Prod | Status view | Runbook 14.3 | Healthy, release shown, nothing `UNKNOWN` | Markdown file | Yashwanth | Local, Phase 2 | |
| OBS-04 M | Lab | Alert delivered and cleared, confirmed by a non-author | Runbook 14.2 | Fired, confirmed, cleared | Drill record, `alerts.jsonl` | Yashwanth | One local drill | |
| OBS-05 M | Lab | Stop switches on a deployed host | `sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused`; a run; remove. `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused`; an approval and a reject; remove | `503 agent_paused`; `503 writes_paused` before any write, reject works; the proposal approves once after resume | Codes, listing | Yashwanth | Local, unit tests | |
| OBS-06 D | Lab | Load at the declared rate | `python -m scripts.observability.load_test` from the laptop with `--allow-remote`, read-only scenarios, `baseline` first | No 5xx; refusals `429` | Report | **Never `overload` on production** | Phase 2 | |
| OBS-07 M | Prod | VM measurements after the release | Runbook 14.1 | Within limits | SLO-RESULTS subsection | Yashwanth | Baseline Dec 1 | |
| OBS-08 M | Lab or Prod | Model latency and cost | After AGT-02: twenty questions; status view | p95 and cost recorded; the 5 s first-feedback target is expected to be missed; record it | Snapshot | Yashwanth | Laptop evaluation | |
| OBS-09 G | Prod | Deployment health | Workflow summary; `production_external_checks.sh`; `lab_gateway_checks.sh "$PROD_DOMAIN"` after 13.4 | All pass | Outputs | Yashwanth | Before/after the Docker migration | |

## 6. Optional: Slack bot

Only after #105 is approved and merged (its migration is now `0011` with its own grant) and the optional gateway routes are
reviewed; then a **separate** publication, lab test and production deployment.

| ID | Env | Objective | Steps | Expected | Result |
| --- | --- | --- | --- | --- | --- |
| SLK-01 O | Lab | Signed requests | `/docagent` from the test workspace; a replay | First answered; replay refused | |
| SLK-02 O | Lab | Approve/Reject act as the clicking user | `U1` approves own proposal; `U2` tries `U1`'s | One write; second refused | |

## 7. Summary

| | Gate rows | Deferrable rows | Existing evidence | New live evidence required |
| --- | --- | --- | --- | --- |
| Authentication | AUTH-01, 03, 04, 05, 06, 08, 10, 11, 12 | AUTH-07, 09 | Tests with made-up settings | Real Slack, real proxy addresses |
| Providers | PROV-00, 01, 03, 04, 06, 07, 08 | n/a | Sim | Real Dropbox, Trello, Google |
| Isolation | ISO-01 to 05, 07 | ISO-06, 08 | Fake providers; Sim | Two real users |
| Agent | AGT-01, 08 | AGT-03 to 07 | Sim; former `xfail`s pass | Signed-in runs with real providers |
| Observability | OBS-01, 02, 09 | OBS-06 | Local drills; Phase 2 | Drill by a non-author; stop switches on a host |

## 8. Browser onboarding (added 2026-12-09)

Added after the plan above: the new-user pages from #147, live since `hw3-m2-1.2.0`.

| ID | Env | Objective | Steps | Expected | Evidence | On failure | Existing evidence | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ONB-01 M | Prod | A new browser session reaches the Connect page and finishes setup | `[browser]` private window: `https://<origin>/v1/connections` signed out; sign in with Slack; reconnect an expired provider (Trello) | Signed out: sent to Slack sign-in, not raw JSON. After sign-in: **Connect your accounts**, not JSON. Each provider shows its status. After a reconnect: "✓ Trello connected." and, with all three connected, the **All set** box | Notes only | Dayana | Tests (#147, the signed-out redirect); local click-through on the PR branch | 2026-12-09, Prod `4c93749` (`hw3-m2-1.2.0`, image ID `4f885976`): **pass**. Dayana, private window, her own Slack login: all five steps matched the expected results. The reconnect used her main Trello account. Not tested: a first-time user with no provider connected, and the Calendar reconnect |
