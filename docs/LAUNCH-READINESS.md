# Launch readiness (HW3 Milestone 2, Level 5)

The readiness record for the release we submit. Definitions and SLOs: [OBSERVABILITY.md](OBSERVABILITY.md). Measurements: [SLO-RESULTS.md](SLO-RESULTS.md). Alerts and recovery: [runbooks/observability.md](runbooks/observability.md).

Owner of this record: Annie. The launch decision (section 5) is the team's.

## 1. Launch criteria (rubric 10.1)

**Audience.** The OSPSD class during launch week (Dec 2–6): students and staff trying the Project Review Agent, at most 10 active at the same time.

**Traffic mix**, per minute at the declared load: 300 ordinary API requests (5 per second; status polling and `whoami`, as the CLI and Slack client make while a user waits), 2 agent tasks (a readiness question or a review preparation), and the proposal decisions that follow them. Health checks are not counted.

**Test duration.** 15 minutes at the declared load, after a 1-minute baseline; a 2-minute burst at twice the load; a 1-minute overload at 3 times the agent's concurrency limit.

| Target | Value | Why this value |
| --- | --- | --- |
| Ordinary API latency | p95 < 500 ms, p99 < 1 s | **User need**: the CLI polls while the user waits; above about half a second the status display feels stuck. **Measurement**: locally p95 12 ms, so the target leaves room for the VM and the network |
| Agent task completion | p95 < 60 s, excluding approval wait | **Code limit**: a run is stopped at 60 s (`AGENT_MAX_SECONDS`), so a slower answer is a stopped run, not a slow one |
| First useful agent feedback | p95 < 5 s | **User need**: a Slack or CLI user abandons a silent request after a few seconds. Real-model latency is the open question (section 2) |
| Unexpected API errors | < 1 % of non-health requests | **Measurement**: 0 of 4,500 locally; 1 % allows a provider hiccup during the week without hiding a systematic fault |
| Task correctness | ≥ 95 % of attempted supported tasks | **User need**: a review pack the user must re-check every time saves no work. Measured on provider and API state, not the model's words |
| Security | 0 unapproved writes, 0 cross-user reads | A hard gate, not a percentage |

## 2. Capacity estimate across the request path (rubric 10.2)

**Per agent task**, from the code and the local runs:

