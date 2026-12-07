# Launch-week evidence

- `traction-raw.txt`: the output of `scripts/observability/traction.sql` on the production database (pseudonyms only).
- `traction-tables.md`: the same numbers as tables, from `scripts/observability/traction_report.py`.
- The recording of the key scenario used in the launch post.

The output of `scripts/observability/traction-team-ids.sql`, which lists accounts with their Slack ids so the team can
exclude its own, holds real identifiers: read it on the VM and never commit or share it. The query itself is committed.
