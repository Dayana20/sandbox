# Load test: baseline

Commit `74bd2ba`, 2026-11-30T19:19:35+00:00, local. Providers: fake (fake_stack.py). Model: scripted (fake_stack.py).

Planned: 60 s, 1.0 ordinary API req/s, 2 agent tasks/min, 1 users. Ran 59 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 12.6 | 60 | pass (only 60 samples; not reliable) |
| Ordinary API p99 | < 1000 ms | 13.1 | 60 | pass (only 60 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 60 | pass (only 60 samples; not reliable) |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 720.1 | 2 | pass (only 2 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 720.1 | 2 | pass (only 2 samples; not reliable) |
| Correctly completed tasks | >= 95 % | 100.0 | 2 | pass (only 2 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 2 | pass |

## Counts

```
{
  "api_attempted": 60,
  "api_successful": 60,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 2,
  "tasks_accepted": 2,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 2,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 2,
  "isolation_failures": 0,
  "duplicate_checks": 0,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 1.02,
  "api_successful_rps": 1.02,
  "tasks_started_per_min": 2.03,
  "tasks_correct_per_min": 2.03
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 60,
    "p50": 9.8,
    "p95": 12.6,
    "p99": 13.1,
    "max": 13.1
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 2,
    "p50": 712.1,
    "p95": 720.1,
    "p99": 720.1,
    "max": 720.1
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 62,
    "p50": 5.2,
    "p95": 5.6,
    "p99": 6.6,
    "max": 6.6
  }
}
```

## Resources

```
{
  "peak_memory_mib": 89.1,
  "max_cpu_pct": 5.2,
  "samples": 60
}
```

## Limitations

- Local machine and controlled providers: this does not measure the OCI VM or Dropbox, Google or Trello latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
