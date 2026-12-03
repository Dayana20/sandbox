# SLO measurements and launch evidence

Targets and definitions: [OBSERVABILITY.md, section 8](OBSERVABILITY.md#8-slis-slos-and-error-budget). This file holds only measured results. Each row links to the raw file the load test wrote in `docs/evidence/observability/` (sanitized: counts, timings and verdicts, no request contents or credentials).

**Status: local results measured on Nov 30, 2026** at commit `74bd2ba`, on Annie's Mac, with the real API and agent code but controlled providers (`fake_stack.py`: 50 ms per storage read, in-memory calendar and issue tracker) and the scripted model (300 ms per model turn). These numbers show the services, the limits and the controls behave as designed under the declared load. They do **not** show OCI VM capacity, Dropbox/Google/Trello latency or real-model latency and cost; those are listed under Pending. *(Update, Dec 1: the OCI VM capacity has since been measured on the disposable VM, still with controlled providers and the scripted model, in [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md); the real-model figures are in the Pending table. Neither is a measurement of real providers.)* *(Update, Dec 2: the real model was re-evaluated after the last prompt and tool change, and the launch decision is recorded below. Measurements on the deployed integrated release come after it is deployed; they are in the Pending table.)*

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

All files are in [docs/evidence/observability/](evidence/observability/). Latencies are exact client-side percentiles (nearest rank). "n" is the number of samples behind the percentile; the load test marks a result "not reliable" below 100 samples for p95, 1000 for p99 and 20 for agent tasks.

| Scenario | Workload (planned, ran) | Ordinary API p95 / p99 (n) | Unexpected API failures | Agent completion p95 (n) | Correct tasks | Leaks / duplicate runs | Peak memory (one process) | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 1 req/s, 2 tasks/min, 60 s | 12.6 / 13.1 ms (60) | 0 of 60 | 720 ms (2) | 2 / 2 | 0 / 0 | 89 MiB | pass; smoke test, samples too small to judge |
| **expected** | 5 req/s, 2 tasks/min, 10 users, 900 s | **12.3 / 14.0 ms (4500)** | **0 of 4500** | **733 ms (30)** | **30 / 30** | **0 of 30 isolation checks / 0 of 3 retries** | 120 MiB | **pass on every target** |
| burst (run twice) | 10 req/s, 4 tasks/min, 120 s | 12.3 / 13.8 ms and 12.0 / 13.1 ms (1200 each) | 0 of 1200, twice | 719 and 717 ms (8 each) | 8 / 8, twice | 0 / 0 | 90 MiB | pass; agent sample small |
| overload | 3 waves of 12 simultaneous tasks against a limit of 4, plus 5 req/s, 60 s | 12.5 / 14.1 ms (300) | 0 of 300 | 752 ms (13 accepted) | 13 / 13 accepted | 0 / 0 | 91 MiB | pass: see below |
| stop switch | pause, try a run, read, resume, run | — | — | 714 ms (1 after resume) | 1 / 1 | — | — | pass: see below |

[expected](evidence/observability/load-expected-74bd2ba-20261130T193712Z.md) · [burst 1](evidence/observability/load-burst-74bd2ba-20261130T192136Z.md) · [burst 2](evidence/observability/load-burst-74bd2ba-20261130T193912Z.md) · [overload](evidence/observability/load-overload-74bd2ba-20261130T194013Z.md) · [stop switch](evidence/observability/load-stop-switch-74bd2ba-20261130T194015Z.md) · [baseline](evidence/observability/load-baseline-74bd2ba-20261130T191935Z.md) · [operations view after the runs](evidence/observability/status-after-load.md)

**Throughput (expected load):** offered 5.00 API req/s, successful 5.00 req/s; 2.0 tasks started and 2.0 completed correctly per minute. Schedule lag p99 under 10 ms, so the load generator kept the planned rate. No task was pending at the end.

**Overload behaviour:** of 37 task requests, 13 were accepted and 24 refused with `429 overloaded` in a median of 8 ms (on the Mac; on the OCI VM the median is 0.3 to 0.9 s, see Pending) (p95 17 ms), before any model or API call. No 5xx from either service, no timeouts, ordinary API latency unchanged (p95 12.5 ms). One task sent right after the last wave completed correctly 0.72 s later. The server's own counters agree: 13 runs started, 24 admission refusals.

**Stop switch:** while paused, a run request got `503 agent_paused` and the API recorded **0** workflows started; a read (`GET /v1/whoami`) still answered 200; after removing the pause file, the next task completed correctly. The write switch (approvals) is covered by automated tests (`tests/observability/test_api_metrics.py`), not by this run.

**Resources:** the API process peaked at 120 MiB and the agent at 63 MiB (macOS resident memory, as reported by `ps`), against the API container's 650 MiB limit. CPU stayed under 16 % of one core. This is the Mac, not the 1 GB Linux VM.

**Cost (placeholder prices):** the scripted model reports a fixed 2,300 input and 100 output tokens per task. At the placeholder $1 / $5 per million tokens used for this run, that is $0.0028 per task, 75 tasks for $0.21. This only proves the cost arithmetic; the real figure comes from the real-model evaluations.

**Bottleneck found:** none at the declared load. Agent completion (about 730 ms) is almost all the scripted model's two 300 ms turns; storage reads (fake, 50 ms) are next. With a real model the model will dominate, and the concurrency limit of 4 is what bounds the agent: requests above it are refused quickly, not queued.

**Notes on the runs:** the operations view after the runs counts 75 tasks started and 48 overload refusals, more than the files add up to (62 and 24), because one overload run was interrupted before it wrote its file and the view counts everything since the processes started. The burst scenario was run twice; both results are kept. The view's "up -40 min" was a rounding bug in how `/metrics` printed timestamps, fixed after this run (full precision; test added).

## OCI VM baseline before the integrated release (Dec 1, 2026)

Measured by Annie over SSH (restricted account) at about 22:20 UTC, to compare with the same commands after the integrated release (API, agent, PostgreSQL) is deployed.

| What | Value |
| --- | --- |
| Containers running | 1: `document-storage-api`, image `sandbox-api` (built on the VM, the pre-#68 deploy), up 2 days |
| API container | 35.9 MiB of a 650 MiB limit (the old `compose.yaml` limit; `compose.production.yaml` sets 512 MiB), CPU 0.15 % |
| Host memory | 952 MiB total, 326 MiB used, **625 MiB available** |
| Swap | **196 MiB in use** of 2 GiB |
| Disk | 7.9 of 48 GB (17 %) |
| Load average | 0.11 (20 days up) |
| `GET /health` | `ok` |
| `GET /metrics` | 404: the running release predates the observability code (#63) |

Reading: most of the used memory is the operating system and Nginx, not the API. The integrated release adds the agent (peak 102 MiB measured, limit 192 MiB) and PostgreSQL to the 625 MiB available, and swap is already in use, so memory under load is the measurement to watch after the deploy.

## Evidence status

| Evidence | Owner | Status |
| --- | --- | --- |
| Real alert delivered to the team Slack channel and cleared ([drill record](runbooks/observability.md#drill-record-nov-30-2026)) | Annie runs it, a teammate confirms | **done Nov 30**: fired 21:23:22, cleared 21:24:52, both delivered; receipt confirmed by Shini at 21:32 |
| Teammate follows one failed run with the runbook ([record](runbooks/observability.md#teammate-investigation-record)) | Laya or Dayana | pending |
| Dependency and model failure runs (`FAKE_PROVIDER_FAIL_EVERY=5`, `FAKE_MODEL_FAIL=1`) | Annie | **done Dec 1**: results in [LAUNCH-READINESS.md, section 3](LAUNCH-READINESS.md#3-what-users-see-when-a-dependency-fails-rubric-104) |
| Real-model latency, tokens and cost per task, with price source and date | Annie, with Yashwanth's key | **done Dec 1**: `gpt-6-luna`, 35/35 in the final round, about 3,000 input and 100 output tokens and $0.0006 per task (price $0.10/$0.50 per million, Dec 1); latency p50 4.4 s, p95 20.6 s, **above the 5 s target** ([evals](evals/README.md#results)). **Re-run Dec 2** after the prompt and tool change (#111): 35/35, p50 3.5 s, p95 4.1 s, $0.0004 per task, input tokens +22 % ([re-evaluation](evals/README.md#re-evaluation-after-pr-111-dec-2-2026)). One run of 35, probably on a different Dropbox account, so the earlier p95 of 20.6 s is kept as the planning figure until the deployed product is measured |
| Same measurements on the OCI VM, read-only scenarios, from a laptop | Yashwanth and Annie | **done Dec 1, with controlled providers and the scripted model, not a real model** (the real-model figures are the row above): on the disposable VM the declared load passes every target (p95 212 ms, p99 391 ms, 4,500 requests, 0 failures, 30 of 30 tasks correct), the knee is between 10 and 15 req/s, and the overload and upload limits are in [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md). It also corrects the refusal time above: on the VM a `429` takes 0.3 to 0.9 s (median), not 8 ms. Not yet measured: real providers, a real model on the VM, and production sign-in in the path. The real-model first-feedback p95 of 20.6 s stays above the 5 s target whatever the scripted-model results say |
| CLI and Slack feedback time | Laya | pending |
| Post-release VM measurements: the baseline commands above (`docker stats`, `free -m`, swap) and the operations view, on the deployed integrated release | Yashwanth and Annie | **pending: after deployment.** On Dec 2 the integrated release was not yet live on the production VM (the agent route answered with the gateway's login page) |
| Smoke test on the deployed product (rollout stage 3: a readiness question and a review preparation, approved and verified in the user's own Dropbox) | Annie | **pending: after deployment** |

## Rapid live-result insertion

Use this section only after an authorized integrated deployment. Keep the earlier controlled and pre-release results above; do not
replace them. Record UTC times, immutable release SHA/image identity, aggregate counts and timings, HTTP status codes, verdicts and
repository-relative evidence paths only. Do not paste hosts, credentials, cookies, tokens, user identifiers, provider content, file
paths from requests, or unsanitized logs. A transition-only `alerts.jsonl` proves alert firing and clearing, **not** availability.

### Deployment measurement context

| Field | Live result |
| --- | --- |
| Environment and UTC interval | **PENDING LIVE RESULT** |
| Release commit / image identity / manifest evidence | **PENDING LIVE RESULT** |
| API and agent `build_info` match the authorized manifest | **PENDING LIVE RESULT** |
| Status snapshot | **PENDING LIVE RESULT:** `docs/evidence/observability/status-<environment>-<UTC>.md` |
| Operator / independent verifier | **PENDING LIVE RESULT** |

### OCI VM after the integrated release

Capture with runbook step 14.1. Verdict is **fail/stop** if a required container is unhealthy, an image identity differs from the
manifest, available host memory is below 200 MiB, swap use is above 1 GiB, or a container exceeds its limit.

| What | Live value | Pass condition | Verdict |
| --- | --- | --- | --- |
| Containers and health | **PENDING** | API, agent and database running and healthy | **PENDING** |
| API memory / limit and CPU | **PENDING** | memory below 512 MiB; CPU recorded | **PENDING** |
| Agent memory / limit and CPU | **PENDING** | memory below 192 MiB; CPU recorded | **PENDING** |
| Database memory / limit and CPU | **PENDING** | memory below 192 MiB; CPU recorded | **PENDING** |
| Host memory | **PENDING** | at least 200 MiB available | **PENDING** |
| Swap | **PENDING** | no more than 1 GiB used | **PENDING** |
| Disk and load average | **PENDING** | values recorded; no resource alarm | **PENDING** |
| API health and release identity | **PENDING** | health `200`; identity equals manifest | **PENDING** |
| Agent health/readiness and release identity | **PENDING** | health/readiness `200`; identity equals manifest | **PENDING** |
| Sanitized command output | **PENDING:** `docs/evidence/observability/resources-<environment>-<UTC>.md` | committed evidence exists | **PENDING** |

### Deployed SLO sample and operational gates

Do not infer a percentile from an undersized sample: at least 100 observations for p95, 1,000 for p99, and 20 accepted agent tasks.
Do not rerun an expensive load scenario when an existing authorized deployed sample covers the gate. Production permits baseline and
read-only checks only; never run overload, dependency injection, stop-switch, D1 or D2 exercises there.

| Measurement or gate | Eligible sample / live result | Target | Evidence | Verdict |
| --- | --- | --- | --- | --- |
| Unexpected API failures | **PENDING:** `<failures>/<eligible requests>` | < 1%; 4xx reported separately | **PENDING** | **PENDING** |
| Ordinary API latency | **PENDING:** `p95=<...> ms; p99=<...> ms; n=<...>` | p95 < 500 ms; p99 < 1 s | **PENDING** | **PENDING** |
| First useful agent feedback | **PENDING:** `p95=<...> s; n=<...>` | p95 < 5 s | **PENDING** | **PENDING** |
| Agent completion | **PENDING:** `p95=<...> s; n=<...>` | p95 < 60 s | **PENDING** | **PENDING** |
| Correct task completion | **PENDING:** `<correct>/<attempted>` | at least 95% | **PENDING** | **PENDING** |
| Security gate | **PENDING:** unapproved writes / cross-user reads | exactly 0 / 0 | matrix evidence | **PENDING** |
| Request correlation and sanitization (`OBS-01`) | **PENDING** | same request ID in API and agent; no prohibited data | masked log lines | **PENDING** |
| Release identity (`OBS-02`) | **PENDING** | API, agent, manifest and known-good identity agree | identity lines | **PENDING** |
| Status view (`OBS-03`) | **PENDING** | both healthy; correct release; nothing `UNKNOWN` | status snapshot above | **PENDING** |
| Lab alert fire, delivery and clear (`OBS-04`) | **PENDING** | fired; non-author confirmed delivery; cleared after recovery | drill record and sanitized JSONL | **PENDING** |
| Lab stop switches (`OBS-05`) | **PENDING** | expected `503`s before effects; reject/read remain safe; resume succeeds once | matrix row | **PENDING** |
| Production deployment health (`OBS-09`) | **PENDING** | internal and external smoke checks all pass | workflow summary and sanitized outputs | **PENDING** |
| D1 interrupted-run settlement (lab only) | **PENDING** | run becomes `interrupted`, is not re-run, and leaves no approved proposal | matrix `AGT-03` | **PENDING** |
| D2 database-outage settlement (lab only) | **PENDING** | JSON `503 database_unavailable`; run settles `interrupted` | matrix `AGT-04` | **PENDING** |
| Production signed-in smoke | **PENDING** | readiness question and approved review complete in the correct user's account | matrix/runbook evidence | **PENDING** |

### Launch-week aggregate and error budget

Populate availability only from a committed per-probe record that treats missing probes as failures and records any announced
maintenance exclusions. Until that source exists, availability and its error budget remain **unmeasured**.

| SLI | Window / eligible events | Result | Budget consumed / remaining | Evidence | Verdict |
| --- | --- | --- | --- | --- | --- |
| API availability | **PENDING** | **UNMEASURED until per-probe evidence exists** | **UNMEASURED** | **PENDING** | **PENDING** |
| Agent availability | **PENDING** | **UNMEASURED until per-probe evidence exists** | **UNMEASURED** | **PENDING** | **PENDING** |
| Unexpected API failures | **PENDING** | **PENDING** | **PENDING** | **PENDING** | **PENDING** |
| Ordinary API latency | **PENDING** | **PENDING** | n/a | **PENDING** | **PENDING** |
| First useful agent feedback | **PENDING** | **PENDING** | n/a | **PENDING** | **PENDING** |
| Agent completion | **PENDING** | **PENDING** | n/a | **PENDING** | **PENDING** |
| Correct task completion | **PENDING** | **PENDING** | n/a | **PENDING** | **PENDING** |
| Security gate | **PENDING** | **PENDING** | zero-tolerance | **PENDING** | **PENDING** |

For a complete five-day window at 30-second cadence, each service has 14,400 eligible probes and a 99% SLO allows 144 failures
(72 minutes). For a partial window, record raw successes, failures and missing probes; calculate `availability = successes /
eligible probes`, and calculate the proportional budget explicitly. The final recommendation below stays **not ready** until all
mandatory gates have attributable passing evidence and the team records a new signed decision.

## Launch recommendation

**Deadline status: not ready for launch** (Dec 2, 2026). The publication workflow built, smoke-tested and pushed an image, but
its final registry identity check failed, so it produced no validated manifest. The integrated release was not deployed to the
lab or production, and the live gate rows were not run. Production remained on Milestone 1. The authoritative deadline record is
[release evidence](evidence/release/hw3-m2-release-2026-12-02.md).

Earlier that day the team signed a **ready with restrictions** decision, explicitly conditional on successful publication,
deployment and the stage 3 live smoke test. Its evidence, restrictions and owners remain in
[LAUNCH-READINESS.md, section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107); because those opening conditions were not met,
the conditional decision did not open the launch.
