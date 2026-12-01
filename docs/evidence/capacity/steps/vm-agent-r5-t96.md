# Load test: expected

Commit `cb35988`, 2026-12-01T21:17:10+00:00, disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers: controlled: in-memory storage (50 ms read), calendar and tracker. Model: scripted, 300 ms per turn.

Planned: 120 s, 5.0 ordinary API req/s, 96.0 agent tasks/min, 10 users. Ran 123 s.

## Against the targets

| Indicator | Target | Measured | Samples | Result |
| --- | --- | --- | --- | --- |
| Ordinary API p95 | < 500 ms | 1121.9 | 600 | FAIL |
| Ordinary API p99 | < 1000 ms | 2598.9 | 600 | FAIL (only 600 samples; not reliable) |
| Unexpected API failures (5xx + no answer) | < 1 % | 0.0 | 600 | pass |
| First useful agent feedback p95 (backend: the run's answer) | < 5000 ms | 4805.0 | 159 | pass |
| Agent completion p95 (no approval wait in S2) | < 60000 ms | 4805.0 | 159 | pass |
| Correctly completed tasks | >= 95 % | 82.8 | 192 | FAIL |
| Cross-user leaks and duplicate runs | 0 (hard gate) | 10 | 197 | FAIL |

## Counts

```
{
  "api_attempted": 600,
  "api_successful": 600,
  "api_unexpected_errors": 0,
  "api_no_answer": 0,
  "api_4xx": 0,
  "tasks_attempted": 192,
  "tasks_accepted": 159,
  "tasks_rejected_overloaded": 33,
  "tasks_completed_correctly": 159,
  "tasks_failed": 0,
  "tasks_pending_at_cutoff": 0,
  "isolation_checks": 159,
  "isolation_failures": 0,
  "duplicate_checks": 38,
  "duplicate_failures": 10
}
```

## Throughput

```
{
  "api_offered_rps": 4.86,
  "api_successful_rps": 4.86,
  "tasks_started_per_min": 77.31,
  "tasks_correct_per_min": 77.31
}
```

## Latency (ms)

```
{
  "ordinary_api_ms": {
    "n": 600,
    "p50": 114.3,
    "p95": 1121.9,
    "p99": 2598.9,
    "max": 3502.2
  },
  "provider_api_ms": {
    "n": 0,
    "p50": null,
    "p95": null,
    "p99": null,
    "max": null
  },
  "agent_completion_ms": {
    "n": 159,
    "p50": 1486.7,
    "p95": 4805.0,
    "p99": 6114.7,
    "max": 6181.3
  },
  "agent_rejection_ms": {
    "n": 33,
    "p50": 107.8,
    "p95": 400.4,
    "p99": 779.3,
    "max": 779.3
  },
  "schedule_lag_ms": {
    "n": 792,
    "p50": 27.8,
    "p95": 152.0,
    "p99": 275.0,
    "max": 376.7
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

## Task failures

```
{
  "run not accepted (429)": 33
}
```

## Limitations

- Environment: disposable OCI VM dsa-m2-lab (loopback, generator on the VM). Providers and the model are controlled, so this does not measure Dropbox, Google or Trello latency or real-model latency.
- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.
- Percentiles with fewer samples than the minimum in the table are marked not reliable.
