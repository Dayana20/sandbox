# Status: Project Review Agent

Public status for launch week (Dec 2–6, 2026). Updated by the team; the measured values come from the files linked in each row, not from memory. Definitions: [OBSERVABILITY.md, section 8](OBSERVABILITY.md#8-slis-slos-and-error-budget).

**Current status (Dec 2):** *pre-launch.* Launch decision: **ready with restrictions** ([LAUNCH-READINESS.md, section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107)). The integrated release is not yet live on the production VM; the launch opens after it is deployed and the smoke test passes. Values before launch come from local tests, the disposable VM and the real-model evaluations.

## Objectives and observed values

| Level 5 objective | Target | Observed before launch (Nov 30 to Dec 2) | Observed in launch week | Met? |
| --- | --- | --- | --- | --- |
| Availability of the API and the agent | ≥ 99 % of scheduled probes | not measured locally | *pending* | *pending* |
| Unexpected API failures | < 1 % | 0 of 4,500 ([load test](evidence/observability/load-expected-74bd2ba-20261130T193712Z.md)) | *pending* | *pending* |
| Ordinary API latency | p95 < 500 ms | 12.3 ms (n = 4,500) | *pending* | *pending* |
| Agent task completion | p95 < 60 s | 0.73 s with the scripted model (n = 30); real model `gpt-6-luna`: 20.6 s on Dec 1 and 4.1 s on Dec 2 (n = 35 each; [evals](evals/README.md#re-evaluation-after-pr-111-dec-2-2026)) | *pending* | *pending* |
| Correct task completion | ≥ 95 % | 30 / 30 (scripted model); 35 / 35 with the real model on Dec 2, checked on provider and API state | *pending* | *pending* |
| Unapproved writes and cross-user reads | 0 | 0 in 33 checks | *pending* | *pending* |
| Alert reaches the team and clears | delivered and confirmed | drill: fired 21:23:22, confirmed, cleared 21:24:52 ([postmortem](postmortems/2026-11-30-agent-outage-drill.md)) | *pending* | *pending* |

How launch-week values are collected: `python -m scripts.observability.status --window 0 --markdown docs/evidence/observability/status-<date>.md` on the VM once a day, and the alert checker's `alerts.jsonl` for availability and incidents.

## Incidents

| Date | What users saw | Duration | Cause | Postmortem |
| --- | --- | --- | --- | --- |
| Nov 30 (planned drill) | Agent unavailable (simulated, local) | about 2 min | deliberate stop | [link](postmortems/2026-11-30-agent-outage-drill.md) |

*Launch-week incidents are added here as they happen.*

## Did we meet the objectives, and what would we change

*Written at the end of launch week from the table above.*
