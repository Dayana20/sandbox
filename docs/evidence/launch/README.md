# Launch-week evidence

- `traction-raw.txt`: the output of `scripts/observability/traction.sql` on the production database (pseudonyms only).
- `traction-tables.md`: the same numbers as tables, from `scripts/observability/traction_report.py`.
- `traction-notes.md`: how the query was run on Dec 8 (window, exclusions, checks) and its limitations.
- `final-2026-12-15/`: the final run of the same, unmodified query on the production database on Dec 15, for Dec 2
  to 9 (team accounts excluded): raw output, tables, notes on how it was run and a one-page summary. It adds the
  first outside user (Dec 9); the Dec 2 to 6 numbers above are unchanged.
- `internal-sensitivity/`: the same query with the team's accounts included, for the window and through Dec 8. These are
  internal test runs, not users; P1 and P2 are team accounts.
- `smoke-test-2026-12-07.md`, `monitoring-2026-12-07.md`: the production smoke test and the monitoring check.
- `s1-prepare-review-2026-12-07.mp4` and `.gif`: the recording of the key scenario used in the launch post.

The output of `scripts/observability/traction-team-ids.sql`, which lists accounts with their Slack ids so the team can
exclude its own, holds real identifiers: read it on the VM and never commit or share it. The query itself is committed.
