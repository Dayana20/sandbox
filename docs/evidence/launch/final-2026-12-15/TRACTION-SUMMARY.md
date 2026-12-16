# Final Milestone 3 traction: summary (production, run Dec 15, 2026)

**Window:** Dec 2 to Dec 9, 2026 UTC (`since=2026-12-02`, `until=2026-12-10` exclusive). **Production:** `hw3-m2-1.2.0`,
commit `4c93749`, all containers healthy. **Scripts:** `traction.sql` / `traction_report.py` at `f871d1d`, unmodified,
in `BEGIN … ROLLBACK`: no persistent changes. **Team accounts excluded:** 5 of 6.

## Result

**One outside person used the product, on Dec 9 between 04:30 and 05:03 UTC.** This is the outside reviewer from #163 to
#165. No outside account was active during launch week itself (Dec 2 to 6), so the Dec 8 result for that window stands.

| Measure (outside users only) | Value |
| --- | --- |
| Active people | **1** |
| Funnel | 1 signed in, 1 connected all three providers, 1 asked the agent, 1 used the CLI menu, 1 got a proposal, 1 approved |
| Agent requests (plain English) | **5 started, 0 completed**: all failed on the expired model key (`model_error`, 0 tool calls) |
| S1 through the agent / S2 through the agent | 0 / 0 runs (no run reached a tool) |
| S3: agent asked instead of guessing | 0 of 5 runs (none got far enough to ask) |
| Workflows from the CLI menu | **5 completed**: 2 prepare a review, 3 readiness checks. 0 from the Slack bot |
| Proposals | **2, both approved, both saved and verified** in Dropbox; 0 rejected, 0 expired |
| Writes without approval | **0 of 2** |
| Came back (2+ sessions or 2+ days) | **0 of 1** (3 sign-ins in 25 minutes = 1 session) |
| Model usage | 5 runs, **0 input / 0 output tokens**, `gpt-6-luna`, prompt `2026-12-02.1`: **$0.00**; cost per successful run not computable |

Workflow completion: 5 of 5 menu workflows completed, 0 of 5 agent requests. Approval: 2 of 2 proposals approved and
verified.

## Compared with before

| | Dec 8 run | This run | PR #172 |
| --- | --- | --- | --- |
| Outside active people | 0 (Dec 2 to 6) | 1 (Dec 2 to 9) | 2 people, of whom the Team 6 tester (#169) never signed in |
| Outside agent runs | 0 | 5, all failed | "the request failed with 401" |
| Outside approvals | 0 | 2, both verified | one review described |
| Production accounts | 2, both team | 6, 5 team | header still says 2 |

Corrections for TRACTION.md and STATUS.md if the team updates them: the reviewer was active from 04:30 to 05:03 UTC, made
5 failed requests and approved 2 menu reviews; the header's account count is out of date; the model-key failure began
by **Dec 9, 04:39 UTC** at the latest (last successful run Dec 8, 15:30; first success after the fix Dec 9, 14:30).

## Limitations

- n = 1: an anecdote, not a rate. The window runs past launch week, into the reviewing-team assignment and two releases.
- Failed runs record no error code and no tokens; the 401 cause comes from issue #163, not from the query.
- S1 succeeded only through the CLI menu, not through the agent.
- Unfinished sign-ins (such as the Team 6 tester's, #169) leave no record and are not counted.
- Account ownership was classified by hand and confirmed by the team; "connected" is the current flag.

## Files

- `traction-raw.txt`: raw `traction.sql` output (pseudonyms only).
- `traction-tables.md`: the same, formatted by `traction_report.py`.
- `traction-notes.md`: how it was run, account classification, comparison, full limitations.

No user ids, Slack ids, tokens, credentials or personal information appear in these four files.
