# Getting started: Project Review Agent

The Project Review Agent prepares a project review for you. It reads a project's notes from your
Dropbox, its open issues from your Trello list and the review meetings it scheduled in your Google
Calendar, writes a review document, and shows it to you. **Nothing is saved until you approve that
exact document.** About 15 minutes the first time.

Address: **https://syncflow.duckdns.org**

**Quick path (course staff and classmates):** join our Slack workspace (see "What you need"), sign in (step 1),
connect your three accounts (step 2), add one project folder and one Trello card (step 3), install the CLI
(step 4), then try the sample task: *Prepare my Friday review for ATLAS* (step 5). Approve it and
open the saved document in your Dropbox.

## What you need

- **Our Slack workspace.** You sign in with Slack. Join it with the invite link in our submission
  (or ask Team 1 on the class Slack).
- **A Dropbox, a Google and a Trello account.** Your own; the product only ever uses yours.
  Google: our Google app is in testing mode, so only listed test users can connect Google Calendar.
  Course staff are listed; anyone else, ask Team 1 to add your Google address.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, to install the terminal client (CLI).
  It also fetches the Python version the CLI needs, so you don't install Python yourself.

## 1. Sign in (browser)

Open **https://syncflow.duckdns.org/v1/auth/slack/start**, choose our workspace and allow it.
You land on the **Connect your accounts** page: that means you are signed in. Keep using this
browser for step 2.

## 2. Connect Dropbox, Google Calendar and Trello (browser)

The **Connect your accounts** page (**https://syncflow.duckdns.org/v1/connections**) lists Dropbox,
Google Calendar and Trello, each with its status and a **Connect** button.

1. Click **Connect** next to Dropbox. Dropbox asks you to sign in and allow access.
2. You come back to the same page, which says *Dropbox connected* and shows it as *Connected*.
3. Do the same for Google Calendar, then Trello. When all three are connected, the page shows
   how to install the terminal client (step 4).

Come back to this page at any time to check all three. Trello access lasts one day; after that
Trello shows *Needs reconnecting*: click **Reconnect**. Google Calendar access lasts seven days while our Google app is
in testing mode; after that, click **Reconnect** next to Google Calendar.

## 3. Give it a project to review (Dropbox and Trello)

The agent reviews one project at a time, named by a short key such as `ATLAS`.

- **Notes, in Dropbox.** At the top level of your Dropbox (not inside **Apps**), create
  `projects/ATLAS/notes/` and put one or two text or Markdown files there (meeting notes, a
  status update).
- **Issues, in Trello.** On any board, in a list you choose, add a card or two whose **title
  contains the key**, e.g. `[ATLAS] Fix the login bug`. Only open cards whose title names the
  project are counted.
- **Meetings.** The calendar contract cannot list your calendar, so the agent only sees review
  meetings it scheduled itself. The first review has none; that is expected.

## 4. Install and open the terminal client

```bash
uv tool install https://github.com/Dayana20/sandbox/releases/download/hw3-m2-1.2.0/documentagent-1.2.0-py3-none-any.whl
documentagent
```

The first command installs `documentagent` once from the
[1.2.0 release](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.2.0): the same file works on macOS, Linux and
Windows, and `uv` fetches the Python version it needs. From then on, open it from any terminal with
`documentagent`. To check the download, compare its SHA-256 with `SHA256SUMS` on the release page
(`shasum -a 256 <file>` on macOS and Linux, `Get-FileHash <file>` in PowerShell). What changed in each release:
[CHANGELOG.md](../CHANGELOG.md). It connects to **https://syncflow.duckdns.org** by itself. No `uv`? Install it
with `curl -LsSf https://astral.sh/uv/install.sh | sh` (macOS, Linux) or
`powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` (Windows), then open a new terminal. If the terminal
says `documentagent` is not found after the install, run `uv tool update-shell` and open a new terminal.

You see a welcome screen and a numbered menu. Choose **1 (sign in)**: your browser opens, sign in
with Slack and click **Authorize**. The terminal then says you are signed in. Your sign-in is kept
in your computer's keychain and renewed automatically.

## 5. Prepare a review and approve it

From the menu:

1. **Check readiness**: pick your project (the menu lists the folders in your Dropbox) and your
   Trello list. It reports what it found and what is missing. Nothing is saved.
2. **Prepare a review**: pick the project, the list and a date. You see each step (notes, issues,
   meetings) finish, then the **whole proposed document** and where it would be saved.
3. Type **a** to approve, **r** to reject, or **l** to decide later. On approve it saves
   `projects/ATLAS/reviews/<date>.md` in your Dropbox, reads it back to check it, and
   says *Saved, and checked by reading it back*. Open it in Dropbox to see it.

You can also ask in plain English, for example *What is missing for my ATLAS review?* or
*Prepare my Friday review for ATLAS*. The agent may ask you a question back (just type the
answer), takes about 5 to 20 seconds, and never saves anything itself: a proposed document always
comes back to you to approve. Press **Ctrl+C** to cancel a running request.

The agent reads issues from your own Trello lists. With one open list it uses that one; with
several it asks which one, naming each as board / list, and uses only the one you choose. If two
projects match the name you gave, it asks which one too.

Commands instead of the menu: `/readiness ATLAS --list <list id>`,
`/review ATLAS 2026-12-04 --list <list id>`, `/approve <proposal id>`, `/whoami`, `/logout`.
Type `/help` for the rest.

## 6. When you are done

- **Sign out of the CLI:** `/logout`. It stops working everywhere at once.
- **Disconnect a provider:** see "Disconnect and reconnect" in [authentication.md](../authentication.md).
- **Lost a laptop:** sign in in a browser, open `https://syncflow.duckdns.org/v1/auth/cli` and
  choose **Sign out other devices**.

## If something goes wrong

| You see | What it means | Do |
| --- | --- | --- |
| `Slack workspace is not allowed` | You signed in to another workspace | Join ours (invite in the submission) and sign in again |
| Google says the app is blocked or unverified | Your Google address is not a test user | Ask Team 1 to add it |
| Trello shows *Needs reconnecting* (or `"status": "reauth_required"`) | Trello access lasts a day | Open `/v1/connections` and click **Reconnect** next to Trello |
| The CLI says you need to sign in again | Your sign-in expired or was revoked | Menu option 1 |
| A step shows `[failed]` with a provider name | That provider did not answer | Nothing was saved; the line under it says what to do. Try again in a minute |
| `[unknown]` after approving | The save may have happened but could not be confirmed | Check the file in Dropbox before trying again |
| `503 writes_paused` or `agent_paused` | The team paused saving or the agent | Try later; reading still works |
| The CLI says it couldn't load your Trello lists | Trello is not connected, or its one-day access expired | Open `/v1/connections`, click **Connect** or **Reconnect** next to Trello, then pick the option again |
| The agent says you have no open Trello lists | Your Trello account has no open list it can read | Create a list with a card that names the project, then ask again |
| The agent says Dropbox or Trello is not connected | That connection is missing or was disconnected | Open `/v1/connections` and click **Connect** for that provider |

## Limits of this first version

At most about 10 people at once; meetings are only those the agent scheduled; issues are matched by
the project key in their title; documents of 10 MiB or less. Found a problem? Open an issue in
[our repository](https://github.com/Dayana20/sandbox/issues) with the label `launch-feedback`.
