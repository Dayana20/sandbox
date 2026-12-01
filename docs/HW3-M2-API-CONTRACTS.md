# Contracts for the terminal and Slack clients

For Laya's interfaces. This lists what a client may rely on and points to the
owners' documents for the detail; it does not restate them. As of Stage 1F
(2026-12-01) **nothing a client calls was removed or changed**. One operator
route was added: `GET /health/ready`.

## Services

| Service | On the host | Through the gateway | Contract |
| --- | --- | --- | --- |
| Execution API | `127.0.0.1:8000` | `https://<address>/v1/...` | [WORKFLOW_API.md](WORKFLOW_API.md) (C1 workflows, C5 proposals), [README](../README.md) (storage) |
| Agent | `127.0.0.1:8001` | `https://<address>/agent/v1/agent/...` | [AGENT.md](AGENT.md) (C2 runs) |

The `/agent/` prefix is removed by the gateway: `/agent/v1/agent/runs` is the
agent's `/v1/agent/runs`.

## Stable surface

| Call | Notes |
| --- | --- |
| `GET /v1/whoami` | `{"id": ...}` for the caller |
| `POST /v1/workflows` | `scenario`, `inputs`, `idempotency_key`. `201`; the same key again `200`; same key, different request `409` |
| `GET /v1/workflows/{id}`, `POST /v1/workflows/{id}/cancel` | |
| `GET /v1/proposals/{id}` | Show this to the user before asking them to approve |
| `POST /v1/proposals/{id}/decision` | `decision`, `proposal_version`, `proposal_hash`. Only the user's client calls it; the agent has no approve tool |
| `POST /v1/agent/runs` | `message`, optional `client_request_id` (reuse it on retry). `201`, or `200` for a repeat |
| `GET /v1/agent/runs/{id}` | Includes the proposal's current status |
| `POST /v1/agent/runs/{id}/messages` | Only while `awaiting_clarification`, else `409` |
| `POST /v1/agent/runs/{id}/cancel`, `POST /v1/agent/runs/cancel` | The second takes `client_request_id`, for Ctrl+C before the id is known |

Errors are always `{"error": {"code", "message"}}`. Another user's id is `404`.

| Answer a client should handle | Meaning |
| --- | --- |
| `401 unauthenticated` | Sign in |
| `429 overloaded` with `Retry-After` | Agent busy; retry with the same `client_request_id` |
| `503 agent_paused`, `503 writes_paused` | Operator stop switch; a proposal stays approvable |
| `503 database_unavailable` | Retry later; nothing was written to a provider |
| `502 execution_api_error` (agent) | The API could not be reached or failed |

Send `X-Request-ID` (`[A-Za-z0-9_-]{1,128}`) and print it on errors: the same id
appears in the agent's events and the API's access lines.

A change to anything above needs the clients' owner to agree first.

## Sign-in through the gateway: undecided, and blocking

**In the merged code no production sign-in exists.** `get_current_user` accepts
only `Bearer dev:<name>`, which production refuses, so every `/v1` and agent
call answers `401`. Local development works with `AUTH_MODE=dev`
([AGENT.md](AGENT.md#run-it-locally)).

The gateway also uses `Authorization` for its own Basic login and removes it
before forwarding, so a client's own credential cannot pass today.

Dayana's branch `hw3-production-auth` (`102dc00`, no pull request, not merged)
adds production Slack sign-in. Its contract, as written there:

- Enabled only with `PRODUCTION_SLACK_SIGN_IN=1`, `ENV=production`,
  `AUTH_MODE=session`, PostgreSQL, `TOKEN_ENCRYPTION_KEY`, Slack credentials, a
  session secret of at least 32 characters and `SLACK_ALLOWED_WORKSPACE_IDS`.
- The credential is a **session cookie**, with an `X-CSRF-Token` header (from
  `GET /v1/me`) on state-changing requests.
- It requires the API to trust forwarded headers from the Nginx peer only, and
  ships `infra/nginx/slack-auth-map.conf`, a replacement for the gateway's `map`
  that removes the Basic login from the sign-in and `/v1` workflow routes.
- Production provider connection routes are not implemented, and Google refuses
  an IP address as an OAuth redirect host.

Two things it does not cover, which the team has to decide:

1. **The agent.** It requires an `Authorization` header and forwards only that
   header to the API, so a cookie session cannot use the agent.
2. **The terminal client.** A cookie and CSRF flow starts in a browser.

| Option | Needs |
| --- | --- |
| A. Cookie sessions everywhere | Agent forwards `Cookie` and `X-CSRF-Token` (Annie); CLI keeps a cookie jar (Laya); gateway map also covers `/agent/` (Yashwanth) |
| B. A bearer token issued after Slack sign-in | Token issuance and checking (Dayana); gateway lets `Bearer` requests to `/v1` and `/agent/v1` through without Basic and forwards the header (Yashwanth). The agent already forwards it |

Owners: Dayana (sign-in), with Annie, Laya and Yashwanth. The gateway change is
small once chosen. It was **not** made now: forwarding a header no production
credential uses, or reusing the gateway password or development tokens, would
weaken the protection in front of the API.
