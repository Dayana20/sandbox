# Load test: overload

Commit `74bd2ba`, 2026-11-30T19:40:13+00:00, local. Providers: fake (fake_stack.py). Model: scripted (fake_stack.py).

Planned: 60 s, 5.0 ordinary API req/s, 0 agent tasks/min, 10 users. Ran 60 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 12.5 | 300 | pass |
| Ordinary API p99 | < 1000 ms | 14.1 | 300 | pass (only 300 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 300 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 752.4 | 13 | pass (only 13 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 752.4 | 13 | pass (only 13 samples; not reliable) |
| Correctly completed tasks (accepted only; overload) | >= 95 % | 100.0 | 13 | pass (only 13 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 13 | pass |

## Counts

```
{
  "api_attempted": 300,
  "api_successful": 300,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 37,
  "tasks_accepted": 13,
  "tasks_rejected_overloaded": 24,
  "tasks_completed_correctly": 13,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 13,
  "isolation_failures": 0,
  "duplicate_checks": 0,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 5.02,
  "api_successful_rps": 5.02,
  "tasks_started_per_min": 13.04,
  "tasks_correct_per_min": 13.04
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 300,
    "p50": 8.6,
    "p95": 12.5,
    "p99": 14.1,
    "max": 42.8
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 13,
    "p50": 715.1,
    "p95": 752.4,
    "p99": 752.4,
    "max": 752.4
  },
  "agent_rejection_ms": {
    "n": 24,
    "p50": 7.6,
    "p95": 16.8,
    "p99": 16.8,
    "max": 16.8
  },
  "schedule_lag_ms": {
    "n": 337,
    "p50": 4.2,
    "p95": 5.3,
    "p99": 5.5,
    "max": 5.5
  }
}
```

## Resources

```
{
  "peak_memory_mib": 90.8,
  "max_cpu_pct": 15.3,
  "samples": 60
}
```

## Scenario result

```
{
  "waves": 3,
  "concurrent_per_wave": 12,
  "recovered_after_seconds": 0.72
}
```

## Task failures

```
{
  "run not accepted (429)": 24
}
```

## Limitations

- Local machine and controlled providers: this does not measure the OCI VM or Dropbox, Google or Trello latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
