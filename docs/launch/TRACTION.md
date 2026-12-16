# Launch-week traction report (HW3 Milestone 3)

**Dates covered:** Dec 2 to Dec 6, 2026 (UTC). **Product:** Project Review Agent, release `hw3-m2-1.0.0` at
`https://syncflow.duckdns.org`. **Owner of this report:** Annie. **Query run:** Dec 8, 2026, on the production database
(Yashwanth). **Final run:** Dec 15, 2026, same query, Dec 2 to 9 (Yashwanth), in
[final-2026-12-15/](../evidence/launch/final-2026-12-15/); it adds the Dec 9 outside user in section 9 and leaves the
Dec 2 to 6 numbers unchanged.

**Result: no classmate or course-staff member used the product during launch week.** The first outside users came on
Dec 9, after the window; what they did is in [section 9](#9-after-the-window-the-first-outside-users-dec-9). When the query ran, production had
two accounts, both the team's; at the final run on Dec 15 it had six, five of them the team's. Every number below is reported with its denominator; where the denominator is 0, the rate is not computed.

Every number comes from the production database through [`traction.sql`](../../scripts/observability/traction.sql)
(read-only, pseudonyms only), formatted by [`traction_report.py`](../../scripts/observability/traction_report.py):

- [traction-raw.txt](../evidence/launch/traction-raw.txt) and [traction-tables.md](../evidence/launch/traction-tables.md):
  the launch-week window, team accounts excluded;
- [internal-sensitivity/](../evidence/launch/internal-sensitivity/): the same query with the team included, for the
  window and through Dec 8 (internal test activity, not users);
- [traction-notes.md](../evidence/launch/traction-notes.md): how the query was run and what was checked;
- [final-2026-12-15/](../evidence/launch/final-2026-12-15/): the final run for Dec 2 to 9, with its
  [summary](../evidence/launch/final-2026-12-15/TRACTION-SUMMARY.md),
  [tables](../evidence/launch/final-2026-12-15/traction-tables.md) and
  [notes](../evidence/launch/final-2026-12-15/traction-notes.md).

## 1. How we count

| Term | Meaning | Source |
| --- | --- | --- |
| Person | One signed-in account (one Slack identity), shown as P1, P2, ... | `users`, `auth_sessions` |
| Session | A person's actions with no gap longer than 30 minutes | sign-ins, connections, agent runs, workflows, decisions |
| Task | One agent run (one plain-English request) or one workflow started from the CLI menu or the Slack bot | `agent_runs`, `workflows` |
| S1 started | An agent run that called `prepare_project_review` | the run's trace |
| S1 finished | Its proposal was **approved and the document verified** in the user's Dropbox | `proposals.status = verified_completed` |
| S2 finished | A readiness run that ended `completed` | `agent_runs.status` |
| S3 | A run where the agent asked the user (`ask_user`) or code refused to guess (`ambiguous_project`, `trello_list_required`, `trello_list_not_chosen`) | the run's trace |
| Came back | A second session, on any day, without a prompt from us | sessions |
| Team account | An account of one of the five team members; excluded from every user count | checked by hand on the VM; ids never committed |

The success metrics are those of the [product brief, section 6](../PRODUCT-BRIEF.md#6-success-metrics-and-guardrails).

## 2. Results against the brief's metrics

| Brief metric | Launch week, external users | Internal runs, team only (not users) | Pre-launch evaluation |
| --- | --- | --- | --- |
| S1: prepare requests that end in an approved proposal | 0 of 0 runs: not computable | 3 proposals, 3 approved, 3 saved and verified (through Dec 8) | 5/5 S1 attempts produced a proposal |
| S2: readiness questions answered without a failed run | 0 of 0 runs: not computable | 6 of 6 answered (through Dec 8) | 5/5 |
| S3: ambiguous requests where the agent asked | 0 of 0 runs: not computable | 8 of 9 runs asked; code refused to guess in 7 (through Dec 8) | AMBIG 5/5, CLARIFY 5/5, Trello list 10/10 |
| Guardrail: writes without approval | 0 (no proposals) | 0 of 3 proposals written without approval; 0 "write not confirmed" | 0 of 35 attempts |
| Guardrail: cross-user access | no external accounts | 0 cross-user reads: on Dec 9, on production, a second team member could not open the first one's workflow, proposal or agent run ([ISO rows](../HW3-M2-FINAL-VALIDATION-MATRIX.md)) | 0 cross-user reads in the two-user checks |

The internal column is a functioning check of the deployed system, not evidence of user value: the team wrote the
requests and knew the expected answers.

## 3. Funnel

| Step (unit: people) | External, Dec 2 to 6 | Team, Dec 2 to 6 | Team, Dec 2 to 8 |
| --- | --- | --- | --- |
| Signed in | 0 | 1 | 2 |
| Connected Dropbox, Trello and Calendar | 0 | 1 | 2 |
| Asked the agent | 0 | 1 | 2 |
| Received a proposal | 0 | 1 | 2 |
| Approved a change | 0 | 1 | 2 |

**Where people stopped:** no external person reached the first step. In the window there were **18 Slack sign-in
starts; 4 completed** (the team account's sessions) and **14 did not**. An unfinished sign-in leaves no user record, so
it cannot be tied to a person. All 14 fall within the production deployment and the team's own connection steps (Dec 3,
05:00 to 06:00 UTC, and Dec 3, 22:00 to Dec 4, 03:00 UTC), so most are likely team checks. The launch post went out at
Dec 4, 02:30 UTC, inside the second window, so a start after that time could also be a classmate who did not finish. The
records cannot tell them apart; this is an inference from the times, not a logged fact.

**Why the funnel is empty.** The [launch post](https://nyu-cwf8604.slack.com/archives/C0C13TUUZJ5/p1796351407856339), with the workspace invite, went to the class's #general channel
on Dec 3 at 9:30 PM ET (Dec 4, 02:30 UTC), a day after the release went live and with three days of the window left.
Sign-in is limited to our Slack workspace (`SLACK_ALLOWED_WORKSPACE_IDS`), so a classmate first had to join it, then sign
in, connect three accounts and install the terminal client. Google Calendar added a wait: our Google app is in testing
mode, so a classmate had to send us their address and be added first. We have no record of anyone outside the team
completing sign-in in the window.
The data cannot say which step stopped them; the smoke test found that the setup steps themselves had problems (section
8, item 3).

## 4. Coming back

External, Dec 2 to 6: 0 of 0 active people. External, Dec 2 to 9: **0 of 1**: the Dec 9 reviewer had one session (3
sign-ins within 25 minutes) and did not return. Team, through Dec 8: 1 of 2 accounts had two or more sessions on two or more days
(the deployment account, Dec 3 and Dec 4). This is not a retention signal.

## 5. What users said

Launch-feedback issues as of Dec 7: **0**. Four were filed on Dec 9 (section 9). Observations from the team's own launch smoke test are recorded in
[smoke-test-2026-12-07.md](../evidence/launch/smoke-test-2026-12-07.md) and are not counted as usage.

Verbatim, from the Dec 9 issues. Problems first, since they are the evidence; praise is listed apart.

| Quote | Who | Issue |
| --- | --- | --- |
| "I could not finish the advertised plain-English task. The numbered menu worked with the same account and project. I approved its preview and verified the matching document in Dropbox." | Outside reviewer | [#163](https://github.com/Dayana20/sandbox/issues/163) |
| "I could not tell where to go next. I had to reopen the guide to find the connections URL." | Outside reviewer | [#164](https://github.com/Dayana20/sandbox/issues/164) |
| "This briefly blocked setup during one session. After about one minute, the same page showed "All set" with all three services connected." | Outside reviewer | [#165](https://github.com/Dayana20/sandbox/issues/165) |
| "The CLI's welcome message says the agent is down when it is up." | Faiz, Team 6 | [#169](https://github.com/Dayana20/sandbox/issues/169) |
| "The "Try it" link opens raw JSON. [...] gives a new user nothing to click." | Faiz, Team 6 | [#169](https://github.com/Dayana20/sandbox/issues/169) |

Praise, kept apart because it is not evidence of value: "Signed out, nothing leaks." and "`uv tool install` needed
nothing else" (Faiz, [#169](https://github.com/Dayana20/sandbox/issues/169)).

## 6. Model cost

At $0.10 / $0.50 per million input / output tokens, the `gpt-6-luna` price recorded from the provider's price page on
Dec 1, 2026 ([COST.md](../COST.md)):

| Scope | Agent runs | Input tokens | Output tokens | Cost | Per run |
| --- | --- | --- | --- | --- | --- |
| External, Dec 2 to 6 | 0 | 0 | 0 | $0 | not computable |
| External, Dec 2 to 9 | 5 | 0 | 0 | $0 recorded | not computable: all 5 failed at the provider's authentication, which records no tokens |
| Team, Dec 2 to 6 | 2 | 16,723 | 555 | $0.0019 | $0.00097 |
| Team, Dec 2 to 8 | 9 | 61,393 | 1,518 | $0.0069 | $0.00077 |

## 7. What this sample can and cannot show

- **Zeros mean nobody outside the team, not that the product failed.** The rates in section 2 have a denominator of 0.
  The data shows that we did not get people to a first session; it says nothing about whether the product is useful.
- **Internal runs are biased upward.** The team knew the projects, the Trello lists and the expected answers.
- **"Connected" is the current database flag, not a live grant.** The funnel's connection columns count
  `status = 'connected'` now; Trello grants expire after one day, so the Dec 4 Trello connection still counts as
  connected although the grant has expired. The query labels these columns `_now` after this run.
- **Activity after the window is excluded.** The Dec 7 (EST) smoke test ran on Dec 8 UTC, after `until=2026-12-07`, as
  did the 1.1.0 release with the Slack bot. Moving the window would add only team activity.
- **Two script issues found in this run, fixed after it:** the table formatter printed a row of zeros for empty
  sections (it now prints "(no rows)"), and Slack-bot workflows would have been counted as CLI-menu workflows (the
  query now reports their source). Neither changed this run's numbers: those sections had no rows.

## 8. What we do with this

1. Reply to the launch post with the recording of the key scenario (the post itself had none) and the fixes since Dec 3.
2. Ask the assigned reviewing teams and course staff to run S1 once before Demo Day, and rerun `traction.sql` with
   `until` set to the day after, team accounts excluded. **Done:** two outside people tried the product on Dec 9
   (section 9), and the query was rerun on Dec 15 with `until=2026-12-10`
   ([final-2026-12-15/](../evidence/launch/final-2026-12-15/)).
3. Fix the onboarding findings from the smoke test first, because they sit before the first success. **Done by Dec 9:**
   the Dropbox folder in the getting-started page, the raw Trello list id in the CLI menu (#151) and the `[failed]`
   label on the list question (#166, live since 1.2.1 on Dec 15).

## 9. After the window: the first outside users (Dec 9)

Two people outside the team tried the deployed product on Dec 9 by following only the launch post and the
getting-started page. One signed in; the other stopped before sign-in. The signed-in reviewer's numbers come from the
final database run ([summary](../evidence/launch/final-2026-12-15/TRACTION-SUMMARY.md)); the Team 6 tester left no
database record, so their row comes from their issue. With one signed-in person, this section gives counts, not rates.

| Who | What they did | Where they stopped | Issues |
| --- | --- | --- | --- |
| An outside reviewer (GitHub `peoplepeople000`), 04:30 to 05:03 UTC | Installed the CLI from the release, signed in with Slack, connected Dropbox, Trello and Calendar, added an ATLAS note and card, and asked the agent in plain English 5 times (*"Prepare my Friday review for ATLAS"*). Then, from the numbered menu, ran 3 readiness checks and prepared 2 reviews, approved both, and both were saved and verified in Dropbox | All 5 plain-English requests failed with `401 expired_secret_key` (our model key had expired; 0 tool calls). Sign-in ended on a JSON page, and the Connect page returned `502` twice during the 1.2.0 deployment | [#163](https://github.com/Dayana20/sandbox/issues/163), [#164](https://github.com/Dayana20/sandbox/issues/164), [#165](https://github.com/Dayana20/sandbox/issues/165) |
| Faiz (Team 6), 22:15 to 22:25 UTC | Installed the CLI from the release on Linux and macOS, checked its SHA-256, tried every CLI command and every API path signed out | Before sign-in: the welcome screen said the agent was down, the sign-in hint named the dev sign-in, the home page was raw JSON, and `documentagent` was not on the macOS PATH | [#169](https://github.com/Dayana20/sandbox/issues/169) |

**Against the brief's metrics** (outside users, Dec 2 to 9, from the final run):

| Brief metric | Outside result | Pre-launch evaluation | Note |
| --- | --- | --- | --- |
| S1: prepare requests that end in an approved proposal | **2 of 2** proposals approved, saved and verified | 5/5 | Both from the numbered menu. Through the agent: 0 of 5 requests, all stopped by the expired model key before any tool ran |
| S2: readiness questions answered | **3 of 3** from the menu | 5/5 | 0 through the agent |
| S3: ambiguous requests where the agent asked | not measured | AMBIG 5/5, CLARIFY 5/5 | None of the 5 agent runs got far enough to ask |
| Guardrail: writes without approval | **0 of 2** | 0 of 35 | Nothing was saved until the reviewer approved |
| Came back for a second session | **0 of 1** | not measured | One session, no return |
| Tried but stopped before sign-in | **1 of 2** | not measured | The Team 6 tester ([#169](https://github.com/Dayana20/sandbox/issues/169)) |

The cost of the outside runs was $0 because the failed runs recorded no tokens, not because they were free.

**What it shows.** Two people are too few for a rate, but the problems agree: every one sat before or around the first
result (sign-in, setup, an expired key, install), none in the review itself. That fits section 3: getting to the first
result was the bottleneck. All four issues have a decision in
[FEEDBACK-RECEIVED.md](FEEDBACK-RECEIVED.md); the model key was replaced the same day, the sign-in page fix was
already in 1.2.0, and the fixes for #169 went live in 1.2.1 on Dec 15.
