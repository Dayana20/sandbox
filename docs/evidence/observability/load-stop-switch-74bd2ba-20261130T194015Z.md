# Load test: stop-switch

Commit `74bd2ba`, 2026-11-30T19:40:15+00:00, local. Providers: fake (fake_stack.py). Model: scripted (fake_stack.py).

Planned: 0 s, 0.0 ordinary API req/s, 0 agent tasks/min, 2 users. Ran 1 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | None | 0 | no data |
| Ordinary API p99 | < 1000 ms | None | 0 | no data |
| Unexpected API failures (5xx + no answer) | < 1 % | None | 0 | no data |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 713.5 | 1 | pass (only 1 samples; not reliable) |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 713.5 | 1 | pass (only 1 samples; not reliable) |
| Correctly completed tasks | >= 95 % | 100.0 | 1 | pass (only 1 samples; not reliable) |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 0 | 1 | pass |

## Counts

```
{
  "api_attempted": 0,
  "api_successful": 0,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 1,
  "tasks_accepted": 1,
  "tasks_rejected_overloaded": 0,
  "tasks_completed_correctly": 1,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 1,
  "isolation_failures": 0,
  "duplicate_checks": 0,
  "duplicate_failures": 0
}
```

## Throughput

```
{
  "api_offered_rps": 0.0,
  "api_successful_rps": 0.0,
  "tasks_started_per_min": 50.0,
  "tasks_correct_per_min": 50.0
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 1,
    "p50": 713.5,
    "p95": 713.5,
    "p99": 713.5,
    "max": 713.5
  },
  "agent_rejection_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "schedule_lag_ms": {
    "n": 1,
    "p50": 0.1,
    "p95": 0.1,
    "p99": 0.1,
    "max": 0.1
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
  "while_paused": {
    "status": 503,
    "code": "agent_paused",
    "workflows_started": 0.0
  },
  "reads_while_paused": 200,
  "after_resume": {
    "correct": true,
    "status": 201
  },
  "passed": true
}
```

## Limitations

- Local machine and controlled providers: this does not measure the OCI VM or Dropbox, Google or Trello latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
