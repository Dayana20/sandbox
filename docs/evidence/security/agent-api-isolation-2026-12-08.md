# Agent to API isolation: the two legacy routes (Dec 8, 2026)

Investigation of the concern raised during the `hw3-m2-1.1.0` production security validation: the agent container can
reach two legacy, unauthenticated execution API endpoints over the internal Docker network. Code and tests only; no
production change was made or tested. Investigated by Annie at `d21c39a` (`hw3-milestone2`).

## 1. Which endpoints

| Route | What it does | Credentials it uses | User check | Approval |
| --- | --- | --- | --- | --- |
| `/files`: `GET` (list), `GET /files/metadata`, `GET /files/download`, `POST` (upload), `PUT` (replace), `PATCH` (move), `DELETE` | Reads, writes, moves and deletes files | The **shared** Dropbox account (`DROPBOX_*` settings, `app/dependencies.py`) | none | none |
| `POST /workflows/meeting` | Creates a calendar event, saves a notes document and opens an issue, in one request | The **shared** Calendar (Team 5), issue tracker (Team 4) and Dropbox settings | none | none |

Both are the Milestone 1 routes (`app/api/routes/{upload,list,read,download,replace,update,delete,workflows}.py`). In
production their only protection is the gateway's Basic login ([gateway route list](../../../tests/gateway_routes.py),
`PROTECTED_ROUTES`). The API itself never asks who the caller is on them.

Two other routes without a user check are reachable the same way but expose no data: `GET /health/provider` (asks the
shared Dropbox account whether it answers, returns a status) and `GET /metrics` (counts and timings).

## 2. Who can reach them without the gateway

`compose.production.yaml` puts the API on three networks, and the agent on the same three: `default`, `backend` and
`agent-api` (agent `10.254.254.3`, API `10.254.254.2`). Any of the three reaches port 8000 directly, so the gateway's
login does not apply. The Slack bot is the exception: `SLACK_BOT_PEER_ADDRESSES` limits its address to the token
exchange (`tests/test_slack_bot_peer_restriction.py`). Nothing limits the agent.

## 3. Does the agent need them

**No.** In production (`ENV=production`, so `shared_storage` is off) the agent's API client calls only `/v1/whoami`,
`/v1/me`, `/v1/projects`, `/v1/connections/trello/lists`, `POST /v1/workflows`, `GET /v1/workflows/{id}`,
`POST /v1/workflows/{id}/cancel`, `GET /v1/proposals/{id}`, and `/health/ready` for its own readiness
(`services/agent/api_client.py`, `services/agent/app.py`). It calls `GET /files` only on local and evaluation stacks,
to list projects from the shared account. It never calls `/workflows/meeting`.

## 4. Do they allow provider access without a user and without approval

**Yes, reproduced on a production-mode application** (production sign-in on, the same settings a deployment checks at
start; fake providers), with requests from the agent's address `10.254.254.3` and no credential:

| Request | Result before the change |
| --- | --- |
| `POST /files` (upload `/projects/ATLAS/notes/secret.md`) | `201`: written |
| `GET /files?path=/projects/ATLAS/notes` | `200`: listed |
| `GET /files/download` | `200`: contents returned |
| `DELETE /files` | `204`: deleted |
| `POST /workflows/meeting` | `201`: one event and one issue created |
| Control: `GET /v1/whoami`, `POST /v1/proposals/{id}/decision` | refused (`403`) |

**What this reaches:** the team's **shared** provider accounts, not any user's own Dropbox, Calendar or Trello. Every
user's data is reached only through the `/v1` routes, which take the user's credential and write only after that
user's approval.

**Who could use it:** nothing in the agent's code does. The model cannot make an HTTP request of its choosing (its tools
are fixed, A9 in DESIGN.md), so a prompt injection cannot reach these routes. The exposure is to code running in the
agent container (a compromised dependency, a code-execution bug) or in any other container on those networks.

**Confirmed on production (Dec 8, Yashwanth, read-only; no production change).** Both legacy routes are mounted; the
shared Dropbox refresh token and the shared Trello credentials are present; `CALENDAR_IMPL=team5` and `TRACKER_IMPL=team4`;
nothing shows that the production agent depends on these routes. So the routes do reach the shared Dropbox, Calendar and
Trello accounts from the agent's network today, and the concern is real. The team decided to include the fix in
`hw3-m2-1.2.0`.

