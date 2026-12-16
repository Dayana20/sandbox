# Load test: overload

Commit `cb35988`, 2026-12-01T21:43:09+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 5.0 ordinary API req/s, 0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 610.5 | 600 | FAIL |
| Ordinary API p99 | < 1000 ms | 1306.4 | 600 | FAIL (only 600 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 600 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 11786.0 | 25 | FAIL |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 11786.0 | 25 | pass |
| Correctly completed tasks (accepted only; overload) | >= 95 % | 100.0 | 25 | pass |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 25 | pass |

## Counts

```
{
  "api_attempted": 600,
  "api_successful": 600,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 289,
  "tasks_accepted": 25,
  "tasks_rejected_overloaded": 264,
  "tasks_completed_correctly": 25,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 25,
  "isolation_failures": 0,
  "duplicate_checks": 0,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 5.01,
  "api_successful_rps": 5.01,
  "tasks_started_per_min": 12.52,
  "tasks_correct_per_min": 12.52
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 600,
    "p50": 13.5,
    "p95": 610.5,
    "p99": 1306.4,
    "max": 1916.6
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 25,
    "p50": 3319.3,
    "p95": 11786.0,
    "p99": 11816.6,
    "max": 11816.6
  },
  "agent_rejection_ms": {
    "n": 264,
    "p50": 893.2,
    "p95": 10490.9,
    "p99": 10589.8,
    "max": 10601.7
  },
  "schedule_lag_ms": {
    "n": 889,
    "p50": 0.4,
    "p95": 87.3,
    "p99": 197.9,
    "max": 897.8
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

## Scenario result

```
{
  "waves": 6,
  "concurrent_per_wave": 48,
  "recovered_after_seconds": 1.51
}
```

## Task failures

```
{
  "run not accepted (429)": 264
}
```

## Limitations

- Environment: disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers and the model are controlled, so this does not measure Dropbox, Google or Trello latency or real-model latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
