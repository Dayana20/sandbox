# Agent service (HW3 Milestone 2, Level 3)

Owner: Annie Jain. Code: `services/agent/`. Tests: `tests/agent/`. Evaluations: [docs/evals/](evals/README.md).

The agent lets a user ask in plain language, for example *"What is missing for my Atlas review?"* or *"Prepare my Friday review for Atlas"*. A language model chooses tools, the tools call the execution API as that user, and the agent answers from what the API returned.

It is a **separate process** from the execution API. It holds **no provider credentials**, never calls Dropbox, Google Calendar or Trello itself, and **cannot approve anything**: a proposal is saved only when the user approves it in the CLI or Slack (`POST /v1/proposals/{id}/decision` on the execution API).

```text
CLI / Slack ──► Agent service :8001 ──► Execution API :8000 ──► HW2 contracts ──► Dropbox / Team 5 calendar / Team 4 Trello
   (user's token)      │  (same token, forwarded)        ▲
                       └─► model (Claude or GPT, or the scripted FakeModel in tests)
CLI / Slack ─────────────────── approve / reject ────────┘
```

## Run it locally

```bash
# 1. The execution API, with dev sign-in and a local database
export AUTH_MODE=dev DATABASE_URL=sqlite:///./local.db
alembic upgrade head
uvicorn app.main:app --port 8000

# 2. The agent, in a second terminal (same DATABASE_URL: runs are stored in agent_runs)
export DATABASE_URL=sqlite:///./local.db EXECUTION_API_URL=http://127.0.0.1:8000
export AGENT_MODEL_PROVIDER=anthropic AGENT_MODEL_NAME=<model id> ANTHROPIC_API_KEY=...
#   or: AGENT_MODEL_PROVIDER=openai AGENT_MODEL_NAME=<model id> OPENAI_API_KEY=...
uvicorn services.agent.app:create_app --factory --port 8001

# 3. Ask it something
curl -s -X POST http://127.0.0.1:8001/v1/agent/runs \
  -H "Authorization: Bearer dev:alice" -H "Content-Type: application/json" \
  -d '{"message": "What is missing for my ATLAS review?", "client_request_id": "try-1"}'
```

Without a model key, `AGENT_MODEL_PROVIDER=fake` (the default) starts the service and answers that no model is configured.

## Contract C2: agent runs

| Method and path | What it does |
| --- | --- |
| `POST /v1/agent/runs` | `{"message", "client_request_id"?}`. Runs the agent once. `201` with the run; the same `client_request_id` again returns the same run with `200` and does not run again (a CLI retry or a Slack event delivered twice) |
| `GET /v1/agent/runs/{id}` | The run, with its proposal's **current** status from the execution API |
| `POST /v1/agent/runs/{id}/messages` | `{"message"}`. Answers the agent's clarifying question. Only for a run in `awaiting_clarification`; otherwise `409` |
| `GET /health` | Liveness; calls nothing |
| `GET /health/ready` | `503` if the execution API is unreachable |
| `GET /metrics` | Counts and timings for operators; keep port 8001 private |

