# Runbook: alerts, investigation and drills

For the API (port 8000) and the agent (port 8001). Background and definitions: [OBSERVABILITY.md](../OBSERVABILITY.md). All commands run on the VM in `~/sandbox` unless they say otherwise. Team contact: the team WhatsApp group; the alert channel is the team Slack channel set by Yashwanth.

## First five minutes, for any alert

1. Say in the channel that you are looking at it, so two people do not change things at once.
2. Get the current picture: `sudo docker ps --filter name=document-storage` and `python -m scripts.observability.status --window 60` (or the [fallback](#if-the-operations-view-or-alerts-are-down)).
3. Check the release: did a deploy happen just before? `curl -s http://127.0.0.1:8000/metrics | grep build_info`. If yes, rolling back to the previous image digest with `scripts/deploy_release.py` is the first option ([HW3-M2-RELEASE-ENGINEERING.md](../HW3-M2-RELEASE-ENGINEERING.md)).
4. If anything is writing wrongly (a proposal ended `uncertain` or `partially_completed`, or saved where it should not), turn on the write switch first: `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused`. It stops approvals only; everything else keeps working.

## API unavailable

The execution API failed three health checks in a row. Users cannot do anything; the agent's `/health/ready` also fails.

1. `sudo docker ps --filter name=document-storage-api`: is it running, restarting, or exited?
2. `sudo docker logs --tail 100 document-storage-api`: a Python error at start (bad setting, missing secret) or `Killed` (out of memory: `sudo docker inspect document-storage-api --format '{{.State.OOMKilled}}'`).
3. `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health` on the VM, then from outside through HTTPS. If the VM answers and outside does not, it is Nginx or the network (DEPLOYMENT.md, "Investigating a failure").
4. Restart once: `sudo docker restart document-storage-api`. If it fails again, roll back.
5. The alert clears on the next passing check.

## Agent unavailable

Users cannot ask the agent; the CLI's direct workflow commands still work.

1. `sudo docker ps --filter name=document-storage-agent` and `sudo docker logs --tail 100 document-storage-agent`. At start the agent checks its model settings; a missing `AGENT_MODEL_NAME` or key stops it with a clear message.
2. `curl -s http://127.0.0.1:8001/health/ready`: a 503 means the agent is up but cannot reach the API (go to API unavailable).
3. Restart once; if it fails again, set `AGENT_MODEL_PROVIDER=fake` to bring it back without the model (it then answers that no model is configured) and tell the channel.

## API errors high

More than 5 % of non-health API requests were 5xx over five minutes.

1. Which routes: `curl -s http://127.0.0.1:8000/metrics | grep 'status_class="5xx"'`.
2. Which errors: `sudo docker logs --since 10m document-storage-api 2>&1 | grep -E 'request_failed|internal_error' | tail -30`. `error=provider_error` points to a provider (next section); `internal_error` is a bug, with the exception type and request id.
3. Pick one `request_id` and [follow it](#follow-one-failed-run).
4. If the errors started with a deploy, roll back. If they are in approvals, turn on the write switch until it is understood.

## Agent failures

Three or more agent runs ended `failed` in five minutes.

1. Why: `sudo docker logs --since 10m document-storage-agent 2>&1 | grep '"event":"run_finished"' | grep '"outcome":"failed"'`. The `error_code` field is the stop reason: `model_error` (the model provider: rate limit, bad key, outage) or `unauthenticated` (sign-ins expired).
2. Model errors: `curl -s http://127.0.0.1:8001/metrics | grep llm_calls_total`. If the provider is down or the key is out of credit, tell the channel and pause the agent (`sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused`) so users get a clear "paused" answer instead of failures. Yashwanth checks the key and its spending limit.
3. Nothing is changed by a failed run: the agent cannot write, and a proposal waits for approval.
4. Runs that were working when the agent crashed, or when its database was down, are **not settled on a timer**. They still show `running` until the agent next starts, or until someone reads, retries or cancels the run, and at least 150 s have passed since its last heartbeat; then they show `interrupted` (or `cancelled`). Restarting the agent settles them all at once. They are never run again; tell affected users to check their waiting proposals before asking again (`docs/AGENT.md`, Recovery).

## Provider failures

Five or more Dropbox, calendar or issue tracker calls failed or ended uncertain in five minutes.

1. Which provider and which operation: `curl -s http://127.0.0.1:8000/metrics | grep provider_calls_total | grep -v 'outcome="ok"'`.
2. Reads failing: workflows end `partially_completed` and say what could not be read; nothing is lost. Check `/health/provider` (with the gateway login) and the partner's status.
3. Writes `unknown`: the engine reconciles, never retries blindly. Turn on the write switch, then look at the proposals with status `uncertain` (`GET /v1/proposals/{id}`) and check in Dropbox or the calendar whether the item exists before anyone approves again.
4. Credential errors (401/403 from the provider): the token needs renewing; owner per DEPLOYMENT.md.

## Telemetry missing

A service answers `/health` but its `/metrics` could not be read. Users are not affected.

1. `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/metrics` (and 8001).
2. A 404 means the running image is older than this change: check `build_info` and redeploy. A 500 is a bug: the request id is in the API log.
3. Until fixed, use the fallback below; do not read "no data" as healthy.

## Follow one failed run

Start from whatever you have: a run id from the user, a request id from an error message (`X-Request-ID` header), or a time.

```bash
# 1. The agent's events for the run, in order (run id from the user or the CLI)
sudo docker logs document-storage-agent 2>&1 | grep '"run_id":"run_abc..."'
#    run_started -> llm_call_finished -> tool_call_finished (tool, outcome, error_code, duration_ms) -> run_finished
# 2. Each event has the request_id; the API logged the agent's calls with the same id
sudo docker logs document-storage-api 2>&1 | grep 'request_id=<that id>'
#    request method=POST route=/v1/workflows status=201 ... release=...
#    request_failed operation=... error=provider_error status=502 ... (if it failed)
# 3. The workflow's own record: which step failed and why (code only)
curl -s -H "Authorization: Bearer dev:<user>" http://127.0.0.1:8000/v1/workflows/<workflow_id>
```

What each answer tells you:

- **Which service failed:** the last event with `outcome` other than `ok`. `llm_call_finished` with `error` is the model; `tool_call_finished` with `error` is the API or a provider, and its `error_code` says which (`provider_error`, `unauthenticated`, `api_unreachable`).
- **What had already succeeded:** every earlier `ok` event, and the workflow's steps (`completed` / `failed`).
- **Whether anything is uncertain:** a proposal with status `uncertain` or `partially_completed`; `run_finished` has its `proposal_id`.

## If the operations view or alerts are down

Everything the view shows comes from these, which need nothing but `curl`:

```bash
curl -s http://127.0.0.1:8000/health; curl -s http://127.0.0.1:8001/health/ready
curl -s http://127.0.0.1:8000/metrics | grep -E 'build_info|requests_total|provider_calls_total|writes_paused'
curl -s http://127.0.0.1:8001/metrics | grep -E 'runs_terminal_total|active_runs|admission_rejected|llm_calls_total|agent_paused'
sudo docker ps --filter name=document-storage; sudo docker stats --no-stream
sudo docker logs --since 15m document-storage-api 2>&1 | grep -E 'status=5|request_failed|internal_error'
```

If Slack is down, the checker still prints every change and writes it to `alerts.jsonl`; post in the WhatsApp group instead.

## Alert drill

Do this once before launch, on a laptop with the fake stack, and record the result. The person who runs it should not be the one who wrote this runbook (the Level 5 game day rule).

```bash
# Terminal 1 and 2: the fake stack (scripts/observability/fake_stack.py header)
# Terminal 3: the checker, posting to the team channel
export ALERT_SLACK_WEBHOOK_URL=...   # from Yashwanth; never paste it in chat
python -m scripts.observability.alerts --interval 10 --evidence docs/evidence/observability/alert-drill.jsonl
```

1. Write down the time and stop the agent (Ctrl+C in terminal 2). Expected: `agent_unavailable` fires after three failed checks (about 30 s at `--interval 10`) and a message reaches the channel.
2. A teammate confirms in the channel that they got it. Take a screenshot of the message (crop out any other conversation).
3. Start the agent again. Expected: a "cleared" message within one interval.
4. Fill in the table below and save the screenshot as `docs/evidence/observability/alert-drill.png`. Do not commit the webhook URL or private messages.

| Step | Time (UTC) |
| --- | --- |
| Failure injected | |
| Alert fired (checker output) | |
| Teammate confirmed receipt (name) | |
| Service recovered | |
| Alert cleared | |

### Drill record, Nov 30, 2026

Local fake stack on Annie's Mac, commit `85044ad`, checker at `--interval 10`, alerts to the team Slack channel. Run by Annie (the runbook's author); receipt confirmed by Shini Agarwal in the channel. Evidence: [alert-drill.jsonl](../evidence/observability/alert-drill.jsonl) (both messages `delivered: true`, Slack status 200) and [alert-drill.png](../evidence/observability/alert-drill.png).

| Step | Time (UTC) | Source |
| --- | --- | --- |
| Failure injected: agent stopped with Ctrl+C | between 21:22:52 and 21:23:02 | three failed checks 10 s apart ended at 21:23:22 |
| Alert `agent_unavailable` fired and reached Slack | 21:23:22 | `alert-drill.jsonl` |
| Teammate confirmed receipt: Shini Agarwal, "Received, checked the runbook" | 21:32 (4:32 PM EST) | Slack reply in the screenshot |
| Service recovered: agent restarted, first healthy check | 21:24:52 | agent log, `request_finished /health 200` |
| Alert cleared and reached Slack | 21:24:52 | `alert-drill.jsonl` |

Detection took 20–30 s with 10 s checks (expected: 3 failed checks). At the production interval of 30 s it is 60–90 s. The alert message named the owner and the runbook section; the release showed `dev` because `RELEASE` was not set in this local run.

The message in the screenshot says "(30 s apart)" although this drill checked every 10 s; the message now states the interval actually used (`scripts/observability/alerts.py`, fixed after the drill).

## Teammate investigation record

The rubric asks for a teammate to follow a failure using only these tools. Use this after the drill or a real incident.

| Question | Answer |
| --- | --- |
| Who investigated (not the author of the change) | |
| What they started from (alert, user report, run id) | |
| Commands used | |
| Which service failed, and how they knew | |
| What had already succeeded | |
| Was anything uncertain or written wrongly | |
| Time from start to answer | |
| What was confusing or missing in this runbook | |

### Investigation record, Dec 3, 2026 (00:33 UTC)

Local fake stack on Dayana's Mac, commit `936efc8`, set up as in [SLO-RESULTS.md, "How to produce them"](../SLO-RESULTS.md#how-to-produce-them-local-about-25-minutes), with the agent started as `FAKE_MODEL_FAIL=1 uvicorn scripts.observability.fake_stack:agent_app ...`. **The failure was made on purpose for this test:** `FAKE_MODEL_FAIL=1` makes every call to the fake model fail, and nothing else was broken. The investigator worked as if the cause were unknown and used only this runbook to find it. No real user, model or provider was involved. Each service's output went to a log file (`api.log`, `agent.log`), and every `sudo docker logs document-storage-<service>` below was run as a `grep` on that file. Commands were run with AI assistance; the investigator read only this runbook to interpret them.

| Question | Answer |
| --- | --- |
| Who investigated (not the author of the change) | Dayana (did not write this runbook or the observability code) |
| What they started from (alert, user report, run id) | A user report: `documentagent ask "What is missing for the ATLAS review?"` (dev user `dayana`) answered "The language model could not be reached (injected model failure). Nothing was changed" and `[blocked] Run run_a9592e47436a83f3dcf2a03aff882f88. Stopped because a step failed`. Started from that run id; no alert (the checker was not running) |
| Commands used | [Follow one failed run](#follow-one-failed-run) 1: `grep '"run_id":"run_a9592e47…"' agent.log`. 2: `grep 'request_id=1acbf8b31bdb4512b6dae0e7cad3e4f9' api.log`. [Agent failures](#agent-failures) 1: `grep '"event":"run_finished"' agent.log \| grep '"outcome":"failed"'`. 2: `curl -s http://127.0.0.1:8001/metrics \| grep llm_calls_total`. [Fallback](#if-the-operations-view-or-alerts-are-down): `curl` of both `/health` routes, both `/metrics` with the listed greps, and `grep -E 'status=5\|request_failed\|internal_error' api.log`. Then `documentagent readiness ATLAS` to check that the direct workflow still works |
| Which service failed, and how they knew | **The model, called by the agent.** The run's events were `run_started` → `llm_call_finished` with `"outcome":"error"` (0 tokens, 304 ms) → `run_finished` with `"outcome":"failed","error_code":"model_error"`, `tool_calls: 0`. By the runbook, "`llm_call_finished` with `error` is the model" and `model_error` is the model provider. Agent metrics agreed: `llm_calls_total{outcome="error"} 1` and `runs_terminal_total{outcome="failed",stop_reason="model_error"} 1`. The API was not at fault: its only lines for that request id were two `GET /v1/whoami` with `status=200`, and its log had 0 `5xx`/`request_failed`/`internal_error` lines |
| What had already succeeded | Sign-in (the agent's `whoami` check against the API, 200 twice) and run admission (`run_started`). Nothing after the first model call: no tool calls, so no workflow and no proposal; step 3 of "Follow one failed run" did not apply. Still working: API `/health` ok, agent `/health/ready` ok, writes and agent not paused, 0 active runs, and the no-AI `readiness ATLAS` workflow finished (`wf_11276337…`), as "Agent unavailable" says the direct commands do |
| Was anything uncertain or written wrongly | No. `run_finished` had no `proposal_id`, the run made 0 tool calls, and the user-facing answer said "Nothing was changed", which matches "a failed run changes nothing" (Agent failures, step 3) |
| Time from start to answer | About 15 s: user report at 00:33:40 UTC, cause identified (`model_error`, API healthy) at 00:33:54, direct-workflow check done at 00:34:00. Fast because the commands were copied from the runbook and run with AI assistance; a person typing them would take a few minutes |
| What was confusing or missing in this runbook | (1) Every command assumes Docker on the VM; for the laptop fake stack the local equivalent (read the terminal's or log file's output) is not written down. (2) The API log is `key=value` text and the agent log is JSON, so the two greps look different; the runbook shows both, but this is easy to miss. (3) Setup, not this runbook: a personal `.env` with `LOCAL_SLACK_SIGN_IN=1` and an `https` `SLACK_REDIRECT_URI` makes the fake API refuse every local request with `403 HTTPS required`, and the agent's `/health/ready` then says the API is not ready. Fixed by starting terminal 1 with `LOCAL_SLACK_SIGN_IN=0 LOCAL_DROPBOX_OAUTH=0` (and the other `LOCAL_*_OAUTH=0`); SLO-RESULTS.md should mention it. The CLI also needs `pip install ./clients/cli`, which the setup does not say. (4) In this test the user-facing message says "injected model failure", which hints at the cause; the conclusion above rests on the logs and metrics the runbook points to, not on that text |
