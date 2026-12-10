# `documentagent`: terminal interface

The terminal client for the Project Review Agent (HW3 Milestone 2, Level 2). Owner: Laya.

You type a request in plain English, or a `/command`. The CLI shows each step as it finishes and
which step failed, and before anything is saved it shows you the exact change and asks you to
approve it.

```text
› /review ATLAS 2026-12-05
Preparing the ATLAS review for 2026-12-05 (fixed workflow, no AI)
  [done] Read project notes (Dropbox)
  [done] Read open issues (Trello)
  [done] Read review meetings (Google Calendar)
╭─ Proposed change (nothing saved yet) ───────────────────────────╮
│ 1. Save a document to Dropbox at /projects/ATLAS/reviews/...md  │
│ ... the full document ...                                       │
╰─────────────────────────────────────────────────────────────────╯
Approve this exact change? [a]pprove / [r]eject / [l]ater: a
  [done] Save /projects/ATLAS/reviews/2026-12-05.md
[finished] Proposal pr_…. Saved, and checked by reading it back.
```

## Install and use the deployed product

One command, from the release: no clone and no source build. The same file works on macOS, Linux and Windows, and
[uv](https://docs.astral.sh/uv/) fetches Python 3.14 if you don't have it:

```bash
uv tool install https://github.com/Dayana20/sandbox/releases/download/hw3-m2-1.2.0/documentagent-1.2.0-py3-none-any.whl
documentagent
```

Checksums are in `SHA256SUMS` on the [release page](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.2.0);
changes per release are in [CHANGELOG.md](../../CHANGELOG.md).

The CLI connects to the deployed product (`https://syncflow.duckdns.org`) by default; choose
**1 (sign in)** and sign in with Slack in your browser. Before your first review, connect Dropbox,
Google Calendar and Trello: see [docs/GETTING-STARTED.md](../../docs/GETTING-STARTED.md).

Update by installing a newer release's wheel the same way (`uv tool install --force <wheel URL>`); remove with
`uv tool uninstall documentagent`. With pipx instead: `pipx install --python python3.14 https://github.com/Dayana20/sandbox/releases/download/hw3-m2-1.2.0/documentagent-1.2.0-py3-none-any.whl`. To build from source
instead (an option, not required): `uv tool install "git+https://github.com/Dayana20/sandbox@hw3-m2-1.2.0#subdirectory=clients/cli"`.

The steps below run everything on your own computer with in-memory providers instead.

## Getting started (about 5 minutes)

You need Python 3.14 and a copy of this repository.

**1. Install.** Run these from the repository root:

```bash
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e "clients/cli[test]"
```

**2. Start the services.** Open a second terminal in the repository root and run:

```bash
source .venv/bin/activate
python clients/cli/dev/local_stack.py
```

This runs the team's real API (port 8000) and agent (port 8001) on your computer. Dropbox, Trello
and Google Calendar are replaced by in-memory copies that already contain two projects, **ATLAS**
and **BOREALIS**, so you don't need any accounts. Leave this terminal open.

**3. Open the CLI.** Back in the first terminal, run:

```bash
documentagent --local
```

`--local` points the CLI at these services; without it, it connects to the deployed product.

**4. Try it.** You'll see a welcome screen and a numbered menu. Type `1` to sign in with any
lowercase name, then pick from the menu: it lists your projects and asks for anything else it
needs. Press Enter at any time to see the menu again, and `q` to quit.

> **Plain-English requests (menu option 3, or typing a question) need a language model key.**
> Without one, the agent answers that no model is configured; everything else works. To use it,
> start the services with a key in the same terminal:
> `export AGENT_MODEL_PROVIDER=anthropic AGENT_MODEL_NAME=<model id> ANTHROPIC_API_KEY=<key>`

If you prefer typing commands, these do the same things:

| Type | What happens |
|---|---|
| `/login alice` | Signs you in as `alice` (any lowercase name works locally) |
| `/readiness ATLAS` | Reads notes, issues and meetings and tells you what's missing. Saves nothing |
| `/review ATLAS 2026-12-05` | Builds a review document and shows it. Type `a` to save it, `r` to reject, `l` to decide later |
| `/files /projects/ATLAS/reviews` | Shows the saved review |
| `What's missing for my ATLAS review?` | Asks the agent in plain English (needs a model key, see above) |
| `/quit` | Leaves |

**5. See a failure.** Stop the services (Ctrl+C) and start them again with Trello "down":

```bash
python clients/cli/dev/local_stack.py --fail issues
```

Then run `/review ATLAS 2026-12-05`. The CLI shows which step failed, says that nothing was saved,
and tells you what to do next. `/readiness ATLAS` still reports what it could read and marks the
issues as unknown instead of guessing.

![Forced Trello failure: the failed step is named, nothing is proposed or saved, and the next step is shown; readiness reports a partial result](../../docs/evidence/cli/forced-failure-trello.png)

*Recorded Dec 2, 2026 on `hw3-milestone2` with `local_stack.py --fail issues` (Level 2: make one
step fail with a controlled implementation).*

## Commands

| In the session | One-shot (scripts) | What it does |
|---|---|---|
| plain English | `documentagent ask "..."` | Asks the agent. It may ask you a question back; just type the answer |
| `/login [name]` | `documentagent login alice` | Slack sign-in in the browser on a server; a name on the local stack; `--token` to paste a credential |
| `/logout`, `/whoami` | same | Revoke your sign-in and forget it, or ask the server who you are |
| `/readiness <PROJECT> [--list ID]` | `documentagent readiness ATLAS` | Fixed workflow, no AI: what's missing. Saves nothing |
| `/review <PROJECT> <date> [start end]` | `documentagent review ATLAS 2026-12-05` | Fixed workflow, no AI: builds the review and asks before saving. Optional meeting times, e.g. `2026-12-05T10:00:00-05:00` |
| `/approve <pr_id>`, `/reject <pr_id>` | same | Decide on a waiting proposal |
| `/runs [id]` | `documentagent runs <id>` | Where a workflow (`wf_`), agent run (`run_`) or proposal (`pr_`) stands |
| `/cancel [id]` | same | Cancel an agent run, or a workflow still waiting for approval |
| **Ctrl+C** | | While the agent is working: cancels the run on the server and shows which steps had already run |
| `/new` | | Drop the agent's open question and start over |
| `/files [folder]` | `documentagent files /projects` | List Dropbox files through the API |
| `/meeting "<title>" <start> <end>` | same | The Milestone 1 workflow (event, notes, issue) |
| `/health` | same | Check that the API and the agent answer |

### What the status words mean

| Tag | Meaning |
|---|---|
| `[working]` | Still running |
| `[waiting]` | Waiting for you: approve or reject, or answer the agent's question |
| `[done]` / `[finished]` | Finished. For a save, it was read back to check it |
| `[failed]` / `[blocked]` | A step failed. The step is named, and the line after it says what to do |
| `[partial]` | Finished, but part couldn't be read or done; that part is listed |
| `[unknown]` | A change may have happened but couldn't be confirmed. Check before retrying |
| `[cancelled]` / `[rejected]` | Stopped by you. Nothing more will run; nothing was saved by a rejection |

### Settings

| Variable | What it sets |
|---|---|
| `--local` (flag) | Use the local stack: API `http://127.0.0.1:8000`, agent `http://127.0.0.1:8001` |
| `DOCUMENTAGENT_API_URL` | Execution API (default: the deployed product, `https://syncflow.duckdns.org`) |
| `DOCUMENTAGENT_AGENT_URL` | Agent service (default: `<API URL>/agent`, or port 8001 for the local API) |
| `DOCUMENTAGENT_SESSION_STORE=file` | Keep the session in `~/.config/documentagent/sessions.json` (mode `0600`) instead of the OS keychain |

## How it fits (and what it never does)

```text
documentagent ──► agent :8001 (plain English, C2) ──► execution API :8000 ──► Dropbox / Trello / Calendar
      └──────────► execution API :8000 (fixed workflow C1, approvals C5) ──┘
```

- The CLI calls **only** the agent service and the execution API, never a provider or the database.
- The agent can't approve anything. Approval always comes from you in the CLI:
  `POST /v1/proposals/{id}/decision` with the proposal's version and hash, which the API checks.
- The CLI keeps only your session token (OS keychain, or a `0600` file), never a provider token.
- Every run sends a `client_request_id`, so Ctrl+C can cancel it before the CLI knows the run id
  (`POST /v1/agent/runs/cancel`), and a retried request doesn't start a second run.
- Text from the server (file names, issue titles, model answers) is printed as plain text, so it
  can't change the terminal's formatting.

## Signing in on a server

On the local stack (`--local`), `/login <name>` is enough. On the deployed product (the default) or another server:

1. `/login` (or menu option 1) opens your browser. Sign in with Slack and click **Approve**.
2. The browser sends a one-time code back to the CLI on `http://127.0.0.1:<port>/callback`. The CLI
   checks the `state`, then exchanges the code and its PKCE verifier at `POST /v1/auth/cli/token`.
3. The refresh token goes in the OS keychain. The 15-minute access token is renewed automatically
   shortly before it expires, one terminal at a time (a reused refresh token signs you out).
4. `/logout` revokes the whole token family (`POST /v1/auth/cli/revoke`), so it stops working at the
   API and the agent even if the access token has expired.

Backup: `/login --token` takes a credential generated at `/v1/auth/cli` (7 days, shown once).
Lost device: sign in from a trusted browser, open `/v1/auth/cli` and choose **Sign out other devices**.

With sign-in, the menu lists **your** projects (`GET /v1/projects`, from your own Dropbox) and your
**Trello lists** (`GET /v1/connections/trello/lists`). The chosen list is sent as
`inputs.trello_list_id`; from the command line use `--list <24-character id>`. A real server requires
a list, so the menu never offers to skip it there: if your lists can't be loaded (Trello disconnected,
or its one-day access expired) it says to reconnect Trello at `/v1/connections` and starts nothing.
Only the local stack (`--local`) lets you press Enter to skip Trello.

