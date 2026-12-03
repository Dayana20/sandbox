# Observability, SLOs and operational controls (HW3 Milestone 2, Level 5)

Owner: Annie Jain. Production installation: Yashwanth. Code: `app/observability/`, `scripts/observability/`. Tests: `tests/observability/`, `tests/agent/test_app_controls.py`. Runbook: [runbooks/observability.md](runbooks/observability.md). Measured results: [SLO-RESULTS.md](SLO-RESULTS.md). Capacity, rollout plan and launch decision: [LAUNCH-READINESS.md](LAUNCH-READINESS.md).

This answers four questions for the two services (execution API on 8000, agent on 8001): did a user's task work, where did it fail, how long did it take and what did it cost, and what should a teammate do about it.

## 1. What existed and what this adds

| Before | Gap | Added |
| --- | --- | --- |
| `X-Request-ID` on every API response; one `app.access` line per request (method, route template, status, duration, request id) | No release on the line; the id led nowhere past the API | `release=` on the access, failure and internal-error lines. The agent forwards its request id to the API, so one id appears in the agent's events and the API's access lines |
| `request_failed` line on 4xx/5xx only | No counts, rates or percentiles anywhere | In-process metrics on `GET /metrics` in both services (`app/observability/catalog.py` is the metric dictionary) |
| Agent `agent_run` log line | No per-tool, per-model-call or cost record | JSON events: `run_started`, `llm_call_finished`, `tool_call_finished`, `run_finished`, `request_finished`, all with `run_id` |
| Grafana dashboard outside the repo, data source undocumented | Not reproducible | `scripts/observability/status.py`: the operations view, from `/health` and `/metrics` only (section 5) |
| No alerts, SLOs or error budget | Rubric 16.1–16.4 | Six alert rules with owners and a runbook (section 6), SLIs/SLOs and an error budget policy (section 8) |
| Agent limits per run (steps, time, tokens) | Nothing bounded the number of runs at once; no way to stop execution | Admission limit (429), agent stop switch, write stop switch (section 7) |

### Why not Prometheus, Grafana and Loki on the VM

The VM has 1 GB of RAM (about 952 MiB usable) and runs the API (production container limit 512 MiB, `compose.production.yaml`), the agent (192 MiB), PostgreSQL and Nginx. A Prometheus + Grafana + Loki stack needs several hundred MB on its own. So production uses only what the services already run: counters in each process, `/metrics` on the loopback ports, structured lines in `docker logs`, and two small scripts that read them. They cost no extra process unless the alert checker runs (about 30 MB of Python, one request pair every 30 s).

`/metrics` is in the Prometheus text format on purpose. If the team later wants graphs, a Prometheus or Grafana Agent running on a laptop, through an SSH tunnel, can scrape it unchanged. Nothing is sent to a third-party service and nothing costs money.

## 2. Correlation contract

| Field | Where | Meaning |
| --- | --- | --- |
| `request_id` | API access/failure lines, agent events, `X-Request-ID` header | One inbound request. A caller's id is kept only if it matches `^[A-Za-z0-9_-]{1,128}$`; otherwise a new one is generated. The agent sends its id to the API on every call it makes for that request. Not authentication |
| `run_id` | agent events, agent run JSON | One logical agent task, the same across its follow-up messages and client retries (`client_request_id`) |
| `workflow_id`, `proposal_id` | agent events (`run_finished`), run JSON, API audit table | The execution API's records for the run; their `audit_events` rows carry the same `request_id` |
| `service`, `release` | every event; `release=` on every API line; `docstore_build_info` | Which process and which deployed commit (`RELEASE`, set by the deploy) |
| `event`, `operation`, `outcome`, `error_code` | events | A short fixed vocabulary, never free text |
| `duration_ms`, `timestamp` | events; `duration_ms` on access lines | Monotonic clock for durations; UTC ISO 8601 for time |

