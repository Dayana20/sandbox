# Operations view, 2026-12-01T00:12:29+00:00 (since each process started)

## Overview
```
api      /health        UP
agent    /health        UP
agent    /health/ready  UP
api      release        dev   up 3 min
agent    release        dev   up 2 min
```

## API
| Kind | Requests | Per second | 5xx | 5xx rate | p50 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ordinary | 168 | - | 0 | 0.0 % | 4 ms | 9 ms | 10 ms |
| provider | 14 | - | 0 | 0.0 % | 75 ms | 98 ms | 100 ms |
| health | 3 | - | 0 | 0.0 % | 4 ms | 9 ms | 10 ms |

In flight now: 1. Approvals that save: on.
Percentiles are estimated from histogram buckets; small samples make p99 unreliable.

## Agent
Tasks started: 12 (plus 0 follow-up answers; 0 retries returned an existing run and were not counted).

| Outcome | Count | p50 | p95 |
| --- | --- | --- | --- |
| completed | 12 | 750 ms | 975 ms |
| awaiting_approval | 0 | - | - |
| awaiting_clarification | 0 | - | - |
| failed | 0 | - | - |
| stopped | 0 | - | - |
| cancelled | 0 | - | - |

Failed or stopped: 0.0 % of finished runs. This is live outcome, not correctness; correctness comes from the evaluations below.

**Workload and controls**
Active runs 0 of 4. No queue: requests over the limit get 429 (0 refused). Agent: on (0 refused while paused).

**Model**
Model scripted-load-model: 24 calls, 0 failed (0.0 %), p95 487 ms. Tokens in/out 27600/1200. Estimated cost unknown (no price configured).

**Tools**
| Tool | ok | error | rejected | p95 |
| --- | --- | --- | --- | --- |
| review_readiness | 12 | 0 | 0 | 98 ms |

## External providers (calls made by workflows, measured in the API)
| Provider | Operation | ok | error | unknown | p95 |
| --- | --- | --- | --- | --- | --- |
| calendar | read | 14 | 0 | 0 | 5 ms |
| issues | read | 14 | 0 | 0 | 5 ms |
| storage | read | 12 | 2 | 0 | 98 ms |

## Runtime
- api: memory 114 MiB, CPU 1.6 s since start (one process, measured by itself)
- agent: memory 66 MiB, CPU 0.5 s since start (one process, measured by itself)
- PostgreSQL, Nginx and host disk are not in this view; see the runbook for the commands.

## Correctness from evaluations (not live)
No evaluation results yet (docs/evals/README.md).
