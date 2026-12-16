# Traction query run: notes for the final report (production, 2026-12-15)

Run on the production database on Dec 15, 2026 (about 01:00 UTC) with `scripts/observability/traction.sql` and
`traction_report.py` from `hw3-milestone2` at `f871d1d` (PR #172 merged), unmodified. Window: **2026-12-02 to 2026-12-09
UTC** (`since=2026-12-02`, `until=2026-12-10` exclusive). Session time zone set to UTC (`SET LOCAL timezone = 'UTC'`;
the database default is also UTC).

## How it was run

- **Production identity before the run:** release `hw3-m2-1.2.0`, commit `4c93749` (PR #159), image
  `ghcr.io/dayana20/sandbox@sha256:eac0aa62…7d2`, recorded as deployed on Dec 9, 14:26 UTC. All four containers
  (api, agent, slack, db) up and healthy; API and agent `/health` return `200 {"status":"ok"}` on the VM, and the
  public `/health` returns `200` through Nginx. Schema revision `0011`.
- **Scripts:** the committed `traction.sql` and `traction-team-ids.sql` at `f871d1d` are byte-identical to the copies in
  the production checkout (same MD5); the SQL was streamed over SSH from the local `git show HEAD:` copy into
  `psql` in the database container. Nothing was copied into the production checkout, and nothing was restarted or
  reconfigured.
- **No persistent changes:** the script ran inside `BEGIN … ROLLBACK` as the schema owner: SELECT statements and
  session-scoped temporary views only. A new session afterwards found none of the views. All account and cross-check
  queries ran in `BEGIN READ ONLY … ROLLBACK`.
- **Exit status 0**, nothing on stderr.

## Accounts: 6 in production, 5 team accounts excluded, 1 outside user

| Account (by creation, UTC) | Classification | Basis |
| --- | --- | --- |
| Dec 3, 22:35 | team | Confirmed in the Dec 8 run (production deployment and provider-connection account) |
| Dec 8, 01:27 | team | Confirmed in the Dec 8 run (Dec 7 EST smoke test) |
| Dec 9, 04:30 | **outside user** | The outside reviewer of #163 to #165: 5 plain-English requests failed on the expired model key, then reviews prepared from the numbered CLI menu and approved. Confirmed by the team on Dec 15 |
| Dec 9, 05:38 | team | Shini, reproducing #163. Confirmed on Dec 15 |
| Dec 9, 14:12 | team | Dec 9 team testing around the model-key replacement. Confirmed on Dec 15 |
| Dec 9, 22:10 | team | Dec 9 team test (sign-in and three connections, nothing else). Confirmed on Dec 15 |

Ownership was checked by hand on the VM from each account's activity pattern and confirmed by the team. Ids are not
recorded here. No account was left unclassified. The Team 6 tester (#169) has no production account, which agrees with
TRACTION.md section 9 ("before sign-in").

## Result

**One outside person used the product in the window, on Dec 9 (04:30 to 05:03 UTC).** An independent count against the
tables gives the same result: 1 account outside the team, with 3 sign-ins, 5 agent runs, 5 workflows, 2 proposals and 2
approvals, and no activity after Dec 9, 04:55 UTC (last sign-in) / 05:03 UTC (last action).

| Measure | Outside users, Dec 2 to 9 |
| --- | --- |
| Active people | 1 (signed in, all three providers connected, asked the agent, used direct workflows, got a proposal, approved) |
| Agent runs (plain English) | 5 started, **0 completed**: all 5 `failed`, `stop_reason = model_error`, 0 tool calls, 0 tokens |
| S1 through the agent | 0 runs (the failed runs never reached a tool) |
| S2 through the agent | 0 runs |
| S3 (asked instead of guessing) | 0 of 5 runs (no run got far enough to ask) |
| Direct workflows (CLI menu) | 5 completed: 2 `prepare_project_review`, 3 `review_readiness`. None from the Slack bot |
| Proposals | 2, **2 approved, 2 saved and verified**, 0 rejected, 0 expired, 0 write not confirmed |
| Guardrail: writes without approval | 0 of 2 proposals |
| Sessions / came back | 1 session (3 sign-ins within 25 minutes); 0 of 1 came back (no second session, no second day) |
| Model usage | 5 runs, 0 input / 0 output tokens, `gpt-6-luna`, prompt `2026-12-02.1`: **$0.00** |

For context only (team accounts, not users): in the same window the five team accounts made 25 agent runs (150,598
input / 3,442 output tokens) and 11 proposals.

## Compared with the Dec 8 run and PR #172

| | Dec 8 run (committed evidence) | This run | PR #172 (TRACTION.md section 9) |
| --- | --- | --- | --- |
| Window | Dec 2 to 6 | Dec 2 to 9 | Dec 9, from issues, no query |
| Accounts in production | 2 (both team) | 6 (5 team, 1 outside) | "two accounts, both the team's" (header, still the Dec 8 figure) |
| External active people | 0 | 1 | 2 people: the reviewer, and the Team 6 tester (#169, no sign-in) |
| External agent runs | 0 | 5, all failed (model error) | "the plain-English request failed with 401 expired_secret_key" |
| External proposals / approvals | 0 / 0 | 2 / 2, both verified | "prepared a review from the numbered menu, approved it" (one) |
| External model tokens | 0 | 0 | not stated |
| Came back | 0 of 0 | 0 of 1 | not stated |

What changes in the report:

1. **The launch-week result (Dec 2 to 6) is unchanged:** no outside account was active before Dec 9, so the Dec 8 tables
   for that window still hold.
2. **Section 9 is now backed by the database** for the reviewer, with two corrections: the reviewer was active from
   **04:30 to 05:03 UTC** (not "about 05:00"), made **5** failed agent requests (not one), and prepared and approved
   **2** reviews from the menu, both saved and verified (PR #172 describes one), plus 3 readiness checks from the menu.
3. **The Team 6 tester (#169) is not in the database.** They stopped before sign-in, as PR #172 says, so they are not an "active person" in the
   query's sense. "Two outside users" in section 9 means two people who tried the product, of whom one signed in.
4. **The TRACTION.md header** ("Production has two accounts, both the team's") is out of date: there are now six, five
   of them the team's.
5. **STATUS.md, Dec 9 incident:** the database narrows the start of the model-key failure. The last successful agent run
   before it was Dec 8, 15:30 UTC; the first `model_error` was **Dec 9, 04:39 UTC** (the outside reviewer's first
   request), the last 14:13 UTC, 8 runs in all (5 by the reviewer, 3 by team accounts). The first successful run
   afterwards was 14:30 UTC. STATUS.md gives "between Dec 8, 21:23 and Dec 9, 05:15 UTC (first report)".

## Limitations

1. **n = 1.** One outside person is an anecdote, not a rate. No percentage in the report should be read as a conversion
   or success rate for users in general.
2. **The window is longer than launch week.** `until=2026-12-10` adds Dec 7 to 9, after the 1.1.0 (Slack bot) and 1.2.0
   (onboarding pages) releases and after the reviewing teams were assigned. The outside activity comes from that
   assignment, not from the launch post.
3. **The failed runs carry no error code.** The 5 runs stopped with `stop_reason = model_error`, 0 tool calls and an
   empty trace, so "Why agent runs ended" shows `(none: failed)`: `traction.sql` reads error codes from the trace only. The
   cause (`401 expired_secret_key`) comes from issue #163 and the Dec 9 incident record, not from this query.
4. **Model cost is $0 because nothing was recorded, not because the runs were free.** Runs that fail at the provider's
   authentication record 0 tokens. The cost per successful outside run cannot be computed (0 successful runs).
5. **S1 finished outside the agent.** The S1 agent section shows 0 runs; the 2 approved and verified proposals came from
   the CLI menu. The "S1 proposals and decisions" table counts proposals from any source.
6. **Sessions merge close sign-ins.** The reviewer's 3 sign-ins (04:30, 04:38, 04:55) fall within 30 minutes of other
   actions, so they form one session. Re-signing in after the 1.2.0 deployment (04:57 UTC) is not "coming back".
7. **Unfinished sign-ins are not counted.** Attempts that never created an account (the Team 6 tester's, for example) leave no user
   record and are not in any table. They were not recounted for Dec 7 to 9 in this run.
8. **Account ownership is a judgement.** The Dec 9 accounts were classified from activity patterns and the team's
   confirmation, not from a recorded mapping. If the 04:30 account were a team account, every external count would be 0.
9. **"Connected" is the current database flag**, not the state during the window (`_now` columns).
10. **Activity after the window is excluded.** Team accounts were active up to Dec 14; the outside account has nothing
    after Dec 9, 05:03 UTC, so a later `until` would add only team activity.
