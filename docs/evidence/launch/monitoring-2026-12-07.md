# Monitoring and alerting on production (Dec 7, 2026)

Checked by Annie on the production VM over SSH (read-only commands, no container access), about 9:30 PM EST, during
launch week. Release `hw3-m2-1.1.0`.

| Check | Command (on the VM) | Expected | Observed |
| --- | --- | --- | --- |
| The API serves metrics | `curl -s 127.0.0.1:8000/metrics \| grep -c ^docstore_` | More than 0 | 605 lines |
| The agent serves metrics | `curl -s 127.0.0.1:8001/metrics \| grep -c ^docstore_` | More than 0 | 133 lines |
| The metrics name the running release | `curl -s 127.0.0.1:8000/metrics \| grep docstore_build_info` | The released commit | `docstore_build_info{service="api",release="b24857a576ca34a9d3a0250cd3976082776e9b8b"} 1`: the merge of #146, the `hw3-m2-1.1.0` commit |
| The alert checker runs | `ps -eo pid,etime,args \| grep "[o]bservability.alerts"` | One process | `python3 -m scripts.observability.alerts --evidence /home/ubuntu/.docstore/alerts.jsonl`, running for 4 days 19 hours (since about Dec 3) |

**Result:** metrics, the release label and the alert checker are live on the deployed release for all of launch week.

**Not shown here:**

- **An alert firing on production.** The drill ([postmortem](../../postmortems/2026-11-30-agent-outage-drill.md)) is
  repeated on the lab VM, not on production, so classmates using the product are not interrupted.
- **What fired during launch week.** The checker's record (`alerts.jsonl`) is in the deploy user's home folder; its
  summary goes into [STATUS.md](../../STATUS.md).