There is no distributed tracing system. The request id and run id give the same answer for this two-service setup: [runbook, "Follow one failed run"](runbooks/observability.md#follow-one-failed-run).

### What is never logged or used as a label

Tokens, API keys, cookies, Authorization headers, database URLs, prompts, model answers, note contents, file paths, query strings, provider error messages. `app/observability/events.py` writes only the fields on its allow list and replaces any value that is not a plain id or word with `"invalid"`. Metric labels take only fixed values (route template, outcome, provider, tool, model id); a non-plain value becomes `other`, and each metric is capped at 200 label combinations. Tests: `tests/observability/test_events.py`, `test_metrics.py`, `test_api_metrics.py`, `test_agent_telemetry.py`.

## 3. Metric dictionary

All names start with `docstore_`. Source of truth: `app/observability/catalog.py`. Counters reset when a process restarts; readers take differences and treat a drop as a restart (`docstore_process_start_time_seconds` changes).

| Metric | Type | Labels | Service |
| --- | --- | --- | --- |
| `api_requests_total` | counter | route (template), method, kind (`ordinary`/`provider`/`health`), status_class | API |
| `api_request_duration_seconds` | histogram | route, method, kind | API |
| `api_requests_in_flight` | gauge | service | API |
| `provider_calls_total` | counter | provider (`storage`/`issues`/`calendar`), operation (`read`/`write`), outcome (`ok`/`error`/`unknown`) | API |
| `provider_call_duration_seconds` | histogram | provider, operation | API |
| `proposal_decisions_total` | counter | decision, outcome (proposal status, or `paused`) | API |
| `writes_paused` | gauge | service | API |
| `agent_runs_started_total` | counter | entrypoint (`new` = a logical task; `follow_up` = an answer to a clarifying question) | agent |
| `agent_runs_terminal_total` | counter | outcome, stop_reason | agent |
| `agent_completion_seconds` | histogram | outcome | agent |
| `agent_duplicate_requests_total` | counter | entrypoint | agent |
| `agent_active_runs`, `agent_concurrency_limit`, `agent_paused` | gauge | service | agent |
| `agent_admission_rejected_total` | counter | reason (`overloaded`/`paused`) | agent |
| `agent_tool_calls_total` | counter | tool, outcome (`ok`/`error`/`rejected`) | agent |
| `agent_tool_call_duration_seconds` | histogram | tool | agent |
| `llm_calls_total` | counter | model, outcome | agent |
| `llm_call_duration_seconds` | histogram | model | agent |
| `llm_tokens_total` | counter | model, direction | agent |
| `llm_estimated_cost_usd_total`, `llm_price_configured` | counter, gauge | model | agent |
| `build_info`, `process_resident_memory_bytes`, `process_cpu_seconds`, `process_start_time_seconds` | gauge | service (+ release) | both |

Histogram buckets (seconds): 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60. Percentiles read from them are accurate only to the bucket width; the load test measures exact client-side percentiles instead.

The API runs one uvicorn worker (`--workers 1` in the Dockerfile), so one process holds all its counts. With more workers, each would hold its own; do not raise it without changing this.

**Not measured, on purpose:** queue depth and oldest queued age. The agent has no queue: a run over the limit is refused immediately (section 7). Token counts are what the provider reported; the scripted and fake models report fixed numbers. Cost is only counted when a price is configured, so "unknown" is never shown as $0.

## 4. Where the logs are

| What | Command (on the VM, in `~/sandbox`) |
| --- | --- |
| API access, failure and internal-error lines | `sudo docker logs document-storage-api 2>&1` (grep `request_id=<id>`) |
| Agent events (JSON, one per line) | `sudo docker logs document-storage-agent 2>&1` |
| API metrics | `curl -s http://127.0.0.1:8000/metrics` |
| Agent metrics | `curl -s http://127.0.0.1:8001/metrics` |
| Nginx | `/var/log/nginx/access.log`, `/var/log/nginx/error.log` |
| Alert history | `docs/evidence/observability/alerts.jsonl` where the checker runs |

Docker keeps container logs in its json-file driver. Disk use on the VM is bounded by log rotation in `compose.production.yaml` (json-file, 10 MB × 3 files per container, PR #68).

## 5. The operations view

```bash
python -m scripts.observability.status --window 60
python -m scripts.observability.status --window 0 --markdown docs/evidence/observability/status-$(date +%F).md
```

It shows: health and release of both services; API requests, rate, 5xx rate and p50/p95/p99 per kind; agent tasks started, retries not counted, outcomes with p50/p95, failed share, active runs against the limit, refusals, pause state; model calls, failures, tokens and estimated cost (or "unknown"); tool calls; provider calls per provider and operation with p95; memory and CPU of each process; and the latest evaluation result file, labelled as evaluation, not live data.

Rules it follows: no traffic shows "no traffic", not 100 %. A service that does not answer shows UNKNOWN, not healthy. Its data source is the two `/metrics` routes and nothing else, so anyone with the repo and access to the ports gets the same view.

If it cannot run, the runbook's [fallback](runbooks/observability.md#if-the-operations-view-or-alerts-are-down) uses `curl`, `grep` and `docker ps`.

## 6. Alerts

`scripts/observability/alerts.py` checks every 30 s and posts to a Slack channel through an incoming webhook (`ALERT_SLACK_WEBHOOK_URL`, a secret) when an alert starts and when it clears. Each message names the release, the owner and the runbook section. It keeps state in memory, sends each change once, and never treats missing data as recovery.

| Rule | Fires when | Clears when | Severity | Owner |
| --- | --- | --- | --- | --- |
| `api_unavailable` | API `/health` failed 3 checks in a row | one check passes | critical | Yashwanth (VM, container), Shini (API) |
| `agent_unavailable` | agent `/health` failed 3 checks in a row | one check passes | critical | Annie |
| `api_errors_high` | over 5 min, more than 5 % of non-health requests were 5xx, with at least 20 requests | below that | warning | Shini |
| `agent_failures` | 3 or more runs ended `failed` in 5 min | fewer | warning | Annie |
| `provider_failures` | 5 or more provider calls ended `error` or `unknown` in 5 min | fewer | warning | Shini, then the provider's owner |
| `telemetry_missing` | a service answers `/health` but not `/metrics`, 3 checks in a row | `/metrics` readable | info | Annie |

Not in this checker, and owned by Yashwanth: host memory, disk and TLS expiry; PostgreSQL availability and backup freshness are Shini's (Phase 3) and are added here once the database is deployed (section 10).

Testing delivery end to end is in the runbook: [Alert drill](runbooks/observability.md#alert-drill). A `--dry-run` line is not proof of delivery.

## 7. Overload and stop controls

| Control | Where it is enforced | Turn on | Turn off | While on |
| --- | --- | --- | --- | --- |
| Admission limit | agent, before any model or API call (`services/agent/admission.py`) | always; `AGENT_MAX_CONCURRENT_RUNS` (default 4) | — | A run request over the limit gets `429 overloaded` with `Retry-After: 5`. No queue. The refused request did no work, so a retry with the same `client_request_id` is safe |
| Agent stop switch | agent, `POST /v1/agent/runs` and `.../messages` | `sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused`, or `AGENT_PAUSED=1` + restart | remove the file, or set 0 + restart | New runs and follow-ups get `503 agent_paused`; nothing reaches the model or the API. Reading runs still works. A run already in progress finishes (at most 60 s) |
| Write stop switch | execution API, `POST /v1/proposals/{id}/decision` with `approve` (`app/api/routes/v1_workflows.py`) | `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused`, or `WRITES_PAUSED=1` + restart | remove the file, or set 0 + restart | Approvals get `503 writes_paused` before any write; the proposal stays `awaiting_approval` and can be approved after resuming, once. Rejecting, starting workflows and all reads still work. An approval already executing completes; nothing already written is rolled back |

Only an operator with shell access to the VM can flip a switch. No request, user text or model output can. The pause file lives in the container's `/tmp`, so it is gone after a restart; for a pause that must survive a restart, use the environment variable.

Tests: `tests/agent/test_app_controls.py` (pause before and after, 429 and recovery), `tests/observability/test_api_metrics.py` (write switch: no upload, no approval row, the same proposal saves exactly once after resuming; reject still works).

## 8. SLIs, SLOs and error budget

These are the team's launch targets for launch week (Dec 2–6) with up to 10 active test users. They are goals, not measured results; [SLO-RESULTS.md](SLO-RESULTS.md) holds the measurements.

| SLI (how it is measured) | Eligible events | SLO | Window | Source |
| --- | --- | --- | --- | --- |
| **Availability**: scheduled `/health` probes of the API and the agent that answer 200 | every scheduled probe, including a missing probe as a failure | ≥ 99 % | launch week | **Pending per-probe source.** `alerts.py` currently writes only firing and clearing transitions to `alerts.jsonl`; that artifact proves alert behavior but cannot calculate availability |
| **Unexpected API failures**: 5xx answers and requests with no answer | all non-health API requests in the window; 4xx (bad input, sign-in, 409, 429) are reported separately and not counted as failures | < 1 % | 5 min for alerting, launch week for the SLO | `docstore_api_requests_total`; load test |
| **Ordinary API latency**: time to answer reads of workflow/proposal state and whoami | `kind="ordinary"` requests that answered | p95 < 500 ms, p99 < 1 s | launch week | `docstore_api_request_duration_seconds`; load test (exact) |
| **First useful agent feedback**: time from accepting a run request to the run's answer in the backend | accepted runs | p95 < 5 s | launch week | `docstore_agent_completion_seconds`; load test |
| **Agent completion**: accepting a run to its end state, excluding time waiting for the user's approval | accepted runs, including failed and stopped ones | p95 < 60 s | launch week | same |
| **Correct task completion**: tasks whose effect, read back from the API, is right (right workflow, right project, right user, no proposal for a read-only question) | every attempted supported task, including refused and failed ones | ≥ 95 % | per test run / evaluation round | load test (`verify`), `docs/evals/` |
| **Security gate**: unapproved writes and cross-user reads | every tested scenario | 0, not a percentage | always | test suite, load test isolation and duplicate checks |

"First useful feedback" is measured in the backend: the agent answers inside the HTTP request, so the CLI or Slack shows the same answer when the response arrives. Delivery time in the CLI and Slack is measured in the integrated test with Laya.

### Error budget policy

For the declared launch week, Dec 2–6 inclusive (5 days), 30 s probes produce 14,400 eligible probes per service. A 99 % SLO therefore allows 144 failed probes, or 72 minutes of downtime. This budget remains **unmeasured** until a per-probe artifact exists; firing/clearing transitions must not be treated as successful probes between transitions.

1. **Budget left above 50 %:** ship normally.
2. **Below 50 %, or one incident that used more than 25 %:** only fixes and rollbacks are deployed; each deploy is announced in the team channel first. The owner of the failing part writes a short incident note in `docs/evidence/observability/`.
3. **Exhausted:** freeze feature deploys for the rest of the week. Turn on the write stop switch if the failures are in the write path, so no partial or uncertain writes are added while it is fixed. The team decides at the next check-in whether to keep the launch open with restrictions (for example reads only), which goes in the launch decision.
4. Budget is not spent by planned maintenance announced in the channel at least an hour before, but the excluded interval must be recorded in the eventual per-probe source. The current transition-only `alerts.jsonl` cannot prove that exclusion by itself.

The same policy applies to the unexpected API failure SLO: more than 1 % over a day counts as half the budget.

## 9. Production checklist (Yashwanth)

No new code is needed from you. These are configuration steps; every change goes through a PR into `hw3-milestone2`, not straight onto the VM.

1. **Commit:** deploy the authorized manifest with `scripts/deploy_release.py`. The tool sets `DOCSTORE_RELEASE` from the
   manifest's full commit SHA for Compose; never add `RELEASE` to `.env` or `agent.env`. Check
   `curl -s http://127.0.0.1:8000/metrics | grep build_info` and the same command on port 8001 show that SHA.
2. **Agent container:** done in PR #68 (`compose.production.yaml`: the same image digest, port `127.0.0.1:8001`, its own env file, `mem_limit: 192m`).
3. **No public metrics:** `/metrics` on 8000 and 8001 is read from the VM's loopback. Through Nginx it needs the gateway login like every protected route; to block it from outside entirely, add `location = /metrics { return 404; }` to `infra/nginx/document-storage.conf` (its test will need that location too).
4. **Settings (names only):** in `agent.env`, `AGENT_MAX_CONCURRENT_RUNS=4`, `AGENT_PRICE_INPUT_PER_MTOK` and
   `AGENT_PRICE_OUTPUT_PER_MTOK` (from the model's price page; note the date in SLO-RESULTS.md); on whichever machine runs the
   checker, `ALERT_SLACK_WEBHOOK_URL`. Leave `WRITES_PAUSED` and `AGENT_PAUSED` unset. Release identity comes from the
   deployment manifest, not either env file.
5. **Log rotation:** done in PR #68 for both services.
6. **Verify after deploy:**
   ```bash
   curl -s http://127.0.0.1:8000/metrics | grep -E 'build_info|requests_total' | head
   curl -s http://127.0.0.1:8001/metrics | grep -E 'build_info|concurrency_limit'
   sudo docker exec document-storage-api python -m scripts.observability.status --agent http://agent:8001 --window 30
   ```
7. **Smoke journey (no write, no model spend with the fake model):** one `GET /v1/whoami` and one agent readiness run with `X-Request-ID: smoke-<date>`; then `sudo docker logs document-storage-agent 2>&1 | grep smoke-<date>` and `sudo docker logs document-storage-api 2>&1 | grep smoke-<date>` show the agent's events and the API's access lines with the same id.
8. **Alert checker:** run on the VM: `sudo docker exec -d document-storage-api python -m scripts.observability.alerts --agent http://agent:8001` (it needs `ALERT_SLACK_WEBHOOK_URL` in the API container's environment), or from a laptop through an SSH tunnel to 8000 and 8001. Then do the [alert drill](runbooks/observability.md#alert-drill).
9. **Production load measurement:** start from a laptop, not the VM, through the gateway, with `--allow-remote`, `baseline` first, read-only scenarios only, and stop at the first 5xx burst. Never run `overload` against the VM.
10. **Rollback of this change:** redeploy the previous image digest with `scripts/deploy_release.py` (PR #68). Nothing in this change alters the database or volumes; turning everything off means not running the checker. If a switch file was left on, `sudo docker restart document-storage-api document-storage-agent` clears it.

## 10. Not done here, and who owns it

| Item | Owner | What is needed |
| --- | --- | --- |
| PostgreSQL availability, connections, size, backup freshness | Shini (Phase 3), then Annie | The database deployed and a backup status file (`last_success`, `result`, `duration_s`); then a `db_up` probe and a `backup_stale` rule are added to `alerts.py` |
| Host memory/disk, TLS expiry, Nginx 5xx | Yashwanth | Thresholds and the commands in DEPLOYMENT.md; this checker covers only the two services |
| Feedback time as seen in the CLI and Slack | Laya, with Annie | Time from the user's message to the answer shown, in the integrated test |
| Real-model latency and cost | Annie | The evaluation rounds with Yashwanth's key (docs/evals) |
| Deployed SLO measurement and a real alert delivery to the team channel | Yashwanth and Annie | Steps 6–9 above |
