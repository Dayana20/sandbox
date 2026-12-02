# Load test: overload

Commit `cb35988`, 2026-12-01T21:40:46+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 5.0 ordinary API req/s, 0 agent tasks/min, 10 users. Ran 120 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 347.6 | 600 | pass |
| Ordinary API p99 | < 1000 ms | 1415.9 | 600 | FAIL (only 600 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 600 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 6029.3 | 25 | FAIL |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 6029.3 | 25 | pass |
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
  "tasks_attempted": 73,
  "tasks_accepted": 25,
  "tasks_rejected_overloaded": 48,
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
    "p50": 14.0,
    "p95": 347.6,
    "p99": 1415.9,
    "max": 2210.0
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
    "p50": 2092.0,
    "p95": 6029.3,
    "p99": 6131.9,
    "max": 6131.9
  },
  "agent_rejection_ms": {
    "n": 48,
    "p50": 311.0,
    "p95": 2193.4,
    "p99": 2199.4,
    "max": 2199.4
  },
  "schedule_lag_ms": {
    "n": 673,
    "p50": 11.9,
    "p95": 25.8,
    "p99": 121.3,
    "max": 253.8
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
  "concurrent_per_wave": 12,
  "recovered_after_seconds": 1.82
}
```

## Task failures

```
{
  "run not accepted (429)": 48
}
```

## Limitations

- Environment: disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers and the model are controlled, so this does not measure Dropbox, Google or Trello latency or real-model latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