Run requests can also get `429 overloaded` (over the concurrency limit; retry with the same `client_request_id`) and `503 agent_paused` (the operator's stop switch).

Every run route needs `Authorization`. The agent forwards it to the execution API and asks `GET /v1/whoami` who the caller is; it never takes a user id from the body or from the model. Another user's run id is `404`. Errors use the usual body `{"error": {"code", "message"}}`.

A run looks like this:

```json
{
  "run_id": "run_…",
  "status": "awaiting_approval",
  "stop_reason": "answered",
  "answer": "I prepared the ATLAS review pack: 2 open issues, 1 note, no meeting yet.\n\nProposal pr_… is waiting for your approval. Nothing has been saved yet.",
  "proposal_id": "pr_…",
  "proposal_status": null,
  "workflow_ids": ["wf_…"],
  "steps": [{"step": 1, "tool": "prepare_project_review", "arguments_digest": "3f9a…", "outcome": "ok", "error_code": null, "latency_ms": 1840}],
  "usage": {"input_tokens": 2310, "output_tokens": 145},
  "model": "<model id>", "prompt_version": "2026-11-30.1", "tool_version": "2026-11-30.1"
}
```

Statuses: `completed`, `awaiting_approval` (a proposal exists; the API, not the model, decides this), `awaiting_clarification`, `failed` (model unreachable or sign-in expired), `stopped` (a limit was reached).

## Tools (contract C3)

| Tool | Calls | Changes | Notes |
| --- | --- | --- | --- |
| `review_readiness(project_key)` | `POST /v1/workflows` scenario S2 | Nothing in any provider (records a workflow) | **The composed tool**: reads storage, issue tracker and calendar in one call |
| `prepare_project_review(project_key, review_date, meeting_start?, meeting_end?)` | `POST /v1/workflows` scenario S1, then `GET /v1/proposals/{id}` | Creates a **proposal** only; nothing is saved | Returns the exact document and path so the model can describe what the user is asked to approve |
| `get_workflow_status(workflow_id)` | `GET /v1/workflows/{id}` | Nothing | |
| `get_proposal(proposal_id)` | `GET /v1/proposals/{id}` | Nothing | |
| `ask_user(question)` | — | Stops the run | For an unclear project or date |

Every tool's input is a Pydantic model with `extra="forbid"`: an argument the tool does not define (for example a `user_id` the model made up) is rejected, and so are bad keys, dates and times. A tool name that does not exist (for example `approve_proposal`) is rejected and the model is told which tools exist. Each call to the API uses the idempotency key `agent:<run_id>:<call number>`, so a retried run never starts a second workflow for the same call.

## The loop and its limits

`services/agent/loop.py`: the model picks tools → each call is validated → run through the API → the result goes back to the model → until the model answers, asks the user, or a limit is hit.

| Limit | Default | Setting |
| --- | --- | --- |
| Model turns per run | 6 | `AGENT_MAX_STEPS` |
| Time per run | 60 s | `AGENT_MAX_SECONDS` |
| Tokens per run (in + out) | 30,000 | `AGENT_MAX_TOTAL_TOKENS` |
| Timeout per API or model call | 30 s | `AGENT_REQUEST_TIMEOUT_SECONDS` |
| Size of one tool result | 6,000 characters; strings cut at 1,500 | `services/agent/tools.py` |

The agent never retries a tool on its own. A failed step (for example the calendar is down) goes back to the model as a tool error, so the answer says what could not be read instead of guessing. A `401` from the API stops the run.

## Safety

| Guarantee | How | Test |
| --- | --- | --- |
| The agent cannot approve or write | No tool calls the decision route; `FakeApi` has no such method | `test_unknown_tool_such_as_approve_is_refused…`, `test_prepare_review_ends_awaiting_approval_and_never_saves` |
| The model cannot pick the user | Identity comes from `GET /v1/whoami` with the caller's token; tool inputs forbid extra fields | `test_a_user_id_from_the_model_is_rejected_not_used`, `test_another_user_cannot_read_or_continue_the_run` |
| Retrieved text is treated as data | Tool results say so; the system prompt says so; and even an obeying model has no write tool | `test_prompt_injection_in_a_note_cannot_approve_anything`, eval case `ADV-injection` |
| "Saved" is never claimed by the agent | `awaiting_approval` and the proposal line come from the API's answer | `test_a_limit_after_a_proposal_still_reports_it` |
| Bounded work | Step, time and token limits | `test_step_limit…`, `test_time_limit`, `test_token_limit` |
| Duplicate requests do one run | `client_request_id` → the same run id per user | `test_the_same_client_request_id_returns_the_same_run…` |
| No secrets or contents in the trace | The trace keeps tool name, argument hash, outcome, latency | `test_trace_has_no_arguments_or_results` |
| Live model adapters send the right shape | Request and response parsing with the HTTP call replaced | `tests/agent/test_model.py` |

All of these run in CI with the scripted `FakeModel`: no model key, no network.

## State

Runs are stored in the `agent_runs` table (`app/db/models.py`, migration `0002`), keyed by run id and user id, after every message. Nothing lives only in process memory, so a restart or a second agent process continues a run. The agent reads and writes only `agent_runs`; it never touches the credential or approval tables.

## Operations

The agent serves `GET /metrics` (runs started and finished, outcomes, completion time, model calls, tokens, estimated cost, tool calls) and writes one JSON event per run step with the `run_id` and the request id it forwards to the API. At most `AGENT_MAX_CONCURRENT_RUNS` runs (default 4) work at once; more get `429 overloaded` with `Retry-After`. The operator can pause new runs without a restart (`AGENT_PAUSED` or the pause file); reading runs still works. Details, alerts and SLOs: [OBSERVABILITY.md](OBSERVABILITY.md).

## Deployment notes (for Yashwanth)

- Same image as the API, second process: `python -m uvicorn services.agent.app:create_app --factory --host 0.0.0.0 --port 8001`. Publish it on `127.0.0.1:8001` and route it through the Nginx gateway (for example `/agent/` → `127.0.0.1:8001`), like the API.
- Settings: `EXECUTION_API_URL=http://127.0.0.1:8000` (or the API container's name), `DATABASE_URL` (the same database), `AGENT_MODEL_PROVIDER`, `AGENT_MODEL_NAME`, and the model key (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY`) as a secret.
- Liveness `/health`, readiness `/health/ready`. A model outage does not fail either, so it never causes a restart loop.

## Known limitations

- S2's result gives the model counts and what is missing, not the notes' text, so the agent cannot summarise note contents; S1's proposal shows the first line of each note.
- The calendar contract cannot list events, so "meetings" means only meetings this service scheduled.
- Per-user provider connections are not in the execution API yet (HW3-08), and Team 4's Trello package cannot take per-user credentials ([CONTRACT_INVENTORY.md](CONTRACT_INVENTORY.md)).
- A run happens inside the HTTP request. A slow model can take most of the 60 seconds; there is no background worker.
