# Phase 3: live release recovery and failure testing

Date: 2026-12-01. Environment: the disposable VM `dsa-m2-lab` only. Production was not touched; its `/health` answered
`ok` before and after. Machine-readable evidence: [docs/evidence/recovery/](evidence/recovery/) (`experiments.json` has one
record per experiment with every field below).

**These experiments were run by one operator (an AI assistant) under the owner's direction. They are not independent
teammate recovery evidence. That requirement stays pending until another teammate performs the checklist in the
[runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#checklist-for-a-teammate-who-runs-this-independently).**

## Branch dependency and merge order

This branch (`yashwanth-hw3-m2-recovery`) is built on the head of PR #75 (`yashwanth-hw3-m2-capacity`, `d932d82`: Phase 2,
capacity and disposable verification), whose verification tooling it uses (`disposable_checks.py`, `pinned_tls.py`,
`host-verify.sh`). It does not copy that PR's commits. PR #75 is open, targets `hw3-milestone2`, has CI green on `d932d82`
(Test and Validate, Validate Terraform and bootstrap) and is waiting for Annie's review.

The Phase 3 pull request is therefore **stacked**: its base is `yashwanth-hw3-m2-capacity`, so it shows only the Phase 3
commits. Merge order: **#75 first, then this one.** After #75 merges, retarget this PR to `hw3-milestone2` (GitHub does this on
its own if the capacity branch is deleted) and confirm the diff is still only Phase 3. Do not merge this PR before #75.

## What was tested, and what it is not

Release engineering, not data restoration. Rolling a release back replaces containers and never touches the data volume.
Restoring the database is Shini's procedure (`scripts/db/*`); it was used once, to take and check a safety backup, and no
restoration time or data-loss window (RPO/RTO) was measured or is claimed. Observability experiments are Annie's and were not
repeated.

Two releases were used. **A** is `cb35988e4aac` (image `sha256:e291a0c82d65…`), the one deployed in Phase 1/2. **B** is
`d932d82f28fe` (image `sha256:175ed1834ec7…`, registry digest `sha256:98a9dfdc2284…`). B's image differs from A's in
`scripts/observability/load_test.py` and in its revision and created labels; compose files, deployment tooling, migrations and
the Dockerfile are identical, so B is compatible and genuinely distinct. B was built on the operator's laptop from a clean
`git archive`, smoke-checked on the host, loaded and pushed to the host's loopback rehearsal registry, and recorded with the
rehearsal manifest tool (origin `manual_rehearsal`). **No GitHub Actions provenance is claimed and nothing was pushed to GHCR.**
The two broken releases are derived fixtures: B's digest with only its start command changed (`exit`: the process exits;
`port`: the API listens on 9000, not 8000). They inherit B's labels and were not smoke-tested.

## Baseline and safety backup

Taken before any fault and kept read-only on the VM, with a copy outside the repo (`baseline.json`, sanitized, is in the
evidence folder): release commit, image ids and digests, compatibility id and configuration fingerprints, container health,
restart counts and limits (API 512 MiB/128 pids, agent 192 MiB/128, db 192 MiB/64 unchanged throughout), migration revision
`0006`, 14 tables, and a gateway check from outside (17 checks, 0 failures). Synthetic canaries (3 users, 6 workflows,
18 steps, 3 audit events, 2 agent runs, all named `recovery-canary-*`) were loaded once. Database comparisons are not pg_dump
hashes: for each table, the rows that existed at the baseline instant are hashed as md5 over their sorted text, and the
canaries are hashed apart, so later rows do not disturb the comparison.

Safety backup with `scripts/db/backup.sh`: `docstore-20261201T231633Z-7e895d22`, schema 0006, 240,586 bytes. It was restored
by `scripts/db/restore.sh` into a scratch container (never the live database); every table and the canaries match the baseline;
the scratch container was removed.

## Results

"Observed outage" is the first to the last failed probe of the gateway's `/health` from outside, through verified TLS; the
upper bound adds one probe interval on each side. "Detection" is `replacement_started` to `rollback_pending` in the durable
transition record. Clocks of the laptop and the VM agreed within about 1 s. Database result for every experiment: the rows that
existed at the baseline and the canaries were identical, revision 0006, 14 tables (a final comparison is below).

