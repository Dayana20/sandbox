# Load test: expected

Commit `2b1b7c7`, 2026-12-01T20:54:41+00:00, disposable OCI VM dsa-m2-lab (SSH tunnel from the operator's laptop). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 900 s, 5.0 ordinary API req/s, 2 agent tasks/min, 10 users. Ran 900 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 211.7 | 4500 | pass |
| Ordinary API p99 | < 1000 ms | 391.2 | 4500 | pass |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 4500 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 1689.8 | 30 | pass |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 1689.8 | 30 | pass |
| Correctly completed tasks | >= 95 % | 100.0 | 30 | pass |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 40 | pass |

## Counts

```
{
  "api_attempted": 4500,
  "api_successful": 4500,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 30,
  "tasks_accepted": 30,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 30,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 30,
  "isolation_failures": 0,
  "duplicate_checks": 10,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 5.0,
  "api_successful_rps": 5.0,
  "tasks_started_per_min": 2.0,
  "tasks_correct_per_min": 2.0
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 4500,
    "p50": 96.1,
    "p95": 211.7,
    "p99": 391.2,
    "max": 2216.9
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 30,
    "p50": 912.5,
    "p95": 1689.8,
    "p99": 2726.7,
    "max": 2726.7
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 4530,
    "p50": 0.4,
    "p95": 0.7,
    "p99": 1.1,
    "max": 45.3
  }
}
```

## Resources

```
{
  "peak_memory_mib": null,
  "max_cpu_pct": null,
  "samples": 0
}
```

## Limitations

- Environment: disposable OCI VM dsa-m2-lab (SSH tunnel from the operator's laptop). Providers and the model are controlled, so this does not measure Dropbox, Google or Trello latency or real-model latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