The two questions the check answered:

1. Whether the production API still has the shared Dropbox credentials and the shared Team 5 and Team 4 settings it had
   under Milestone 1. If not, these routes fail with a configuration error instead of reaching a provider.
2. Whether any team process still uses `/files` or `/workflows/meeting` through the gateway login on production.

The read-only checks used (names and counts only, no values printed):

```
curl -s http://127.0.0.1:8000/openapi.json | python3 -c 'import json,sys; print(sorted(p for p in json.load(sys.stdin)["paths"] if p.startswith(("/files","/workflows/"))))'
sudo grep -cE '^DROPBOX_REFRESH_TOKEN=.+' <the API's environment file>
sudo grep -E '^(CALENDAR_IMPL|TRACKER_IMPL)=' <the API's environment file>
```

## 5. Proposed restriction (in this change, not deployed)

**With production sign-in on, the two legacy routes are not mounted at all**, unless `LEGACY_SHARED_ROUTES=1`
(`app/main.py`, `app/api/router.py`, `app/core/config.py`). A request for them then finds no route (`404`), from the
agent, from any other container and through the gateway. Development and test stacks are unchanged.

Why this rather than an address rule like the Slack bot's: the agent reaches the API on three networks, two of them with
addresses Docker assigns, so a rule on `10.254.254.3` alone would be passed by calling the API's address on `default` or
`backend`. Removing the routes closes every path at once.

What it changes for people: the CLI's `/files` and meeting commands stop working against production. They already
needed the gateway's Basic login there, which users do not have. The gateway checks keep passing: the gateway answers
`401` for these paths before the API is asked.

## 6. Regression tests

`tests/test_legacy_shared_routes.py` (14 tests):

- each of the 8 legacy requests, from the agent's address with production sign-in, gets `404` and changes nothing in
  the fake providers;
- with `LEGACY_SHARED_ROUTES=1` the same requests read, create and delete again (a control, so the test cannot pass by
  refusing everything);
- the user-scoped routes the agent needs are still mounted;
- development keeps `/files`;
- every call the agent's API client makes in production mode goes to a `/v1` route, never `/files` or `/workflows/`;
- the two requests of the runbook's internal check get `404` with "No such endpoint" when the routes are absent and `400`,
  with no provider called, when they are present, so the check can tell the two apart safely.

`tests/test_gateway_routes.py` now classifies routes with the legacy ones mounted, so the gateway's route list still
covers them if someone opts back in. Without the change, the new tests fail; with it, the whole suite passes.

## 7. Still open (residual risk, not addressed here)

- **The agent holds the user's credential during a run.** Code running in the agent container could call
  `POST /v1/proposals/{id}/decision` as that user. The agent has no tool for it, and its client never calls it (test
  above), but the API cannot tell the agent's call from the user's. Closing it needs the agent on the `agent-api`
  network only toward the API (its own egress network, a separate database network) and then an address rule that
  refuses the decision route from the agent. That is a Compose and network change, for a later release.
- `GET /health/provider` and `GET /metrics` stay reachable without a user from the internal networks; neither returns
  provider data.

## 8. Rollout, when the team agrees

1. Merge into `hw3-m2-1.2.0` (team decision, Dec 8); **no production change before that release.**
2. On the lab: the internal check in the [runbook, 10.8](../../HW3-M2-FINAL-EXECUTION-RUNBOOK.md#108-prove-the-trust-and-readiness)
   prints `404 route absent` twice and `[]` (matrix `ISO-09`), and one S1 run through the agent still finishes.
3. On production after the release: the same check ([runbook, 13.3](../../HW3-M2-FINAL-EXECUTION-RUNBOOK.md#133-verify)),
   the smoke test's S1 and S2 runs, and the gateway checks.
4. Roll back by digest if anything a user relies on breaks. Setting `LEGACY_SHARED_ROUTES=1` in the API's environment
   brings the routes back without a new image; it is a configuration change, so it goes through the release tool's
   re-baseline like any other.
