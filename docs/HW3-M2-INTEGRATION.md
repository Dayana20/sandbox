# HW3 Milestone 2: Stage 1F integration and release readiness

2026-12-01. `hw3-milestone2` (`61670b6`) is merged into
`yashwanth-hw3-m2-release`, and the API, agent and PostgreSQL were built and run
together locally. **Nothing was published, deployed or changed in OCI**, and
neither `hw3-milestone2` nor `main` was changed. The 2026-11-30 assessment this
replaces is in the history of this file (`9eb3334`).

**Verified with real components:** the built image, PostgreSQL 17.12, Docker and
Compose, a registry, Nginx (in its tests). **Controlled, not real:** storage,
calendar and issue providers (in memory) and the model (scripted). Not tried:
Dropbox, Google Calendar, Trello, any model, GHCR, OCI, the publish and deploy
workflows. [CI has run on GitHub](#ci-on-github).

## Source of truth

| Component | Where | Owner | State at assessment |
| --- | --- | --- | --- |
| Execution API, workflows, proposals, approvals | `app/api/`, `app/workflows/` (#61) | Shini | Merged |
| Agent service | `services/agent/` (#62, #64) | Annie | Merged |
| Observability, stop switches, alerts, load test | `app/observability/`, `scripts/observability/` (#63 to #65) | Annie | Merged |
| Database, roles, migrations `0001`-`0004`, backup and restore | `compose.yaml` (`db`, `db-tools`), `scripts/db/`, `infra/db/`, `migrations/` (#61, #66) | Shini | Merged |
| Sign-in and provider connections, migrations `0005`, `0006` | `app/auth/` (#59, #69) | Dayana | Merged as **local-only prototypes** |
| **Production sign-in** | branch `hw3-production-auth` (`102dc00`) | Dayana | **Unmerged, no pull request.** Not integrated |
| Shared-contract version check in CI | branch `hw3-contract-conformance-pin` | Dayana | Unmerged (#70 closed). Not integrated |
| Design, contract inventory | `DESIGN.md`, `docs/CONTRACT_INVENTORY.md` (#60, #67) | Shini | Merged |
| Terminal and Slack interfaces | none | Laya | No code on any branch |
| Release, gateway, bootstrap, Terraform | this branch (#68) | Yashwanth | Unmerged |

Branches move. Re-check before acting on this table.

## The fifteen blockers

| ID | Blocker (2026-11-30) | Now | How, or what remains |
| --- | --- | --- | --- |
| B1 | Merge conflicts in `ci.yml`, `requirements.txt` | **Resolved** | Both sides kept; runtime pins moved to `requirements-runtime.txt` |
| B2 | Release image does not build | **Resolved** | Allowlist and `Dockerfile` cover `services/`, `migrations/`, `alembic.ini`, the observability scripts. CI now starts the image |
| B3 | App does not start: dependencies missing | **Resolved** | Nine runtime packages added at the team's pins |
| B4 | `alembic` not on `PATH` | **Resolved** | A command in the image; Shini's scripts run unchanged |
| B5 | Healthy without a usable database | **Resolved** | `GET /health/ready`: database reachable and schema servable. The agent also checks it and its own table. `/health` stays liveness only |
| B6 | No production sign-in | **Built; lab verification pending** | Production Slack sign-in, session cookies, CLI credentials and provider connections are merged (PRs #87, #88, #98) and the gateway lets them through ([contract](HW3-M2-API-CONTRACTS.md#sign-in-through-the-gateway), [checklist](HW3-M2-GATEWAY-AUTH.md)). Nothing is verified against real Slack or a provider until the lab run |
| B7 | Gateway removes `Authorization` | **Resolved at the gateway; the agent's call to the API is open (Annie)** | The gateway forwards a Bearer token only on the routes that use one and never the Basic login. The agent's plain-HTTP call to the API is refused by the API's production origin check ([GATEWAY-AUTH section 4](HW3-M2-GATEWAY-AUTH.md#4-the-agent)) |
| B8 | Development sign-in not refused unless `ENV` is set | **Resolved for releases** | Compose forces `ENV=production`, `AUTH_MODE=session` and local flags off; env files and rendered Compose are checked; a released container answered `401` to `dev:alice`. The application's own default is still `development` |
| B9 | API could not reach the database | **Resolved** | Internal network `docstore-backend`; the database publishes no port |
| B10 | Release tooling manages one service | **Resolved** | API and agent: one digest, replaced, verified and rolled back together |
| B11 | No re-baselining | **Resolved** | `deploy_release.py rebaseline`, naming the evidence it replaces |
| B12 | No schema version, backup or migrate step | **Resolved** | Schema history recorded per release (read from the image, not the manifest); release refused unless the database is at its head; `release_data.sh` backs up and migrates. Additive-only is a review rule, not enforced |
| B13 | Release workflows cannot run; environments unprotected | **Open: owner** | [Facts and prepared steps](HW3-M2-RELEASE-ENGINEERING.md#publishing-and-registering-the-workflows). `main` untouched |
| B14 | Disagreement on agent database access | **Resolved by Shini (#66)** | Agent uses `agent_runs` only, role `docstore_agent`; checked by `scripts/db/health.sh` |
| B15 | Memory limits exceed the VM | **Mitigated, not eliminated** | Limits 512 + 192 + 192 MiB; [measured peaks fit](#resource-consumption). The limits plus the host's own use still exceed 952 MiB, so a simultaneous worst case relies on swap. Not measured on the VM |

### Found during integration, and fixed

- The merged allowlist would have broken the **database tools image**, so backups
  and restores could not run. It now has its own ignore file.
- The alert checker's documented command failed in the container (it could not
  create its history folder).
- Two type errors in Terraform tests from this branch would have failed CI's
  `mypy .`.

### Found, not changed (owners to note)

- Annie: `app/observability/events.py` imports `resource`, so the application and
  its tests cannot be imported on Windows. Linux and CI are unaffected.
- Annie: [OBSERVABILITY.md](OBSERVABILITY.md) step 2 puts the agent in
  `compose.yaml`; it is in `compose.production.yaml`. Alert history in the
  container is lost when a release replaces it.
- Shini: `scripts/db/` assumes the checkout holds `.env` and `db.env`; on the
  host that is `~/sandbox`.

## Changes made to teammates' code

Kept small: the new `app/api/routes/ready.py` and `app/db/schema.py`; one router
line; the agent's `/health/ready` now asks the API's readiness and pings its own
store (`services/agent/app.py`, `store.py`, Annie's). No sign-in, workflow,
approval, provider or observability logic was changed, and no interface was added
for Laya.

## Verification results

[`tests/stack/host/run.sh`](../tests/stack/host/run.sh) runs the releases, end to
end checks and load on a Docker-in-Docker host capped at **952 MiB RAM and 2 GiB
swap**. Summary: [`evidence/stage1f-local.json`](evidence/stage1f-local.json).

**Which run produced what.** The releases and end-to-end results below are from
`run.sh`. It was then stopped, during its load stage, because the workstation ran
low on memory, so **it has not completed as one command**. The load, upload and
alert results are from the same stage scripts run by hand on an identical host
shortly before they were packaged.

**Releases (39 of 39).** Release refused while the env file is still Milestone 1;
Milestone 1 serves with the new file; release refused with no database and with a
schema behind, nothing replaced; first release over the real Milestone 1 image,
external failure, rollback to it with the agent removed; a broken release rolled
back automatically; second release; changed configuration blocked, re-baselined,
released; development token refused; encrypted backup and restore into a separate
database with Shini's scripts; no password or token in release state.

**End to end (49 of 49).** Startup and private ports; `401` without a credential;
the three reads of a review; nothing written before approval; wrong hash refused;
two-user isolation for workflows, proposals and agent runs; approval writes once;
the agent proposes and never writes; one request id across both logs, no token in
them; both stop switches; data and a pending approval survive recreating the
database; database down and API down are reported as not ready and fail clearly.
Sign-in here is development mode: **production sign-in was not verified because
it does not exist yet.**

**Load** (Annie's `load_test.py`): expected 3 min, burst 2 min, overload 1 min.
No 5xx or unanswered request in 2,400 ordinary requests, p95 about 13 ms, 0
cross-user leaks or duplicate runs; in overload 27 of 37 runs got `429` and every
accepted run was correct. Agent samples are too few for its percentiles to be
reliable.

**Alert drill** (run by hand on the same host): `agent_unavailable` fired after
three failed probes and resolved. Dry run: nothing was sent to Slack.

**Publication:** the publish workflow's smoke step, run locally, passed,
including starting the agent. It was not run on GitHub.

### CI on GitHub

On pull request #68 at `ccb9669`, both workflows passed: **Test and Validate**
(partner provenance, tests with Nginx and PostgreSQL 17, Ruff, mypy, image build,
both services' imports, database tools image) and **Terraform and bootstrap
validation**. The live Dropbox conformance job is skipped for this branch.

It failed twice first, on one test from this branch that had never run on GitHub:
it let the workflow step under test write into the runner's own files. CI now
shows failing test names as annotations.

The same local suite, run as a non-root user with PostgreSQL: 1669 passed, 64
skipped, 1 deselected (the Docker context test, which passes as root).

## Resource consumption

Sampled once a second, Linux containers, 16 CPU cores, controlled providers and
model. Peaks are the highest across the runs; the API, swap and host peaks come
from the hand-run load and release stages, as `run.sh` did not reach the uploads.

| | Typical | Peak | Limit |
| --- | --- | --- | --- |
| API | 118 MiB | 329 MiB (150 MiB uploads, two at once) | 512 MiB |
| Agent | 78 MiB | 102 MiB | 192 MiB |
| PostgreSQL | 20 MiB | 39 MiB | 192 MiB (Shini's) |
| One-off release containers | | about 55 MiB | |
| Host anonymous memory, Docker included | | 488 MiB | 952 MiB |
| Swap used | | 135 MiB | 2 GiB |

No restart and no OOM kill. The host's total reached the 952 MiB ceiling, mostly
reclaimable file cache. The idle disposable VM has 664 MiB available with Docker
and Nginx running; the three peaks together are 470 MiB.

**What this does not establish:** capacity on `VM.Standard.E2.1.Micro`. Its CPU is
a small burstable share, so latency and start times will be far worse; real
Dropbox uploads, real providers and a real model were not exercised; Nginx and
image pulls were not part of the measured host. Measure again on the disposable VM.
The rehearsal host ran Compose 5.8.0; the VMs run 5.7.1.

## Outstanding dependencies

| Who | What | Blocks |
| --- | --- | --- |
| Dayana | Production sign-in: merge `hw3-production-auth` or an equivalent, with its deployment review; production provider connections | Any real user |
| Dayana, Annie, Laya, Yashwanth | Which credential clients use, and how the agent and gateway carry it | Agent behind the gateway, CLI |
| Dayana (repository owner) | Environments with reviewers, branch protection, secrets | Publication |
| Team | Review and merge #68; exception to register two workflows on `main` | Publication |
| Annie | Real-model evaluation, with a key and a spending limit | Level 3 evidence, launch |
| Shini or a teammate | Restore rehearsal by someone else; off-host backup destination | Launch |
| Laya | Terminal and Slack clients ([contracts](HW3-M2-API-CONTRACTS.md)) | Level 2 |
| Yashwanth | Certificate renewal confirmed; disposable deployment; keys and spend limit | Deployment |

## Readiness

| | |
| --- | --- |
| Integrated backend builds and runs with its database | **Yes**, locally |
| Image publication | **Code ready; not possible yet:** needs review and merge into `hw3-milestone2`, protected environments and workflow registration |
| Disposable deployment | **Done by hand** later on 2026-12-01, as a [rehearsal](HW3-M2-DISPOSABLE-RUNBOOK.md#rehearsal-record-2026-12-01). It needed two things this stage had not found: a rehearsal mode in the release tooling, and the host's classic [image store](HW3-M2-RELEASE-ENGINEERING.md#the-hosts-image-store) |
| Production deployment | **No.** Sign-in, publication and a rollback rehearsal come first. (Production's image store was migrated to overlay2 on 2026-12-02: [results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md).) |
