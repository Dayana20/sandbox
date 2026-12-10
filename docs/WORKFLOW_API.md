# Workflow API and database (HW3-04, HW3-05)

The fixed Project Review workflows (contract C1) and their proposals and approvals (C5). The CLI calls these directly; the agent service calls them for the signed-in user. Every endpoint needs sign-in (`get_api_user`); the acting user never comes from the request body.

With local Slack sign-in enabled, browser requests can use the Slack session
cookie. Send the `csrf_token` from `/v1/me` as `X-CSRF-Token` on workflow and
proposal POST requests. Development bearer tokens remain available in
explicit dev mode, which is forbidden in production. Production Slack sign-in
has been on in production since Dec 3, 2026; see [authentication.md](../authentication.md).
With database-backed Slack sign-in, separately issued CLI bearer credentials
can also authenticate `/v1` workflow and project requests without cookie CSRF.
The production gateway forwards bearer headers only on the routes the API authenticates itself (#103).

Production-session workflow requests must also include `trello_list_id` in
`inputs`: the full 24-character lowercase hexadecimal ID of the Trello list
the user selects for that workflow. The list is accessed using that user's
connection, not the service's shared account. The selected ID becomes part of
the stored inputs and idempotency comparison. `/v1/trello-picker` lets a signed-in
user select a list and run the review-readiness scenario; its
`/v1/connections/trello/lists` endpoint accepts the browser session or CLI
bearer credential and returns the user's open lists.
Dropbox, Trello, and Calendar have opt-in production connection and
disconnect routes; provider-specific revocation semantics are documented in
[authentication.md](../authentication.md#disconnect-and-reconnect).

Capabilities and gaps of the three verticals behind these steps: [CONTRACT_INVENTORY.md](CONTRACT_INVENTORY.md).

## Endpoints

| Method and path | What it does |
| --- | --- |
| `POST /v1/workflows` | Runs a scenario. `201` with the workflow; the same `idempotency_key` again returns the first workflow (`200`); the same key with a different request is `409` |
| `GET /v1/workflows/{id}` | Status, per-step results and errors, proposal id, result |
| `POST /v1/workflows/{id}/cancel` | Cancels a workflow waiting for approval. Completed writes are not undone |
| `GET /v1/proposals/{id}` | The exact change approval would make: target path, full document content, meeting times, version and hash |
| `POST /v1/proposals/{id}/decision` | `{"decision": "approve" or "reject", "proposal_version", "proposal_hash"}`. Approval runs each action once, verifies it by reading it back, and records the outcome. Repeating the same decision returns the recorded result |
| `GET /v1/projects` | Lists valid project folder names from the signed-in user's Dropbox connection; no shared-account fallback |

Another user's workflow or proposal id is `404`, so the API never confirms it exists. Errors use the HW1 body `{"error": {"code", "message"}}`; a failed step also carries `code`, `status`, `message` and `retryable` in its `error`.

## Scenarios

**S1 `prepare_project_review`**, inputs `project_key`, `review_date` (`YYYY-MM-DD`), optional `schedule_meeting: {start, end}` (RFC 3339 with offset):

1. `read_storage`: notes in `/projects/<KEY>/notes/` (up to 20 files, 64 KiB each)
2. `read_issues`: open issues whose title mentions the key, e.g. `[ATLAS] …`
3. `read_calendar`: meetings this service scheduled for the project (the calendar contract cannot list)
4. Proposal: save the review pack at `/projects/<KEY>/reviews/<date>.md`, and schedule the meeting if asked. Status `awaiting_approval`

If any read fails, the workflow is `failed`, names the step, and proposes nothing: a review built on missing data would look complete but not be.

**S2 `review_readiness`**, input `project_key`: the same three reads, no writes. A failed read gives `partially_completed`, with the unreadable part listed under `unknown` instead of guessed.

## Statuses

Workflow: `running` → `awaiting_approval` → `completed` / `partially_completed` / `failed` / `uncertain` / `cancelled`; S2 ends `completed` or `partially_completed`.

Proposal: `awaiting_approval` → `executing` → `verified_completed` / `partially_completed` / `failed` / `uncertain`; or `rejected` / `cancelled` / `expired` (after `PROPOSAL_TTL_SECONDS`, default 1 day).

## Guarantees and how they are enforced

| Guarantee | How | Test (`tests/test_v1_workflows.py`) |
| --- | --- | --- |
| A write happens only after approval of the exact version | Decision must match `version` and `proposal_hash` (sha256 of the canonical payload) | `test_approval_must_name_the_current_hash` |
| At most one execution | One `UPDATE … WHERE status = 'awaiting_approval'` claims the proposal; `approvals.proposal_id` is unique | `test_repeated_approval_writes_once` |
| Users are isolated | Every query filters on `user_id` | `test_another_user_cannot_see_or_approve` |
| No blind retries | An upload that errors is checked by reading the file back: same bytes = done, missing = failed, unreadable = `uncertain` | `test_write_that_succeeded_despite_an_error_is_reconciled` and the two after it |
| State survives restarts | Everything is in the database; nothing pending lives in memory | `test_pending_approval_survives_a_restart` |
| No content in the audit log | `audit_events` stores action, record id, outcome, request id | `test_actions_are_audited_without_content` |

## Database

SQLAlchemy models in `app/db/models.py`; Alembic migrations in `migrations/`. Tables: `users`, `workflows`, `workflow_steps`, `proposals`, `approvals`, `tracked_events`, `audit_events`. Dayana's auth tables (sessions, identities, provider connections) reference `users.id` and are added as later migrations; Shini authors and merges all migrations.

```bash
# DATABASE_URL: postgresql+psycopg://user:pass@host/db in deployment; SQLite locally by default
alembic upgrade head                      # apply migrations
alembic revision --autogenerate -m "…"    # new migration after changing models (then review it)
alembic downgrade -1                      # undo the last one
```

In the container: `docker compose exec api alembic upgrade head`. The production PostgreSQL instance, its credentials and backups belong to Yashwanth.

`tests/test_migrations.py` checks that the migrations build exactly the models' schema and downgrade cleanly; CI runs it on PostgreSQL 17.

## Try it locally

```bash
export AUTH_MODE=dev DATABASE_URL=sqlite:///./local.db
alembic upgrade head
uvicorn app.main:app --reload
curl -X POST http://127.0.0.1:8000/v1/workflows -H "Authorization: Bearer dev:alice" \
  -H "Content-Type: application/json" \
  -d '{"scenario":"review_readiness","inputs":{"project_key":"atlas"},"idempotency_key":"try-1"}'
```

## Known limitations

- Production session workflows use the user's stored Dropbox, Calendar, and
  Trello connections. Trello currently supports workflow reads of the
  explicitly selected list. In local Trello
  OAuth mode, review-readiness requests selecting a
  list use the user's Trello and Dropbox connections; Calendar and other local
  workflow paths can still use configured service providers.
- Reads run inside the request. Fine for the bounded reads above; a long workflow would need a worker.
