# Traction query run: notes for the report (production, 2026-12-08)

Run on the production database (schema `0011`, session time zone UTC) with `scripts/observability/traction.sql` and
`traction_report.py` from PR #148 at `333d901`, unmodified. Window from the PR: **2026-12-02 to 2026-12-06 UTC**
(`since=2026-12-02`, `until=2026-12-07` exclusive). The script ran inside `BEGIN … ROLLBACK` as the schema owner: SELECT
statements and session-scoped temporary views only; no view, row or setting was left behind.

## Team accounts excluded: 2

Production has two accounts in total, both classified as team accounts and excluded. One was created on the production
launch day and used for the deployment's provider-connection steps. The other was created on Dec 8 for the Dec 7 (EST)
smoke test, which is outside the window. The other three team members have no production account. No account was
left unclassified.

## Result

**No external users in the window.** The window has 0 classmate or staff sign-ins, provider connections, agent runs,
workflows, proposals or decisions. An independent count against the tables gives the same: 0 accounts outside the team, 0
rows by non-team accounts in sessions, connections, agent runs, workflows and approvals.

Every row of activity in the window is internal test activity by one team account (Dec 3 and 4): 3 sessions, 2 agent runs
(16,723 input / 555 output tokens, `gpt-6-luna`, prompt `2026-12-02.1`), 2 workflows, 1 review proposal approved and
verified. See `internal-sensitivity/` (pseudonyms only; P1 and P2 are team accounts, not users).

## Limitations

1. **Zeros mean "nobody outside the team", not "the product failed".** The launch was restricted: sign-in is limited to one
   Slack workspace, and everything else sits behind the gateway login. The rates in TRACTION.md section 2 have a
   denominator of 0 and cannot be computed.
2. **Sign-in attempts that never completed are not counted.** In the window there were 18 Slack sign-in starts; 4 completed
   (the team account's sessions) and 14 did not. An unfinished attempt leaves no user record, so it cannot be attributed.
   All 14 fall in the hours of the production deployment and the team's own sign-in and connection steps (Dec 3 05:00 to
   06:00, Dec 3 22:00 to Dec 4 03:00 UTC), so they are most likely deployment checks and team testing, not abandoned
   external users. Without logs that link them to a person, this is an inference.
3. **"Connected" is the database flag, not a live credential.** `providers_connected` and the funnel's connection columns
   count `status = 'connected'`. Trello grants expire after one day, so a Trello connection can count as connected after
   it has stopped working: the team account's Trello grant from Dec 4 has expired, yet it still counts as connected.
4. **Activity after the window is excluded.** The Dec 7 (EST) smoke test was recorded on Dec 8 UTC and falls outside
   `until=2026-12-07`, as does the 1.1.0 release with the Slack bot (deployed Dec 7 to 8 UTC). Moving the window would
   only add team activity.
5. **Report formatting: invented zero rows.** For a section with columns but no rows, `traction_report.py` adds a row of
   zeros. That reads correctly for counts, but in "Where people stopped", "Why agent runs ended", "Direct workflows",
   "Per day" and "Per person" it shows a step, scenario, day and person called `0` that do not exist. Those five tables
   are empty. A better output would be "(no rows)" with the header kept; the test
   `test_an_empty_section_still_shows_its_columns` would need to change with it.
6. **Small details in the SQL** (no effect on this run): workflows started by the Slack bot (idempotency key `slack:…`)
   would be counted under "Direct workflows from the CLI menu"; connection rows are counted at their current status, not
   their status during the window.
