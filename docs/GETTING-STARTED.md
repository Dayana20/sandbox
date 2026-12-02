# Getting started: Project Review Agent

The Project Review Agent prepares a project review for you. It reads a project's notes from your
Dropbox, its open issues from your Trello list and the review meetings it scheduled in your Google
Calendar, writes a review document, and shows it to you. **Nothing is saved until you approve that
exact document.** About 15 minutes the first time.

Address: **https://syncflow.duckdns.org**

**Quick path (course staff and classmates):** join our Slack workspace (step 1), sign in, connect
your three accounts (step 2), add one project folder and one Trello card (step 3), install the CLI
(step 4), then try the sample task: *Prepare my Friday review for ATLAS* (step 5). Approve it and
open the saved document in your Dropbox.

## What you need

- **Our Slack workspace.** You sign in with Slack. Join it with the invite link in our submission
  (or ask Team 1 on the class Slack).
- **A Dropbox, a Google and a Trello account.** Your own; the product only ever uses yours.
  Google: our Google app is in testing mode, so only listed test users can connect Google Calendar.
  Course staff are listed; anyone else, ask Team 1 to add your Google address.
- **Python 3.14** and `git`, for the terminal client (CLI).

## 1. Sign in (browser)

Open **https://syncflow.duckdns.org/v1/auth/slack/start**, choose our workspace and allow it.
You land on a page that shows your Slack ids and a `csrf_token` in JSON: that page means you are
signed in. Keep this tab open for step 2. (Don't share the token.)

## 2. Connect Dropbox, Google Calendar and Trello (browser)

There is no "Connect" button yet: each connection is started from the browser's developer console.
In the signed-in tab from step 1 (the page at `https://syncflow.duckdns.org/v1/me`), open the
developer console (Chrome: View → Developer → JavaScript Console; Safari: enable the Develop
menu first), paste this and press Enter:

```javascript
(async () => {
  const provider = "dropbox"; // then run it again with "calendar", then "trello"
  const me = await fetch("/v1/me").then(r => r.json());
  const r = await fetch(`/v1/connections/${provider}/start`, {
    method: "POST", headers: { "X-CSRF-Token": me.csrf_token },
  });
  if (!r.ok) { console.error("Could not start:", r.status, (await r.json()).error?.message); return; }
  window.location.assign((await r.json()).authorization_url);
})();
```

The provider asks you to sign in and allow access; you then land on
`https://syncflow.duckdns.org/v1/connections/<provider>` showing `"status": "connected"`.
Go back to `https://syncflow.duckdns.org/v1/me` and repeat with `"calendar"` and `"trello"`.

Check all three at any time:
`/v1/connections/dropbox`, `/v1/connections/calendar`, `/v1/connections/trello`.
Trello access lasts one day; after that its status is `reauth_required`: run the snippet again.

## 3. Give it a project to review (Dropbox and Trello)

The agent reviews one project at a time, named by a short key such as `ATLAS`.

- **Notes, in Dropbox.** Connecting Dropbox created a folder for our app under **Apps** in your
  Dropbox. Inside it, create `projects/ATLAS/notes/` and put one or two text or Markdown files
  there (meeting notes, a status update).
- **Issues, in Trello.** On any board, in a list you choose, add a card or two whose **title
  contains the key**, e.g. `[ATLAS] Fix the login bug`. Only open cards whose title names the
  project are counted.
- **Meetings.** The calendar contract cannot list your calendar, so the agent only sees review
  meetings it scheduled itself. The first review has none; that is expected.

## 4. Install and open the terminal client

```bash
git clone https://github.com/Dayana20/sandbox.git && cd sandbox
python3.14 -m venv .venv && source .venv/bin/activate
pip install ./clients/cli
export DOCUMENTAGENT_API_URL=https://syncflow.duckdns.org
export DOCUMENTAGENT_AGENT_URL=https://syncflow.duckdns.org/agent
documentagent
```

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
   `projects/ATLAS/reviews/<date>.md` in your Dropbox app folder, reads it back to check it, and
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
| `"status": "reauth_required"` for Trello | Trello access lasts a day | Run the step 2 snippet with `"trello"` again |
| The CLI says you need to sign in again | Your sign-in expired or was revoked | Menu option 1 |
| A step shows `[failed]` with a provider name | That provider did not answer | Nothing was saved; the line under it says what to do. Try again in a minute |
| `[unknown]` after approving | The save may have happened but could not be confirmed | Check the file in Dropbox before trying again |
| `503 writes_paused` or `agent_paused` | The team paused saving or the agent | Try later; reading still works |
| The agent says you have no open Trello lists | Your Trello account has no open list it can read | Create a list with a card that names the project, then ask again |
| The agent says Dropbox or Trello is not connected | That connection is missing or was disconnected | Run the step 2 snippet for that provider again |

## Limits of this first version

At most about 10 people at once; meetings are only those the agent scheduled; issues are matched by
the project key in their title; documents of 10 MiB or less. Found a problem? Open an issue in
[our repository](https://github.com/Dayana20/sandbox/issues) with the label `launch-feedback`.
