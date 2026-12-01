# Load test: expected

Commit `cb35988`, 2026-12-01T20:57:32+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 10.0 ordinary API req/s, 2.0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 205.4 | 1200 | pass |
| Ordinary API p99 | < 1000 ms | 610.2 | 1200 | pass |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 1200 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 1594.6 | 4 | pass (only 4 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 1594.6 | 4 | pass (only 4 samples; not reliable) |
| Correctly completed tasks | >= 95 % | 100.0 | 4 | pass (only 4 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 4 | pass |

## Counts

```
{
  "api_attempted": 1200,
  "api_successful": 1200,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 4,
  "tasks_accepted": 4,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 4,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 4,
  "isolation_failures": 0,
  "duplicate_checks": 0,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 10.01,
  "api_successful_rps": 10.01,
  "tasks_started_per_min": 2.0,
  "tasks_correct_per_min": 2.0
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 1200,
    "p50": 11.9,
    "p95": 205.4,
    "p99": 610.2,
    "max": 1116.6
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 4,
    "p50": 811.9,
    "p95": 1594.6,
    "p99": 1594.6,
    "max": 1594.6
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 1204,
    "p50": 0.3,
    "p95": 3.1,
    "p99": 13.1,
    "max": 111.3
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