| # | Experiment | Release before → after | Detection | Recovery | Outside outage (observed / upper bound) | Result |
|---|---|---|---|---|---|---|
| 1 | A→B successful transition | A → B | – | 118.8 s whole deployment | 30.65 s / 31.67 s (agent ready again after 47.7 s) | Pass |
| 2 | Broken release (`port`) after replacement began | B → B | 154.0 s (see "Why detection took longer than 90 s") | rollback 53.2 s; replacement start to verified host 207 s | 188.6 s / 189.6 s | Pass |
| 3 | Deployment process killed 5 s after `replacement_started` | B → B | operator noticed | `recover` 30.1 s of rollback; operator started it 28 s after the kill | 58.4 s / 59.4 s | Pass |
| 4a | Registry down before a deployment | B → B | 6 s (refused) | none needed | none | Pass |
| 4b | Registry stopped during a failing release | B → B | 113.0 s | rollback 54.8 s from the local image | 143.2 s / 144.2 s | Pass |
| 4c | Local rollback image missing or modified, registry down | – | – | – | – | Offline tests only (below) |
| 5a | API process `kill -9` | B → B | 0 | 26.2 s, restart policy | 25.6 s / 26.6 s | Pass |
| 5b | PostgreSQL stopped 45 s | B → B | readiness `503` at once | ready 7.7 s after start | 0 (liveness unaffected) | Pass |
| 5c | PostgreSQL paused 35 s | B → B | readiness `503` | ready 0.8 s after unpause | 0 | Pass |
| 5d | Agent process `kill -9` with runs in flight | B → B | – | agent back in 15.5 s; **interrupted runs never recovered** | – | Service passes, runs fail (D1) |
| 5e | Database stopped while requests and a run are in flight | B → B | – | ready 0.7 s after start | – | Fails (D2, D1) |

Per experiment, what happened (details and fields in `experiments.json`, probe windows in `probe-summary-e3-e5.json`,
transition timelines in `timeline-*.json`):

1. **Transition.** Known-good stayed A until `finalize`, then became B. Durable transitions: replacement started at 20.2 s,
   host verified at 70.1 s, finalization at 117.9 s, released at 118.8 s. API and agent run image `175ed183`. External checks 14/14.
   A single instance is not zero-downtime: a successful release interrupts the service for about 30 s.
2. **Automatic rollback.** The candidate never became known-good. The rollback came from the local image (`image_source: local`),
   to the exact previous image, and was verified from outside. Detection took 154 s, longer than the 90 s readiness timeout;
   the reason is in its own section below.
3. **Interrupted deployment.** The kill came when the API was already down and the agent still served (half replaced; Docker
   showed the host as "Up"). The reservation stayed at `replacement_started`; known-good and the last outcome did not move; the
   lock was released by the OS; a second deployment was refused ("unresolved deployment reservation exists for …"); `recover`
   (trigger `explicit_recovery`) restored B. Nothing appeared successful. Only one interruption point was tried.
4. **Registry.** With the registry down the tool refuses before replacing anything (it pulls by digest while preparing); with
   it stopped mid-deployment, rollback used the verified local image and nothing was built or pulled. Final state of the
   registry: stopped, as found. The missing-image negative case was not run on the live host, to protect the recovery target. It
   is covered by 9 existing offline tests that were rerun and pass (`test_rollback_succeeds_from_local_image_while_registry_is_down`,
   `test_missing_local_image_during_outage_substitutes_nothing`, and their neighbours in `tests/test_rollback_reliability.py` and
   `tests/test_digest_deployment.py`).
5. **Runtime failures.** 5a/5b/5c as in the table; unauthenticated requests still answered 401 during the database outage and
   no application container restarted because of it. 5d and 5e ran under the Phase 1/2 verification override (same image,
   development sign-in, in-memory providers, scripted model with 12 s per turn, loopback only, Nginx stopped), which was removed
   afterwards with `rebaseline`.

## Why detection took longer than 90 s

Detection is measured from the durable `replacement_started` record to `rollback_pending`: 154.0 s for the `port` fault
(experiment 2) and 113.0 s for the same fault with the registry stopped (4b). The configured `--readiness-timeout` of 90 s
bounds something narrower, so the two numbers are not comparable:

