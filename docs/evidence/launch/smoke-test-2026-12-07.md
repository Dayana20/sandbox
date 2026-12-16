# Smoke test on the deployed product (Dec 7, 2026)

Rollout stage 3 of [LAUNCH-READINESS.md](../../LAUNCH-READINESS.md#4-rollout-plan-and-stop-action-rubric-105): a readiness
question and a review preparation through the agent, on `https://syncflow.duckdns.org`, with the user's own accounts.
Run by Annie on Dec 7, 2026, about 8:30 to 8:50 PM EST, following [GETTING-STARTED.md](../../GETTING-STARTED.md) and the
terminal client. Release: `hw3-m2-1.1.0` (commit `b24857a`, deployed Dec 7 at 4:28 PM EST, before this run; the API's
`docstore_build_info` showed `b24857a` the same evening, [monitoring check](monitoring-2026-12-07.md)). Real Slack, Dropbox,
Trello and Google Calendar; the real model.

**Result: both scenarios completed.** The agent asked instead of guessing when it had to, the proposal was saved only
after approval, and the saved document was verified by reading it back and matched what the agent reported.

## Steps and results

| # | Step | Expected | Observed |
| --- | --- | --- | --- |
| 1 | Sign in with Slack in the browser, then in the CLI (menu 1) | Signed in as one account | Signed in (account shown as `usr_...` in the CLI prompt) |
| 2 | Connect Dropbox, Google Calendar and Trello at `/v1/connections` | All three connected | All three connected. The Trello account was created for this test |
| 3 | Ask *"What is missing for my ATLAS review?"* with a Trello account that has no boards | A clear refusal, nothing run | `[failed] ... (no_trello_list)`: "you don't have an open Trello list for the issue check. Create or open a Trello list, then ask me again." No workflow started |
| 4 | Create board *Atlas* (lists To Do, Doing, Done; two `[ATLAS]` cards in To Do) and ask again | The agent asks which list instead of choosing | `trello_list_required`, then the question *"Which Trello list should I read for ATLAS issues: Atlas / To Do, Atlas / Doing, or Atlas / Done?"* |
| 5 | Answer *Atlas / To Do* | Readiness answer from the chosen list only | Run `run_b447613da845aec9adb1b5f6ca13986e`: "no notes in /projects/ATLAS/notes and no review meeting scheduled through this service. The selected Trello list, Atlas / To Do, has 2 open issues." |
| 6 | Ask *"Prepare my Friday review for ATLAS"*, choose *Atlas / To Do*, read the proposal, approve with `a` | A proposal; saved only after approval; verified | Proposal `pr_2b4b1a94727343b48075d9f4ca9c0a5d`: `[done] Save /projects/ATLAS/reviews/2026-12-11.md`, "Saved, and checked by reading it back." The date is next Friday from Dec 7 |
| 7 | Open the saved file in Dropbox | The document the agent described | `projects/ATLAS/reviews/2026-12-11.md`, 344 bytes, at the top level of the user's Dropbox: the two open issues with their Trello ids, "No meetings scheduled through this service", "No notes in /projects/ATLAS/notes", and an agenda. It matches step 6 and the provider records |

## What we found (launch-week observations)

1. **The getting-started page sends users to the wrong Dropbox folder.** It says connecting Dropbox creates a folder
   under **Apps**. The production Dropbox app has full Dropbox access, so `projects/` is at the top level of the user's
   Dropbox. The note for step 5 was first placed under `Apps/<another app>/projects/ATLAS/notes/`, which the product
   cannot see, so both answers correctly reported no notes. Fix: correct step 3 of the page (owner: Shini).
2. **The list question is shown as a failure.** Before asking which list, the CLI prints
   `[failed] Check notes, issues and meetings (trello_list_required)`. Nothing failed: the guard refused to guess. It
   should read as "needs your choice" (owner: Laya).
3. **The CLI menu asks for a raw Trello list id.** "What's missing?" from the menu asks for a 24-character list id; a new
   user has no way to find it without opening the board's JSON. The plain-English request picks the list by name
   instead, so this test used it (owner: Laya).
4. **A typed command went to the agent.** Typing `clear` (meaning "clear the terminal") was sent to the agent as a
   request; it answered by asking what help was wanted. Harmless, but the CLI could treat common shell words as commands
   (owner: Laya).
5. **Worth keeping:** the `no_trello_list` answer in step 3 told the user exactly what to do, and the list question in
   step 4 named every list as board / list.

## Second run, recorded (about 9:08 PM EST)

The note was copied to `projects/ATLAS/notes/standup.md` at the top level and the earlier review was deleted, so
`projects/ATLAS/reviews/` started empty. Recording (55 s):
[s1-prepare-review-2026-12-07.mp4](s1-prepare-review-2026-12-07.mp4); the review preparation part as an animated image:
[s1-prepare-review-2026-12-07.gif](s1-prepare-review-2026-12-07.gif).

| Step | Expected | Observed |
| --- | --- | --- |
| *"What is missing for my ATLAS review?"*, answer *Atlas / To Do* | 1 note and 2 issues | Run `run_794af6de863f415d733b255e7d29d4f8`: "Your ATLAS review has 1 note and 2 open issues. No review meeting is scheduled through this service, which is the only item flagged as missing." |
| *"Prepare my Friday review for ATLAS"*, answer *Atlas / To Do*, approve with `a` | A proposal with the note and both issues; saved only after approval; verified | Proposal `pr_cbd7191cc1b14bb2aa7984381177fe25` (version 1) showed the whole document: both `[ATLAS]` issues with their Trello ids, no meetings, the note `/projects/ATLAS/notes/standup.md: Login bug blocks the release. Owner: Sam.`, and the agenda. After `a`: `[done] Save /projects/ATLAS/reviews/2026-12-11.md`, "Saved, and checked by reading it back." |
| Open `projects/ATLAS/reviews/` in Dropbox | The new file with the same content | `2026-12-11.md` appeared and showed the same sections as the proposal |
