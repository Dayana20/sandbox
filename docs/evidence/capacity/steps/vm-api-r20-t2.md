# Load test: expected

Commit `cb35988`, 2026-12-01T20:59:55+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 20.0 ordinary API req/s, 2.0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 2001.4 | 2400 | FAIL |
| Ordinary API p99 | < 1000 ms | 3105.8 | 2400 | FAIL |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 2400 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 3704.0 | 4 | pass (only 4 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 3704.0 | 4 | pass (only 4 samples; not reliable) |
| Correctly completed tasks | >= 95 % | 100.0 | 4 | pass (only 4 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 4 | pass |

## Counts

```
{
  "api_attempted": 2400,
  "api_successful": 2400,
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
  "api_offered_rps": 20.0,
  "api_successful_rps": 20.0,
  "tasks_started_per_min": 2.0,
  "tasks_correct_per_min": 2.0
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 2400,
    "p50": 115.5,
    "p95": 2001.4,
    "p99": 3105.8,
    "max": 5004.7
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
    "p50": 2408.4,
    "p95": 3704.0,
    "p99": 3704.0,
    "max": 3704.0
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 2404,
    "p50": 12.3,
    "p95": 66.8,
    "p99": 126.6,
    "max": 259.6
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