* **Readiness polling time** is the loop in `wait_for_readiness`. It starts only after `docker compose up` has returned and
  the running identity has been checked, polls each service once a second, and is capped at 90 s per service.
* **Total failure detection time** is everything between the start of replacement and the decision to roll back: stopping the
  old containers (up to 30 s each), `docker compose up --detach --no-build --no-deps api agent`, the identity check, then the
  readiness loop, whichever step fails first.

What the records show (verified): in both runs the attempt's phase at failure is `replacement` and the rollback trigger is
`replacement`. The failure was raised by the compose step, so the 90 s readiness loop **never ran**. What explains the time
(inferred from the configuration, not observed): `compose.production.yaml` makes the agent depend on `api` being
`service_healthy`, and the API's health check has a 20 s start period, a 30 s interval and 3 retries. The `port` fault serves
on 9000 while the check calls 8000, so the API is declared unhealthy after about three failed checks, roughly 90 to 100 s
after it starts, and `up` fails then. Adding the stop of the old containers and the start gives the 113 s of experiment 4b.
Experiment 2 took 41 s longer, about one health interval, which I cannot explain further: the compose output was not kept
and the health check was not instrumented.

Is this a safety defect? No. The failure was detected without operator action, the service was rolled back to the exact
previous image, nothing broken was promoted, and the time is bounded: the compose step is capped by `--command-timeout`
(120 s by default; the experiments ran with 300 s so as not to cut the wait short), after which the same rollback runs.
The cost is time: a release that cannot become healthy keeps the service down for about two minutes before the rollback
begins, whatever the readiness timeout says. Operators should read `--readiness-timeout` as the bound on the post-start poll
only, and size `--command-timeout` for the health-check budget. No change was made to the deployment mechanism. A
default command timeout of 120 s against a roughly 154 s compose wait was not exercised live; it would end the wait earlier
by timeout and take the same rollback path, but that was not verified.

## Unresolved risks and decisions

* **D1: HIGH PRIORITY, UNRESOLVED APPLICATION RISK. Agent runs interrupted by a crash or a database outage stay `running` for
  ever. The agent owner must decide before launch** whether to accept this with the documented operator procedure or to fix
  it (a startup sweep of stale runs, and a way for a user to cancel or retry them). After `kill -9` the two runs had recorded
  0 tool calls and stayed `running`, still so minutes later (a run is stopped at 60 s). A retry with the same
  `client_request_id` returns the stuck run (no re-execution; workflows stayed 3 to 3), cancel only says "Cancel requested",
  and nothing sweeps stale runs at startup. Their workflows had already been created, so the run row understates what
  happened and a client cannot tell whether an effect occurred. An operator `UPDATE` to `failed/interrupted` gave clients a
  definite answer. Exactly-once execution is **not** claimed. Providers were in-memory fakes, so duplicated external writes
  could not be observed, only duplicate runs and workflows (none). With real providers, an interrupted run may have caused
  an external effect that nothing records. This is a risk to users, not to the release mechanism.
* **D2: UNRESOLVED dependency error-handling issue.** During a database outage the agent answers a bare
  `500 Internal Server Error` (text, not the JSON error shape) for new runs and reads, while the API answers
  `503 database_unavailable`. Clients cannot tell a dependency outage from a bug. Owner: the agent owner.
* **D3, fixed in this branch:** the deployed-host verification judged a healthy rolled-back host as failing (it required
  `current.json` to equal `known-good.json` and the last outcome to be `succeeded`; after a rollback the tool deliberately
  writes `restored_known_good` with new container ids). Fixed in `host-verify.sh` and `judge_deployed` without weakening
  identity checks: the two records must name the same commit, image id, digest, reference and compatibility id with an accepted
  status, and a last outcome of `deployment_failed` is accepted only with `rollback_succeeded` and a passed external
  verification. Regression tests are in `tests/test_terraform_disposable_workflow.py`.
