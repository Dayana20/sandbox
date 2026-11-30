# SLO measurements and launch evidence

Targets and definitions: [OBSERVABILITY.md, section 8](OBSERVABILITY.md#8-slis-slos-and-error-budget). This file holds only measured results. Each row links to the raw file the load test wrote in `docs/evidence/observability/` (sanitized: counts, timings and verdicts, no request contents or credentials).

**Status: no measured results yet.** Rows are filled from the files the commands below produce, not by hand. A result measured against the fake stack says so; it does not show OCI, Dropbox, Google, Trello or real-model latency.

## How to produce them (local, about 25 minutes)

```bash
# Terminal 1: the API with controlled providers
export ENV=development AUTH_MODE=dev DATABASE_URL=sqlite:///./load-api.db
alembic upgrade head
uvicorn scripts.observability.fake_stack:api_app --factory --port 8000 --no-access-log

# Terminal 2: the agent with the scripted model (300 ms per model turn)
export ENV=development AGENT_MAX_CONCURRENT_RUNS=4
export AGENT_PRICE_INPUT_PER_MTOK=1 AGENT_PRICE_OUTPUT_PER_MTOK=5   # placeholder prices, label the cost as such
uvicorn scripts.observability.fake_stack:agent_app --factory --port 8001 --no-access-log

# Terminal 3: the scenarios (PIDs for memory/CPU: pgrep -f fake_stack)
PIDS=$(pgrep -f fake_stack | paste -sd, -)
python -m scripts.observability.load_test --scenario baseline --pids "$PIDS"
python -m scripts.observability.load_test --scenario expected --pids "$PIDS"
python -m scripts.observability.load_test --scenario burst --pids "$PIDS"
python -m scripts.observability.load_test --scenario overload --pids "$PIDS"
python -m scripts.observability.load_test --scenario stop-switch
python -m scripts.observability.status --window 0 --markdown docs/evidence/observability/status-after-load.md
```

Dependency failure: restart terminal 1 with `FAKE_PROVIDER_FAIL_EVERY=5` and run `baseline` again (expect `partially_completed` workflows, provider errors on the view, and the `provider_failures` rule firing in the checker). Model failure: restart terminal 2 with `FAKE_MODEL_FAIL=1` (expect `failed` runs and `agent_failures`). Telemetry failure: the services keep answering when the checker or the view is stopped; nothing in a request depends on them.

## Results

| Scenario | Commit | Environment | Ordinary API p95 / p99 (n) | Unexpected API failures | Agent completion p95 (n) | Correct tasks | Leaks / duplicates | Peak memory | Result file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | | | | | | | | | |
| expected (15 min, 5 req/s, 2 tasks/min, 10 users) | | | | | | | | | |
| burst (2 min, 10 req/s, 4 tasks/min) | | | | | | | | | |
| overload (3x the limit, waves) | | | | | | | | | |
| stop switch | | | | | | | | | |

**Overload behaviour:** *(429 count, no 5xx, recovery time, from the overload file)*

**Bottleneck found:** *(from the results)*

**Real-model sample:** *(from docs/evals results: model, latency, tokens and cost per task, price source and date)*

**Alert drill:** *(link the filled table in the runbook and the screenshot)*

## Launch recommendation

*Pending the results above. One of: ready, ready with restrictions (which), not ready (why). Decided by the team.*
