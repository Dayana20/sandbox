# Operations view, 2026-11-30T19:40:15+00:00 (since each process started)

## Overview
```
api      /health        UP
agent    /health        UP
agent    /health/ready  UP
api      release        dev   up -40 min
agent    release        dev   up -40 min
```

## API
| Kind | Requests | Per second | 5xx | 5xx rate | p50 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ordinary | 7724 | - | 0 | 0.0 % | 4 ms | 9 ms | 10 ms |
| provider | 129 | - | 0 | 0.0 % | 77 ms | 129 ms | 226 ms |
| health | 18 | - | 0 | 0.0 % | 3 ms | 5 ms | 9 ms |

In flight now: 1. Approvals that save: on.
Percentiles are estimated from histogram buckets; small samples make p99 unreliable.

## Agent
Tasks started: 75 (plus 0 follow-up answers; 7 retries returned an existing run and were not counted).

| Outcome | Count | p50 | p95 |
| --- | --- | --- | --- |
| completed | 75 | 750 ms | 975 ms |
| awaiting_approval | 0 | - | - |
| awaiting_clarification | 0 | - | - |
| failed | 0 | - | - |
| stopped | 0 | - | - |

Failed or stopped: 0.0 % of finished runs. This is live outcome, not correctness; correctness comes from the evaluations below.

**Workload and controls**
Active runs 0 of 4. No queue: requests over the limit get 429 (48 refused). Agent: on (1 refused while paused).

**Model**
Model scripted-load-model: 150 calls, 0 failed (0.0 %), p95 488 ms. Tokens in/out 172500/7500. Estimated cost $0.2100.

**Tools**
| Tool | ok | error | rejected | p95 |
| --- | --- | --- | --- | --- |
| review_readiness | 75 | 0 | 0 | 194 ms |

## External providers (calls made by workflows, measured in the API)
| Provider | Operation | ok | error | unknown | p95 |
| --- | --- | --- | --- | --- | --- |
| calendar | read | 129 | 0 | 0 | 5 ms |
| issues | read | 129 | 0 | 0 | 5 ms |
| storage | read | 129 | 0 | 0 | 98 ms |

## Runtime
- api: memory 120 MiB, CPU 49.8 s since start (one process, measured by itself)
- agent: memory 63 MiB, CPU 3.7 s since start (one process, measured by itself)
- PostgreSQL, Nginx and host disk are not in this view; see the runbook for the commands.

## Correctness from evaluations (not live)
No evaluation results yet (docs/evals/README.md).