## Tests

```bash
cd clients/cli
python -m pytest -q
ruff check .
mypy
```

`tests/test_shell.py` drives whole terminal sessions against the team's **real** API and agent
in-process (`dev/stack.py`). Only the providers are fakes, and the model is scripted. It covers:

- sign-in and sign-out
- readiness
- review with approve, reject and decide-later
- a decided or cancelled proposal can't be approved
- **a forced Trello failure**, which must name the step, give a next step and save nothing
- agent answers, proposals, and clarifying questions
- the agent being down
- Ctrl+C cancel
- server text shown literally

CI (`.github/workflows/ci.yml`, step **Run CLI tests**) installs the CLI and runs these tests
and `mypy` on every pull request.

## Teammate cold run (rubric 6.1)

A teammate who didn't write the CLI follows **Getting started** above with no help. Record it here:

| Date | Who | Reached step | Where they got stuck | Time | What we changed |
|---|---|---|---|---|---|
| Dec 2, 2026 | Annie (wrote the agent, not the CLI) | Step 4: signed in, prepared and approved a review from the menu | In "Prepare a review" she typed `1` for the date; the CLI only said the date was wrong after the calendar and time questions, so she had to start over. The model-key requirement for plain-English requests was only mentioned near the bottom | Not timed; "clear and quick" | The date, start time and meeting length are now checked as soon as they're typed and asked again (`ask_until_valid`, tests in `test_shell.py`); the model-key note moved into step 4 |

Her summary: the menu and the approve step were easy to follow.
