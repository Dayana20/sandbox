# Load test: expected

Commit `cb35988`, 2026-12-01T21:25:35+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 5.0 ordinary API req/s, 6.0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 4391.3 | 600 | FAIL |
| Ordinary API p99 | < 1000 ms | 6299.6 | 600 | FAIL (only 600 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 600 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 17192.6 | 12 | FAIL (only 12 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 17192.6 | 12 | pass (only 12 samples; not reliable) |
| Correctly completed tasks | >= 95 % | 100.0 | 12 | pass (only 12 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 14 | pass |

## Counts

```
{
  "api_attempted": 600,
  "api_successful": 600,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 12,
  "tasks_accepted": 12,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 12,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 12,
  "isolation_failures": 0,
  "duplicate_checks": 2,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 4.98,
  "api_successful_rps": 4.98,
  "tasks_started_per_min": 5.98,
  "tasks_correct_per_min": 5.98
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 600,
    "p50": 98.2,
    "p95": 4391.3,
    "p99": 6299.6,
    "max": 7184.1
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 12,
    "p50": 1783.2,
    "p95": 17192.6,
    "p99": 17192.6,
    "max": 17192.6
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 612,
    "p50": 0.6,
    "p95": 84.8,
    "p99": 591.9,
    "max": 1199.2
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
