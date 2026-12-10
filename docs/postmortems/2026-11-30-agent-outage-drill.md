# Postmortem: agent outage drill, Nov 30, 2026

**Type:** planned exercise (alert drill), blameless. **Author:** Annie. **Reviewed by:** Shini Agarwal. **Status:** follow-ups reviewed Dec 2; three done, three open with owners and dates.

This was a deliberate failure, injected to check that the team learns about an outage from an alert rather than from users, and to find what in the alerting and runbook needs fixing before launch. Nothing here assigns blame; the point is the follow-ups.

## Summary

The agent service was stopped on the local fake stack. The `agent_unavailable` alert reached the team Slack channel 20–30 seconds later, with the owner and the runbook section. Shini confirmed receipt. The agent was restarted and the alert cleared at the next check. The exercise found four things to improve, none of them blocking.

## User impact (simulated)

For about two minutes, a user could not ask the agent anything: a run request would have failed to connect. The execution API kept working, so the CLI's direct workflow commands and approvals were unaffected. No data was at risk: the agent holds no credentials and cannot write, and runs are stored in the database, so nothing in progress would have been lost beyond the request that was being answered.

## Timeline (UTC)

| Time | Event |
| --- | --- |
| 21:22:52–21:23:02 | Agent stopped (Ctrl+C) on the local fake stack, commit `85044ad` |
| 21:23:22 | Third failed health check (10 s apart); `agent_unavailable` fired and was delivered to Slack (status 200) |
| about 21:24:50 | Agent restarted |
| 21:24:52 | First healthy check; alert cleared and delivered |
| 21:32 | Shini replied in the channel: "Received, checked the runbook" |

Evidence: [alert-drill.jsonl](../evidence/observability/alert-drill.jsonl), [alert-drill.png](../evidence/observability/alert-drill.png), [drill record](../runbooks/observability.md#drill-record-nov-30-2026).

## What went well

- Detection matched the rule: three failed checks, no false alarm, one message, not a stream.
- The message carried the owner and the first step, so the responder knew where to look without asking.
- Recovery cleared the alert at the next check; missing data was not mistaken for recovery.

## Contributing factors and what we found

| Finding | Why it matters |
| --- | --- |
| The message said "(30 s apart)" although this run checked every 10 s | A responder could misjudge how long the service had been down |
| The release showed `dev` because `RELEASE` was not set | In production the responder must know which deployment failed to decide on a rollback |
| Acknowledgement came about 9 minutes after the alert | Fine for a drill; during launch week an outage of that length would affect users who are actively trying the product |
| The NYU Slack workspace was at its app limit, so the alert app needed a workaround, and it shows as "Demo App" | If the app is removed, alerts stop silently; the name does not say what it is |

## Follow-up actions

| Action | Owner | Due | Status |
| --- | --- | --- | --- |
| State the real check interval in the alert message | Annie | Nov 30 | **done** (`scripts/observability/alerts.py`) |
| Set `RELEASE` to the commit in the deploy, so alerts and `/metrics` name it | Yashwanth | Dec 1 | **done**: the release tool passes the release as `DOCSTORE_RELEASE` (`scripts/deploy_release.py`), which `compose.production.yaml` sets as `RELEASE` on both containers |
| Run the checker on the VM with its own webhook, at 30 s, and repeat this drill against the deployed agent | Yashwanth, Annie | Dec 3 (moved from Dec 1: the integrated release was not yet deployed on Dec 2) | **checker done**: running on production since about Dec 3 ([check, Dec 7](../evidence/launch/monitoring-2026-12-07.md)). Drill against a deployed agent: open, on the lab VM before its teardown |
| Agree an on-call rotation for launch week (who watches the channel when) and a 15-minute acknowledgement target | Team | Dec 3 | open |
| Note in the runbook what to do if alerts stop arriving | Annie | Dec 2 | **done**: [If the operations view or alerts are down](../runbooks/observability.md#if-the-operations-view-or-alerts-are-down) |
| Rename the alert app to `docstore-alerts` | Annie | Dec 3 | open |
