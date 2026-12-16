# Load test: expected

Commit `74bd2ba`, 2026-11-30T19:37:12+00:00, local. Providers: fake (fake_stack.py). Model: scripted (fake_stack.py).

Planned: 900 s, 5.0 ordinary API req/s, 2 agent tasks/min, 10 users. Ran 900 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 12.3 | 4500 | pass |
| Ordinary API p99 | < 1000 ms | 14.0 | 4500 | pass |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 4500 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 733.3 | 30 | pass |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 733.3 | 30 | pass |
| Correctly completed tasks | >= 95 % | 100.0 | 30 | pass |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 33 | pass |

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
  "duplicate_checks": 3,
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
    "p50": 8.9,
    "p95": 12.3,
    "p99": 14.0,
    "max": 68.2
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
    "p50": 716.0,
    "p95": 733.3,
    "p99": 750.5,
    "max": 750.5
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
    "p50": 5.2,
    "p95": 5.4,
    "p99": 5.6,
    "max": 12.5
  }
}
```

## Resources

```
{
  "peak_memory_mib": 120.0,
  "max_cpu_pct": 15.0,
  "samples": 890
}
```

## Limitations

- Local machine and controlled providers: this does not measure the OCI VM or Dropbox, Google or Trello latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
