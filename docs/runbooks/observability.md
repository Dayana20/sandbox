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
# 3. The workflow's own record: which step failed and why (code only).
# Development/fake stack only (production rejects dev credentials):
curl -s -H "Authorization: Bearer dev:<user>" http://127.0.0.1:8000/v1/workflows/<workflow_id>
# Deployed session mode: use the signed-in browser console instead; never copy a cookie into a terminal:
# fetch('/v1/workflows/<workflow_id>').then(r => r.json()).then(console.log)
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

Do this once before launch against the deployed **lab**, through an SSH tunnel that keeps both metrics ports on loopback, and record the result. Never inject this failure in production. The person who runs it should not be the one who wrote this runbook (the Level 5 game day rule). The Nov 30 fake-stack record below is prior evidence, not a substitute for this deployed-lab drill.

```bash
# Laptop terminal 1: leave the tunnel running
ssh -N -L 18000:127.0.0.1:8000 -L 18001:127.0.0.1:8001 <lab>
# Laptop terminal 2: read the secret without echoing it
read -s ALERT_SLACK_WEBHOOK_URL && export ALERT_SLACK_WEBHOOK_URL
python -m scripts.observability.alerts --api http://127.0.0.1:18000 \
  --agent http://127.0.0.1:18001 --interval 10 \
  --evidence docs/evidence/observability/alerts-lab-<date>.jsonl
```

1. Write down the time and, on lab SSH, run `sudo docker stop document-storage-agent`. Expected: `agent_unavailable` fires after three failed checks (about 30 s at `--interval 10`) and a message reaches the channel.
2. A teammate confirms in the channel that they got it. Take a screenshot of the message (crop out any other conversation).
3. On lab SSH run `sudo docker start document-storage-agent`, then require `/health/ready` to return 200. Expected: a "cleared" message within one interval.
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
