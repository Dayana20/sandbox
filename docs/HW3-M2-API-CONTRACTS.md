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

## Sign-in through the gateway

Decided and built (2026-12-02); [HW3-M2-GATEWAY-AUTH.md](HW3-M2-GATEWAY-AUTH.md) has the detail, the lab checklist and what
is still open. Both options that were on the table now exist, and the gateway lets both through:

| Client | Credential | What the gateway does |
| --- | --- | --- |
| Browser | Session cookie `local_slack_session` (set at Slack sign-in), plus `X-CSRF-Token` (from `GET /v1/me`) on every state-changing request | Passes the cookie and the header as sent. No gateway login is asked on the sign-in, `/v1` workflow and proposal routes or the five agent run routes |
| Terminal client | `Authorization: Bearer sfcli_...` from `documentagent login` (PKCE) | Forwards the header only on the routes that use it (`/v1/whoami`, `/v1/projects`, `/v1/connections/trello/lists`, workflows, proposals, `/v1/auth/cli/logout` and the agent run routes), and only if it has exactly the token's shape |
| Anything else | The gateway's own Basic login | Asked on every other route. It is never forwarded to the API or the agent |

The API checks the credential itself on every request, and the agent forwards the caller's own credential and asks the
API who it is (`GET /v1/whoami`), so a signed-out or revoked session fails at both. Nothing here uses a shared privileged
credential or a development token: `Bearer dev:...` is dropped at the gateway.

**Not working yet: agent runs in production mode.** The agent calls the API over plain HTTP on the Docker network, and
the API's production origin check refuses that (`403`), so an agent run answers `502 execution_api_error` until the
agent's calls satisfy the check without weakening it. That is Annie's change; it is a strict `xfail` in
`tests/test_gateway_end_to_end.py` so it cannot be forgotten. Until then, `POST /agent/v1/agent/runs` works only
against an API in development mode (local use).
