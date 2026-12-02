# `docbot`: Slack interface

The second interface to the Project Review Agent (extra credit: the same workflows from the CLI
and from Slack). Owner: Laya. It reuses the CLI's API and agent clients (`clients/cli`), so both
interfaces call the same endpoints and say the same things.

```text
/docagent readiness ATLAS                  what's missing (saves nothing)
/docagent review ATLAS 2026-12-05          build the review → [Approve] [Reject]
/docagent review ATLAS 2026-12-05 --list <trello list id>
/docagent ask what's missing for ATLAS?    the agent, in plain English
/docagent answer <run id> <answer>         answer the agent's question
/docagent help
```

Every reply shows each step, which step failed and what to do next, and the exact document before
anything is saved. Approve and Reject send the proposal's version and hash; the API refuses a
changed, old, already-decided or someone else's proposal.

## How the bot knows who you are

The bot never decides who the user is, and keeps no credentials between requests.

```text
Slack ──signed request──► bot ──same bytes + X-Bot-Secret──► API  POST /v1/auth/slack/bot-token
                           │                                    1. bot secret matches
                           │                                    2. Slack signature (v0, HMAC-SHA256) matches the body,
                           │                                       timestamp ≤ 5 minutes old
                           │                                    3. signature not seen before (slack_request_replays)
                           │                                    4. team + user from the signed body only; workspace
                           │                                       allowed; Slack user already signed in with Slack
                           ◄───────── 5-minute bearer for that user ─┘   (else: "sign in first" link)
                           └──► API / agent as that user (like the CLI) ──► reply to Slack's response_url
```

- Button clicks are signed by Slack too and go through the same check, as the person who clicked.
- The bot checks Slack's signature itself as well, so unsigned traffic never reaches the API.
- It posts only to `https://hooks.slack.com/...` (the `response_url` Slack sent), so it needs **no
  Slack bot token**.
- It calls the API and the agent on the server's loopback addresses, never a provider or the database.

API side: `app/auth/slack_bot.py`, tests in `tests/auth/test_slack_bot_token.py`. The table is
migration `0011_slack_request_replays`, which also lets the API's role delete expired rows.

## Try it without Slack

```bash
python clients/cli/dev/local_stack.py      # terminal 1: real API + agent, fake providers
python clients/slack/try_locally.py        # terminal 2: plays Slack, signs requests like Slack does
```

Type `readiness ATLAS`, `review ATLAS 2026-12-05` and then `a` to approve. Locally the Slack user
`U_LAYA` acts as `dev:u_laya` (`DOCBOT_DEV_SIGN_IN=1`, refused unless the API is on 127.0.0.1).

## Running it on the server

**Bot settings:**

| Variable | Value |
|---|---|
| `SLACK_SIGNING_SECRET` | Slack app → Basic Information → Signing Secret |
| `SLACK_BOT_API_SECRET` | A random secret, at least 32 characters. The **API** gets the same value |
| `DOCBOT_API_URL` | `http://127.0.0.1:8000` (direct, not through the gateway) |
| `DOCBOT_AGENT_URL` | `http://127.0.0.1:8001` |

```bash
python -m uvicorn docbot.app:create_app --factory --host 127.0.0.1 --port 8002
```

**API settings:** `SLACK_SIGNING_SECRET` and `SLACK_BOT_API_SECRET` (both, or neither; it refuses to
start with only one), with production Slack sign-in on. Generate the shared secret with
`python -c "import secrets; print(secrets.token_urlsafe(32))"`.

**Gateway (Yashwanth):** route `https://<host>/slack/` → `127.0.0.1:8002/slack/` **without** the
Basic login (Slack can't send it; the bot checks Slack's signature instead). Keep
`/v1/auth/slack/bot-token` off the public routes: the bot calls it on loopback.

**Slack app (api.slack.com/apps → our app):**
1. *Slash Commands* → create `/docagent`, Request URL `https://<host>/slack/commands`.
2. *Interactivity & Shortcuts* → on, Request URL `https://<host>/slack/interactions`.
3. Scope `commands` (no bot token is used). Reinstall the app to the workspace.

Users must have signed in once with Slack (`https://<host>/v1/auth/slack/start`), which links their
Slack account; until then the bot replies with that link.

## Tests

```bash
cd clients/slack
python -m pytest -q      # 14 tests against the real API and agent in-process
ruff check .
mypy
```

CI runs them in the **Run Slack bot tests** step.

Not covered yet: a live run in our Slack workspace on the lab server (needs the deploy, the gateway
route and the Slack app settings above).
