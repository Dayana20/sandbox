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
documentagent
```

**4. Try it.** You'll see a welcome screen and a numbered menu. Type `1` to sign in with any
lowercase name, then pick from the menu: it lists your projects and asks for anything else it
needs. Press Enter at any time to see the menu again, and `q` to quit.

If you prefer typing commands, these do the same things:

| Type | What happens |
|---|---|
| `/login alice` | Signs you in as `alice` (any lowercase name works locally) |
| `/readiness ATLAS` | Reads notes, issues and meetings and tells you what's missing. Saves nothing |
| `/review ATLAS 2026-12-05` | Builds a review document and shows it. Type `a` to save it, `r` to reject, `l` to decide later |
| `/files /projects/ATLAS/reviews` | Shows the saved review |
| `What's missing for my ATLAS review?` | Asks the agent in plain English (needs a model key, see below) |
| `/quit` | Leaves |

**5. See a failure.** Stop the services (Ctrl+C) and start them again with Trello "down":

```bash
python clients/cli/dev/local_stack.py --fail issues
```

Then run `/review ATLAS 2026-12-05`. The CLI shows which step failed, says that nothing was saved,
and tells you what to do next.

**Using the agent.** The plain-English requests need a language model. Start the services with a
model key in the same terminal, for example:

```bash
export AGENT_MODEL_PROVIDER=anthropic AGENT_MODEL_NAME=<model id> ANTHROPIC_API_KEY=<key>
```

Without a key, the agent answers that no model is configured, and the `/readiness` and `/review`
commands still work.

## Commands

| In the session | One-shot (scripts) | What it does |
|---|---|---|
| plain English | `documentagent ask "..."` | Asks the agent. It may ask you a question back; just type the answer |
| `/login <name>` | `documentagent login alice` | Dev sign-in. `/login --token` lets you paste a session token instead |
| `/logout`, `/whoami` | same | Forget the session on this device, or ask the server who you are |
| `/readiness <PROJECT>` | `documentagent readiness ATLAS` | Fixed workflow, no AI: what's missing. Saves nothing |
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
| `DOCUMENTAGENT_API_URL` | Execution API (default `http://127.0.0.1:8000`) |
| `DOCUMENTAGENT_AGENT_URL` | Agent service (default `http://127.0.0.1:8001`) |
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

**Sign-in.** Right now the API accepts only its dev sign-in (`Bearer dev:<name>`). For real users,
the CLI will take a session token (`/login --token`) once the session-token flow with Dayana is
agreed. Only `cmd_login` in `documentagent/shell.py` changes.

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

### Suggested CI job (for `.github/workflows/ci.yml`)

```yaml
  cli:
    name: CLI tests
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: |
          python -m pip install -r requirements.txt
          python -m pip install -e "clients/cli[test]"
      - working-directory: clients/cli
        env:
          DOCUMENTAGENT_SESSION_STORE: file
        run: |
          python -m pytest -q
          ruff check .
          mypy
```

## Teammate cold run (rubric 6.1)

A teammate who didn't write the CLI follows **Getting started** above with no help. Record it here:

| Date | Who | Reached step | Where they got stuck | Time | What we changed |
|---|---|---|---|---|---|
| | | | | | |