| Step | Readiness question (S2) | Review preparation (S1) | Source |
| --- | --- | --- | --- |
| Model calls | 2 (pick the tool, answer); 3 with `find_projects`; +2 after a clarifying question | 2–3 | `services/agent/loop.py` |
| Input / output tokens | **measured** (gpt-6-luna, Dec 1): about 2,970 in and 60 out per task over 2 model calls | about 3,140 in and 120 out | provider-reported usage in [docs/evals](evals/README.md#results); results cut at `MAX_RESULT_CHARS` in `services/agent/tools.py` |
| Execution API calls | `GET /v1/whoami`, `POST /v1/workflows` | the same, plus `GET /v1/proposals/{id}` | `services/agent/service.py`, `tools.py` |
| Storage (Dropbox) | 1 list + 1 download per note (at most 20 notes, 64 KiB each) | the same; on approval 1 upload + 1 metadata read to verify | `app/workflows/review.py` (`MAX_NOTES`, `MAX_NOTE_BYTES`), `engine.py` |
| Issue tracker (Team 4 Trello) | 1 list (at most 100 issues) | the same | `review.py` (`MAX_ISSUES`) |
| Calendar (Team 5 Google) | 1 read per meeting this service scheduled for the project (usually 0–1) | the same; on approval 1 create + 1 read to verify, when a meeting is requested | `review.py`, `engine.py` |
| Database statements | about 15: one `agent_runs` insert and update plus a cancel check before each step; one workflow, three step rows each written twice, one audit row | about 20: plus the proposal; the approval adds approval, outcome and audit rows | `services/agent/store.py`, `app/workflows/engine.py` |

**At the declared load** (2 tasks per minute): about 4–5 model calls and roughly 6,000 input tokens per minute (about $0.04 per hour of model use), 2–6 Dropbox calls, 2 Trello calls, at most 2 calendar calls, and about 40 database statements per minute, plus 300 ordinary API requests per minute. None of these is near a provider's published rate limit or PostgreSQL's capacity.

**The tightest constraint is the agent's concurrency against model latency, on a 1 GB VM.** At most `AGENT_MAX_CONCURRENT_RUNS` = 4 runs work at once (`services/agent/admission.py`), each for as long as the model takes. With the scripted model a task took 0.73 s; with a real model, if a task takes *T* seconds, the agent completes at most 4 × 60 / *T* tasks per minute: 24 per minute at *T* = 10 s, twelve times the declared load. Requests beyond the limit get `429` at once and are not queued, so a slow model shows up as refusals, never as runaway memory. The limit is 4, not more, because of memory: locally the API peaked at 120 MiB and the agent at 63 MiB, the VM has about 952 MiB for the API (production container limit 512 MiB in `compose.production.yaml`), the agent (192 MiB), PostgreSQL and Nginx, and each running task holds its conversation in memory.

**Other limits in code:** per run 6 model turns, 60 s and 30,000 tokens (`RunLimits` in `services/agent/loop.py`, settings `AGENT_MAX_*`); 30 s timeout per model or API call; tool results cut to 6,000 characters.

**Measured since:** real-model tokens and cost (above). With a real task taking about 4–20 s, the 4 slots allow roughly 12–60 tasks per minute, still well above the declared 2. **Measured on the OCI VM since (Dec 1, controlled providers and the scripted model, not a real model or real providers; [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md)):** memory is not the first limit. The first bottleneck is CPU on the throttled host (steal 19% idle, 29% at the declared load), the API and agent stayed within their limits (peaks API 364 MiB of 512, agent 127 of 192), and no container restarted or was OOM-killed. **Still open:** memory and CPU with real providers and a real model on the VM.

## 3. What users see when a dependency fails (rubric 10.4)

| Dependency | Prediction: what the user sees | How it was tested | Result |
| --- | --- | --- | --- |
| Storage (Dropbox) fails on a read | The workflow ends `partially_completed`; the agent's answer says the notes could not be read and does not guess; nothing is written; the operations view shows storage read errors and `provider_failures` fires after 5 in 5 minutes | Fake stack with `FAKE_PROVIDER_FAIL_EVERY=5`, `baseline` for 120 s, 12 agent tasks ([load test](evidence/observability/load-baseline-31502c8-20261201T001229Z.md), [operations view](evidence/observability/status-storage-failure.md)) | **As predicted for the backend.** 2 of 14 storage reads failed; those 2 workflows ended `partially_completed` with the step error `provider_error` (502) recorded, while issue and calendar reads in the same workflows completed. All 12 agent runs completed; 0 API 5xx; 0 proposals or writes; the view showed `storage read error 2`. Not shown: the answer's wording (the scripted model gives a fixed reply, so this is checked with the real model), and the `provider_failures` alert (needs 5 failures in 5 minutes; only 2 occurred) |
| Model provider down or rate-limited | The run ends `failed` with "The language model could not be reached … Nothing was changed"; `agent_failures` fires after 3 in 5 minutes; the API keeps working for the CLI's direct workflow commands | Fake stack with `FAKE_MODEL_FAIL=1`, `baseline` for 60 s, 6 agent tasks ([load test](evidence/observability/load-baseline-31502c8-20261201T001907Z.md), [operations view](evidence/observability/status-model-failure.md)) | **As predicted.** All 6 runs ended `failed` in about 0.4 s (no waiting on a dead model), 0 workflows started, 0 proposals or writes; the API kept answering (60 of 60 ordinary requests, 0 5xx); 2 client retries returned the same failed run instead of running again. The answer text ("… Nothing was changed") is asserted in `tests/agent/test_loop.py`. `agent_failures` would fire (6 failures in 1 minute; the checker was not running in this test) |
| Execution API down | The agent's `/health/ready` returns 503; a run fails at sign-in check (`execution_api_error`); `api_unavailable` fires after 3 failed checks | Alert rule tests (`tests/observability/test_alerts.py`); same mechanism as the agent drill | covered by tests; drill done for the agent |
| A write's response is lost | The proposal ends `uncertain` and the engine reads provider state before any retry; the user is told to check before approving again | `tests/test_v1_workflows.py` (Shini) | covered by tests |
| Calendar or issue tracker slow | Each call has a 30 s timeout; the step fails and is reported, other steps still run | step-level error handling in `engine.run_reads` | by design; not load-tested |

## 4. Rollout plan and stop action (rubric 10.5)

| Stage | Who advances it | What must pass before the next stage |
| --- | --- | --- |
| 1. Merge to `hw3-milestone2` | A reviewer who did not write the change | CI green (tests, ruff, mypy, Docker build, migrations on PostgreSQL 17) |
| 2. Deploy the tagged commit to the VM | Yashwanth | The deploy workflow's checks; `docstore_build_info` shows the new commit; `/health` and `/health/ready` return 200 |
| 3. Smoke test with test users | Annie | One readiness question and one review preparation through the agent; the proposal is approved by the user and the document is verified in Dropbox; the alert checker shows nothing firing |
| 4. Open to the class | The team, in the channel | 15 minutes after stage 3: no 5xx in the operations view, no agent failures, memory under the limits in section 2 |

**Stop action.** Whoever sees a failing measurement says so in the team channel and stops the rollout at once, without waiting for the owner:

- new agent work: `sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused` (runs refused with `503 agent_paused`, existing runs still readable);
- risky writes: `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused` (approvals refused with `503 writes_paused` before any write; reads and rejections still work);
- then roll back to the previous release by image digest with `scripts/deploy_release.py` ([HW3-M2-RELEASE-ENGINEERING.md](HW3-M2-RELEASE-ENGINEERING.md), PR #68). A rollback does not undo documents or events already written.

Both switches are tested: locally, a run while paused got `503` and started 0 workflows, reads returned 200, and the next run after resuming was correct ([SLO-RESULTS.md](SLO-RESULTS.md)); the write switch is covered by `tests/observability/test_api_metrics.py`.

## 5. Launch decision (rubric 10.7)

**Deadline outcome: not ready.** The conditional decision below did not open the launch because its publication,
deployment and stage 3 smoke conditions were not met. The authoritative deadline record is
[HW3 Milestone 2 release evidence](evidence/release/hw3-m2-release-2026-12-02.md#6-launch-recommendation).

**Historical conditional decision: ready with restrictions.** Agreed by the whole team (Dayana Alejandro, Shini Agarwal, Annie Jain, Laya Mangalagiri, Yashwanth Kasanneni) on Dec 2, 2026.

**What the decision rests on.** The declared load passes every target locally and on the disposable OCI VM (controlled
providers and the scripted model; [SLO-RESULTS.md](SLO-RESULTS.md), [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md)); the real model
passed 35/35 evaluation attempts after the last prompt and tool change, with 0 unapproved writes, and 10/10 on the Trello list
choice ([evals](evals/README.md#re-evaluation-after-pr-111-dec-2-2026)); dependency and model failures behave as predicted
(section 3); both stop switches are tested (section 4); the alert drill fired, reached the team channel and cleared, confirmed
by Shini ([drill record](runbooks/observability.md#drill-record-nov-30-2026)); a teammate who did not write the runbook rolled a
failing release back on the lab ([independent recovery](evidence/recovery/independent-shini-2026-12-02.md)); and one production-mode
request runs end to end through the agent, the API and the user's own provider connections, with the providers' network calls
replaced (`tests/test_agent_production_workflow.py`).

**The launch opens only when** stages 2 and 3 of section 4 pass on the release we submit: the integrated release is deployed
(on Dec 2 it was not yet live on the production VM: the agent route answered with the gateway's login page), and the smoke test with test users completes a readiness question
and a review preparation with the document verified in the user's own Dropbox. If either fails, the decision becomes
**not ready** until it passes.

**Restrictions:**

- at most 10 simultaneous users, with dedicated test accounts only (Slack test workspace; test Dropbox, Trello and Google
  accounts), following the getting-started page;
- the alert checker running on the VM, and the stop switches in section 4 used at once if a measurement fails;
- the agent paused if the model's spending limit is reached;
- the capacity limits recommended by the OCI measurements (controlled providers; recommendations, **not enforced by the system
  today**): about 5 to 6 ordinary requests a second; files of 10 MiB or less, one larger upload at a time and nothing above
  50 MiB while people are using it; keep the container limits and `AGENT_MAX_CONCURRENT_RUNS=4`; nothing else running on the
  VM. Details and the evidence: [HW3-M2-CAPACITY.md, section 12](HW3-M2-CAPACITY.md#12-recommended-limits-and-launch-restrictions).

| Remaining risk | User impact | Owner | Follow-up date |
| --- | --- | --- | --- |
| The integrated release is not yet verified on the deployed product: the agent's production path (HTTPS origin from its fixed address, the user's own projects and Trello list; #111) is proven by tests, not yet live | If the deploy or its settings are wrong (`10.254.254.3` missing from `FORWARDED_ALLOW_IPS`, no gateway address in `agent.env`), agent requests fail and users must use the CLI's direct workflow commands | Yashwanth (deploy), Annie (smoke test, stage 3) | Dec 3 |
| Real-model latency: p95 20.6 s on Dec 1, 4.1 s in the Dec 2 re-run (one run of 35, probably a different Dropbox account, so not a new baseline); target 5 s | Users may wait up to about 20 s with no progress shown | Annie (measure on the deployed product), Laya (show a "working" state in the client) | Dec 6 |
| Capacity on the 1 GB VM, measured with PostgreSQL and the agent on the disposable VM ([HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md)), **with controlled providers and the scripted model, not real providers or a real model**: the declared load passes with about 2 times of margin; the limits are CPU and large uploads, not memory. Admission refusals take 0.3 to 0.9 s (median) on the VM, not 8 ms; a retry of an accepted request could be refused with `429` when tested (fixed in `ad6ecb3`, not re-measured on the VM) | Slow answers if the launch restrictions are not kept (files over 10 MiB, more than about 6 req/s); no out-of-memory kill or restart occurred in the whole run | Yashwanth, Annie | Re-measure on the deployed release with real providers and the real model, Dec 4 |
| Laya's non-author scratch restore and content verification passed, but promotion failed safely; the fix was regression-tested but not rerun, and the required off-host-copy evidence is absent | Restored data cannot yet be promoted with a measured full recovery RTO | Laya (non-author rerun), Shini (support) | Before launch |
| Calendar contract cannot list events | Meetings created outside this service are not seen | Laya (document in the launch post) | Dec 3 |

**Closed since the draft:**

- *Agent sign-in in production mode* (the API refused the agent's plain-HTTP call): fixed in #111, merged Dec 2. The agent
  forwards the HTTPS origin only from its fixed internal address, and the API's check is unchanged
  ([HW3-M2-GATEWAY-AUTH.md, section 4](HW3-M2-GATEWAY-AUTH.md#4-the-agent)). Live verification is the first open risk above.
- *Workflows on the shared Dropbox account*: in production mode, workflows and approvals use the signed-in user's own
  connection (`user_dropbox_storage` in `app/api/routes/v1_workflows.py`), `GET /v1/projects` lists only that user's
  projects, and since #111 the agent uses it too. Tests: `tests/auth/test_production_slack.py`
  (`test_projects_use_only_the_requesting_users_dropbox`) and `tests/test_agent_production_workflow.py`.

### Rapid replacement launch recommendation

Do not edit or delete the historical decision above. After an authorized release has completed the mandatory live gates,
append a dated recommendation using this form and link every verdict to committed, sanitized evidence. A verbal result,
workflow still awaiting approval, mutable image tag, or unverified production observation is not evidence. Do not include
hosts, credentials, cookies, tokens, user identifiers, provider content, request file paths or raw logs.

| Decision field | Replacement value |
| --- | --- |
| Decision and UTC time | **PENDING:** `not ready` / `ready with restrictions` / `ready` at `<UTC>` |
| Candidate identity | **PENDING:** full commit SHA, manifest path, registry digest and configuration image ID |
| Lab and production identity | **PENDING:** API/agent `build_info`, deployed digest and known-good identity all equal the authorized manifest |
| Evidence set | **PENDING:** release summary, validation matrix, operational-readiness table, SLO results and production smoke |
| Decision authors | **PENDING:** names |
| Independent approver/verifier | **PENDING:** name and the gate independently checked |

| Mandatory decision gate | Required result | Evidence | Verdict |
| --- | --- | --- | --- |
| Protected publication and approval | Green publication; non-author approval; registry configuration identity equals the tested image; immutable manifest exists | **PENDING** | **PENDING** |
| Lab deployment and rollback baseline | Preflight, migration, health/readiness, identity and outside checks pass; previous known-good identity recorded | **PENDING** | **PENDING** |
| Authentication and provider isolation | Required `AUTH`, `ISO` and `PROV` rows pass with two users; zero cross-user access | **PENDING** | **PENDING** |
| Approval boundary and provider effect | Zero unapproved effects; one approved effect occurs once in the correct user's provider account | **PENDING** | **PENDING** |
| Agent recovery D1/D2 | Lab-only interruption and database-outage runs settle as specified with no rerun or uncertain approved effect | **PENDING** | **PENDING** |
| Database recovery | Non-author restore from the required off-host copy, corrected promotion, restored-data verification, RPO and full RTO pass | **PENDING** | **PENDING** |
| Observability and operations | Health, metrics, request correlation, sanitization, status, log rotation, resources, non-author alert delivery/clear and lab stop controls pass | **PENDING** | **PENDING** |
| Production deployment and smoke | Authorized identity deployed; internal/external checks and signed-in readiness/review smoke pass; no production chaos or overload run | **PENDING** | **PENDING** |
| Rollback readiness | Exact previous identity is recoverable; trigger, authority and data-preservation checks recorded | **PENDING** | **PENDING** |
| SLOs and limitations | Deployed measurements recorded with valid sample sizes; any miss has an explicit restriction, owner and review date | **PENDING** | **PENDING** |

Decision rule:

- Choose **not ready** if any mandatory gate is pending, failed, lacks approval/attribution, has an identity mismatch, or
  reports cross-user access, an unapproved effect, an uncertain write, an unsuccessful rollback or an unsafe resource state.
- Choose **ready with restrictions** only when every mandatory gate passes and each remaining non-security limitation has a
  concrete restriction, owner, user impact and review date. A restriction cannot waive isolation, approval or rollback safety.
- Choose **ready** only when every mandatory gate and target passes without a launch restriction.

For a new signed result, append:

```text
Decision: <...>. Candidate: <full SHA / manifest>. Evidence: <paths>. Restrictions: <none or list>. Signed by: <names>. Independently verified by: <name/gate>. UTC: <timestamp>.
```

Until that complete line and its evidence exist, the effective recommendation remains **not ready**.
