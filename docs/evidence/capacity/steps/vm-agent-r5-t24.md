# Load test: expected

Commit `cb35988`, 2026-12-01T21:12:18+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 5.0 ordinary API req/s, 24.0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 219.9 | 600 | pass |
| Ordinary API p99 | < 1000 ms | 397.1 | 600 | pass (only 600 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 600 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 1914.7 | 48 | pass |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 1914.7 | 48 | pass |
| Correctly completed tasks | >= 95 % | 100.0 | 48 | pass |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 58 | pass |

## Counts

```
{
  "api_attempted": 600,
  "api_successful": 600,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 48,
  "tasks_accepted": 48,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 48,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 48,
  "isolation_failures": 0,
  "duplicate_checks": 10,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 5.01,
  "api_successful_rps": 5.01,
  "tasks_started_per_min": 24.04,
  "tasks_correct_per_min": 24.04
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 600,
    "p50": 84.7,
    "p95": 219.9,
    "p99": 397.1,
    "max": 569.4
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 48,
    "p50": 1204.1,
    "p95": 1914.7,
    "p99": 2903.3,
    "max": 2903.3
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 648,
    "p50": 0.3,
    "p95": 4.8,
    "p99": 86.3,
    "max": 103.1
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

- Environment: disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers and the model are controlled, so this does not measure Dropbox, Google or Trello latency or real-model latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