* **D4, fixed in this branch: `external_checks` was recorded as `passed_by_protected_workflow` for checks an operator ran by
  hand.** The deployment tool wrote that string unconditionally. It now records the source its caller states
  (`--external-checks-source`): `passed_by_protected_workflow` only from `run_digest_deployment.sh`, the wrapper used by the
  deployment workflow; `passed_by_operator_manual_checks` for an operator; `asserted_by_caller_source_not_stated` when nothing
  is stated. `--rehearsal` with `protected_workflow` is refused. The tool still cannot see the checks, so the record is the
  caller's statement, not proof.
* **D5, fixed in this branch: the rehearsal manifest tool wrote `smoke_test_result: passed` unconditionally.** It now
  requires `--smoke-report`, a receipt written by a smoke test that ran (image id, commit, result, time), and refuses, writing
  nothing, when the receipt is missing, belongs to another image or commit, has no time, or says anything but `passed`.
  Consequence: a deliberately broken image can no longer be given a manifest.

**Effect on this document's evidence.** Everything above was run before D4 and D5 were fixed, so: (a) every
`external_checks` value written by the experiments' `finalize` calls says `passed_by_protected_workflow` although the
operator ran the checks (the experiments' own checks are in `docs/evidence/recovery/*external*.txt`); (b) the manifests of
release B and of the two broken fixtures (`exit`, `port`) say `smoke_test_result: passed`. For B that is true: its smoke
steps were run on the host and passed. For the two fixtures it is **not true**: they are B's image with only the start command
changed, no smoke test was run on them (it would fail), and the field does not describe them. They were used only as fault
injections. The measurements, timelines and conclusions are unchanged; only these two fields are unreliable. They were left as
recorded rather than edited on the host.

**Release-blocker assessment.** None of the release mechanisms (deploy, automatic rollback, interrupted-deployment recovery,
registry loss) failed. The two agent issues are not release-mechanism failures, but D1 is a launch risk that needs the agent
owner's decision before launch. I changed no agent code, because that is a design change for its owner and outside this
closeout.

## Final state of the disposable VM

Restored to the intended known-good release, which is **B**, not A. Reason: B is the verified, newer, distinct rehearsal release
and keeping it preserves a real rollback target; rolling the VM back to A would only repeat the already-tested transition. The
expected-release baseline for deployed verification is therefore updated explicitly in `docs/evidence/recovery/release-baseline.json`
(commit, image id and registry digest of B; the Phase 1 file for A stays as history). The checker's identity comparisons are
unchanged. The expected values changed.

Verified after the last recovery (`final-state.json`, `deployed-host-verification-final.txt`, `final-gateway-external.txt`):
exactly `api`, `agent` and `db` running and healthy with 0 restarts (restart counters were reset by the final `rebaseline`);
known-good `rec-s1-deploy-b` (`d932d82f28fe`), current record `succeeded` and matching it; last outcome the 4b rollback,
`rollback_succeeded` and `passed`; no override, fault or development setting active (production mode, only `/app/secrets`
mounted); Nginx active with TLS and Basic login; ports 8000, 8001, 5432 and 5000 not reachable from outside; the baseline
comparison prints `IDENTICAL: the invariants hold` including the canaries; `verify-host --state deployed` against
`release-baseline.json`: 101 checks, 0 failures; gateway checks from outside: 0 failures; memory 467 MiB available, swap 177 MiB,
41 GiB disk free; production `/health` `ok`. The VM keeps two unused fault images and the safety backup (root-only, with its key
on the VM only). The saved Terraform destroy plan was not executed.

## Limits of this evidence

Single operator and single run per scenario. One interruption point, one failure kind per rollback path. Times include the
tool's own waits and one VM of 1 GB class. The whole-system outage during a release (about 30 s) is a property of a single
instance. The agent's behaviour was observed with a scripted model, not a live one. Raw logs (with identifiers) stay outside
the repository.

## Still open

* **D1 (high priority, unresolved):** agent owner's decision before launch.
* **D2 (unresolved):** agent error handling during a database outage.
* Independent teammate recovery run: **done 2026-12-02** by Shini (`C_port`, pass; [evidence](evidence/recovery/independent-shini-2026-12-02.md)).
* Database restoration exercise and RPO/RTO by its owner (Shini), not yet done.
* PR #75 must merge first; production readiness is not claimed by this document.
