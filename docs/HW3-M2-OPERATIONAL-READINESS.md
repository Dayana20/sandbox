# HW3 Milestone 2: operational readiness assessment (Phase 4)

Date: 2026-12-01. Author: Yashwanth (infrastructure and release), with an AI assistant. This document only
consolidates. It changes no infrastructure, no application code and no configuration, repeats no experiment and
contacts neither production nor the disposable VM. Every figure comes from a report linked in the
[evidence index](#14-evidence-index); where it did not, it says so.

**Two answers, kept apart** ([section 12](#12-readiness-decision)):

| Question | Answer |
| --- | --- |
| Is the **infrastructure ready to rehearse** the final integrated release? | **Yes, with conditions.** The immutable release, rollback, recovery and capacity behaviour were exercised on the disposable VM with controlled providers and the scripted model. The VM is retained until the final rehearsal is complete |
| Is the **production launch ready**? | **No-go for now.** Production still runs the Milestone 1 application. Authentication, the agent's recovery behaviour (D1), database restoration by someone other than its author, deployed alerting, official image publication and an independent recovery exercise are all unresolved. This document does not declare production readiness. *Update 2026-12-02: the production image store, listed here when this was written, was migrated to overlay2 afterwards ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)); the other items are unchanged.* |

## Contents

1. [Scope, sources and branch dependency](#1-scope-sources-and-branch-dependency)
2. [Infrastructure status](#2-infrastructure-status)
3. [Capacity and launch restrictions](#3-capacity-and-launch-restrictions)
4. [Recovery and failure readiness](#4-recovery-and-failure-readiness)
5. [Security and authentication readiness](#5-security-and-authentication-readiness)
6. [Cost and resources](#6-cost-and-resources)
7. [Operational runbooks and ownership](#7-operational-runbooks-and-ownership)
8. [Independent teammate exercise: handoff](#8-independent-teammate-exercise-handoff)
9. [Staged production rollout](#9-staged-production-rollout)
10. [Risk register](#10-risk-register)
11. [HW3 requirement mapping](#11-hw3-requirement-mapping)
12. [Readiness decision](#12-readiness-decision)
13. [Remaining production blockers, by owner](#13-remaining-production-blockers-by-owner)
14. [Evidence index](#14-evidence-index)

## 1. Scope, sources and branch dependency

**Evidence tags used below.** **Measured**: observed on the disposable VM or locally, with a linked record.
**Verified**: checked against a record or a command's output. **Reported**: stated by an owner or operator, not
re-checked here. **Inferred**: reasoned from configuration, not observed. **Pending**: not done.

**What the disposable VM can and cannot show.** It runs the Milestone 2 stack (API, agent, PostgreSQL) of a
*rehearsal* release with controlled providers, the scripted model, a test certificate and no real users. It
shows how the release machinery, the container limits and the failure handling behave on the production shape.
It does **not** show real Dropbox, Google, Trello or model behaviour, real authentication, or the production host.

**Branch dependency (merge order).**

```text
hw3-milestone2 (e480999)
  ^-- PR #75  yashwanth-hw3-m2-capacity   Phase 2: capacity, disposable verification   (open, CI green, review requested)
        ^-- PR #89  yashwanth-hw3-m2-recovery   Phase 3: recovery testing and closeout  (open, stacked on #75)
              ^-- this branch  yashwanth-hw3-m2-readiness   Phase 4: this document        (not pushed)
```

This branch is based on the head of PR #89 because it cites the Phase 2 and Phase 3 evidence. Merge #75, then
#89, then this one; after each, retarget the next to `hw3-milestone2`. `hw3-milestone2` has moved ahead of this
stack (PRs #71, #72 and #73 and agent changes, 47 files). Facts below about Annie's observability, Shini's database
restore and Dayana's drafts are read from `origin/hw3-milestone2` at `e480999` and from the open draft PRs, **not**
merged into this branch, so the documents they live in are cited, not copied. **Expected conflict:** #75 edited one
row in each of `docs/LAUNCH-READINESS.md` and `docs/SLO-RESULTS.md` (Annie's files); both were edited on
`hw3-milestone2` too, so #75 needs a manual merge there. Keep Annie's text and re-apply the two rows.

**Documents that do not exist where the assignment brief expected them.** `docs/HW3-M2-DOMAIN-HTTPS.md` exists only on
the local, unpushed branch `yashwanth-hw3-m2-domain` (one commit, `0974759`, on top of already-merged work). Its
facts are used below; teammates cannot read it until it is pushed (risk R-25). The assignment text itself is not in
the repository: [section 11](#11-hw3-requirement-mapping) maps the requirement identifiers that the team's own
documents cite, and must be checked against the assignment sheet.

## 2. Infrastructure status

### 2.1 What runs where

| | **Production** | **Disposable `dsa-m2-lab`** |
| --- | --- | --- |
| Purpose | The deployed product, reachable by consumers | Rehearsal of deployment, rollback, recovery and capacity. No production data, state or credentials |
| Application | **Milestone 1 only:** one container, the API, built on the VM from commit `483e58c` (PR #58); up since 2026-11-29, 0 restarts **(read-only host checks, 2026-12-01)** | **Milestone 2 stack:** API, agent and PostgreSQL, rehearsal release B (commit `d932d82f28fe`, image `sha256:175ed1834ec7…`, registry digest `sha256:98a9dfdc2284…`), healthy |
| Not on production | No agent, no PostgreSQL, no `/metrics` (404), no digest-pinned release, no stop switches | Real providers, real model, real sign-in |
| Image provenance | Built on the host from source | Built on a laptop, smoke-tested, pushed to a loopback registry (stopped). `manual_rehearsal` origin; **no GitHub Actions run and no GHCR publication** |
| Image store | **Classic overlay2** since 2026-12-02 15:44 UTC ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)); the original containerd store is **retained**. When this table was written: containerd (Docker 29.9.3), which the release tooling refuses ([R-10](#r-10)) | Classic overlay2, as the tooling requires |
| Terraform | Network and instance adopted into local state on 2026-12-01 (six resources, no change). The host itself (Docker, Nginx, certificates, DNS, cron) is **not** managed | Created through Terraform on 2026-12-01 with its own state folder (six resources) |
| TLS | Let's Encrypt, publicly trusted: a short-lived certificate for the address (ends 2026-12-05 08:19 UTC) and one for `syncflow.duckdns.org` (ends 2027-03-01) | A test certificate; clients verify against the certificate the host published, never the operating system's store |
| Retention | Permanent | **Retained until the final integrated rehearsal is complete**, then destroyed. The recorded date of 2026-12-08 is a tag and a promise, not automatic deletion; it is extended only by an explicit, recorded decision if the rehearsal runs past it |

Do not read this as "production runs Milestone 2". Production has not been deployed with the M2 stack, and no
production configuration was changed in Phases 2 to 4.

### 2.2 Inventory

| Item | Production | Disposable |
| --- | --- | --- |
| Shape | `VM.Standard.E2.1.Micro`, AMD64, 1 OCPU (2 logical CPUs, throttled to a fraction of a core with bursts), cannot be resized | The same shape |
| Memory, swap, disk | 952 MiB usable, 2 GiB swap, 50 GB boot volume (about 40 GB free) | 952 MiB, 2 GiB swap, 48 GiB root disk (42 GiB free) |
| OS and tools | Ubuntu 24.04, Docker 29.9.3, Compose 5.7.1, Nginx 1.24, Certbot 5.10 | The same versions |
| Network | Own VCN, one public subnet, internet gateway. Inbound 22, 80 and 443 from anywhere; port 8000 not opened. Public address **ephemeral** | Own, separate VCN and address range. Inbound 22, 80, 443 from **one operator address only**; nothing else (port 111 listens on the host but is not opened) |
| Gateway | Nginx: TLS 1.2 and 1.3, HTTP redirects to HTTPS, Basic login on everything except `GET /`, `/health`, `/docs`, `/openapi.json` (and `HEAD` on `/` and `/health`), `Authorization` header removed on the way in, 151m body limit, no rate limit | The release's own gateway configuration, the same rules, test certificate |
| Services | One API container on `127.0.0.1:8000` | API `127.0.0.1:8000`, agent `127.0.0.1:8001`, PostgreSQL on an internal-only Docker network; nothing else listens beyond SSH and the gateway |
| Container limits | API 512 MiB | API 512 MiB and 128 processes; agent 192 MiB and 128; PostgreSQL 192 MiB and 64; non-root user 10001 (API, agent); restart `unless-stopped` |
| Application limits | n/a (M1) | One uvicorn worker each; API database pool 3 + 2, 5 s wait; PostgreSQL `max_connections` 25; agent admits 4 runs at once |
| Backup | **One** manual boot-volume backup (before the adoption), no schedule, **restore never tried**; an encrypted host backup on the operator's laptop | `scripts/db/*` safety backup taken and checked by a scratch restore (content only, [section 4](#4-recovery-and-failure-readiness)); key and backups on the VM only |
| Release rollback | Not available: no digest-pinned release has run there | Verified: [section 4](#4-recovery-and-failure-readiness) |

**Terraform ownership and state isolation.** Each environment has its own folder, state and plans outside the
repository (`~/.docstore/…`, on an encrypted drive, one named operator, no shared locking, no second copy
evidenced). The disposable tooling refuses production identifiers, names containing `prod`, any plan that is not
exactly the six expected creates (or deletes), and any plan older than 24 hours or without the approved hash. The
same OCI account and API key manage both environments, so **IAM does not separate them**: the isolation is the
script's, not the cloud's ([runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#how-production-is-kept-out)). Production's notification
topic and its subscription (still `PENDING` when last inventoried) are not in Terraform
([Terraform doc](HW3-M2-TERRAFORM.md#operational-follow-ups)).

**Image store compatibility.** Production's containerd store made the image ID differ from the registry's
configuration digest, which the release tooling's identity check rejects. The disposable VM had to be moved to the
classic store first. **Production was migrated the same way on 2026-12-02** (15:43 to 15:48 UTC; back up, save the image,
change `daemon.json`, restart Docker, reload, verify), without a rollback, inside the 900 s forward budget. The API was stopped for
**277.79 s** (above the 1.5 to 4 minutes this document inferred). Operator-reported, with no observer, and the archive was loaded
twice (both succeeded); the original containerd store is retained. See the [results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md). What is still open: no production
reboot or rollback was exercised, and the release tool has not yet run on the host.

## 3. Capacity and launch restrictions

Source: [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md) (Phase 2, 2026-12-01, release `cb35988`, disposable VM). Every figure
is **measured on the disposable VM with controlled providers (in-memory storage, calendar and tracker) and the
scripted model.** None is a measurement of Dropbox, Google, Trello or a real model, and none should be quoted as
real-provider production performance.

### 3.1 Findings

| Finding | Result |
| --- | --- |
| Declared launch workload (15 min; 10 active users; 5 ordinary requests/s; 2 agent tasks/min) | **Every target met.** 4,500 ordinary requests, **0 failures**, p95 **212 ms**, p99 **391 ms** (via an SSH tunnel from a laptop); **30 of 30** tasks correct, agent p95 1.7 s; **0** cross-user leaks or duplicate runs in 40 checks |
| First bottleneck | **CPU on a throttled host**, in the single API process. Steal is 19% idle, 29% at launch load, 54% at 20 req/s; the API gets 0.5 to 0.7 cores at the knee. Memory, swap, disk, network and PostgreSQL were not the first limit |
| Ordinary API rate | 10 req/s passes every target (p95 205 ms, p99 610 ms); 15 req/s misses (p95 1.2 s); 20 req/s p95 2.0 s. **Ordinary requests have no load shedding:** overload shows as latency, not refusal |
| Agent rate (scripted model) | 48 tasks/min passes, 24 times the declared rate; at 96 the admission limit refuses 17% with `429` and ordinary p95 passes 1 s. A real model changes this |
| Agent saturation and admission | Admission limit of 4 works: accepted tasks all correct (50 of 50 in the overload runs), no run executed twice, 0 5xx. Refusals are slower than documented on this VM (median 0.3 to 0.9 s, p95 up to 10.5 s, against 8 ms on a Mac) because the agent shares the throttled CPU. A retry of an accepted request could be refused `429` at the time of testing; **a fix is on `hw3-milestone2` (`ad6ecb3`, retry looked up before admission) but was not re-measured on the VM** |
| Large uploads | A significant resource risk. 150 MiB alone: footprint 368 MiB of the API's 512, 12 s, and **everyone is slow for about 30 s** (ordinary p95 4.4 s, agent p95 17.2 s, 0 errors). Two at once need 462 MiB; **three need 638 MiB and stalled the host for 16 s** (watchdog stop). An oversize body is received in full before the API's 413 (about 11 s); the gateway refuses at 151m in 0.09 s |
| Recovery after overload | Back to normal in 1.5 to 1.8 s. Four automatic safety stops fired (health probes failing or the host stalling); **no container restarted and none was OOM-killed** in the whole run |
| Resources | Peak container memory over the whole run (page cache included): API 364 MiB of 512, agent 127 of 192, database 61 of 192. Host swap up to 625 MiB; the API keeps about 340 MiB of idle memory in swap after heavy use |

**Limits of the measurement.** One run per step (steal varies 18 to 77% minute to minute); the generator ran on the
VM for the ramps; the combined overload lasted 36 s before the watchdog stopped it; the user count at the knee
(20 to 30) is an estimate; Nginx's cost for ordinary requests, production authentication in the path, real file
sizes and the week-long behaviour of CPU steal are unmeasured. The team's launch targets include a first-feedback
p95 of 5 s, but Annie's real-model evaluation measured **p95 20.6 s** (cost about $0.0006 per task): that target is
**not met with the real model** and is Annie's and Laya's to resolve ([LAUNCH-READINESS.md](LAUNCH-READINESS.md), on
`hw3-milestone2`).

### 3.2 Recommended restrictions, and what the system actually enforces

| Restriction | Recommended (Phase 2) | Enforced by the system today? |
| --- | --- | --- |
| At most 10 simultaneous active users | Yes | **No.** Nothing counts users |
| At most 5 to 6 ordinary requests/s | Yes (half the last passing step) | **No.** No rate limit or load shedding at the gateway or the API |
| Files of 10 MiB or less; one larger upload at a time; nothing above 50 MiB while people use it | Yes | **No.** The API accepts up to 150 MiB, the gateway up to 151m. A gateway limit of 25m and one concurrent upload per client were suggested and **not applied** |
| Keep container limits and `AGENT_MAX_CONCURRENT_RUNS=4` | Yes | **Yes** (compose and code) |
| Agent admission limit | n/a | **Yes:** a fifth concurrent run gets `429` immediately, no queue |
| Per-run limits: 6 model turns, 60 s, 30,000 tokens; 30 s per call | n/a | **Yes** (code) |
| Nothing else on the host (no builds, bulk copies, load tests) | Yes | **No** (procedural) |
| Watch steal, swap (>1 GiB) and available memory (<200 MiB) | Yes | **No.** Host memory and disk alerts are not in the checker (owner: Yashwanth) |
| Pause new agent work, or pause approvals | n/a | **Yes in code** (two switches); tested locally by Annie; **not verified on a deployed host** |
| Test accounts only | Proposed in the team's launch draft | **No** (an access decision) |

### 3.3 Scaling decision

**Retain the current VM for the restricted launch.** Reasons: the declared load passes with about 2 times of margin on
ordinary requests; no container limit was reached except by the three-large-uploads case, which the restriction
forbids; the shape is the free one and both free micro instances are in use, so a larger shape costs money and needs
approval; the shape cannot be resized, so an upgrade is a new host with a new address, DNS update, new certificates
and a data move, a risky change days before a launch; the free ARM shape is not usable because the images are
AMD64. The cost of staying is no headroom for growth, large concurrent uploads or other workloads on the host.

**Proposed conditions that would justify upgrading** (new thresholds, not yet agreed by the team): sustained ordinary
load above 5 to 6 req/s or more than 10 active users; ordinary p95 above 500 ms or p99 above 1 s at the declared
load during launch week; swap above 1 GiB or available memory below 200 MiB for more than 5 minutes; the error
budget exhausted by capacity rather than by faults; a need for concurrent uploads above 10 MiB; or real-provider
measurements showing CPU or memory pressure that the scripted model hid. A second API worker was not tested and is
not recommended without a test.

## 4. Recovery and failure readiness

Source: [HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md) and [docs/evidence/recovery/](evidence/recovery/) (Phase 3, 2026-12-01,
disposable VM only). Experiments were run by **one operator under direction. They are not independent teammate
recovery evidence**, and no database-restoration RPO or RTO was measured by them. Two releases were used: A
(`cb35988e4aac`) and B (`d932d82f28fe`); the two deliberately broken variants are fixtures built from B.

**The single-instance deployment is not zero-downtime.** Replacing the one API and one agent container interrupts
service even when the release succeeds (about 31 s at the gateway in experiment 1), and a failing release keeps the
service down for minutes before the rollback finishes.

### 4.1 Observed results

"Outage" is the first to the last failed probe of the gateway's `/health` from outside (the bound adds one probe
interval each side); "detection" is the durable record's `replacement_started` to `rollback_pending`.

| # | Scenario | Release before / after | Detection | Recovery | Outage seen outside | Data | Result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Successful transition A to B | A / B | n/a | 118.8 s whole deployment; known-good moved only at `finalize` | 30.7 s (31.7 s) | identical | Pass |
| 2 | Failing release (listens on the wrong port) | B / B | **154 s** | rollback 53.2 s from the local image; to verified host 207 s | 188.6 s (189.6 s) | identical | Pass |
| 3 | Deployment process killed 5 s after replacement began | B / B | the operator | `recover` 30.1 s; started 28 s after the kill | 58.4 s (59.4 s) | identical | Pass |
| 4a | Registry down before a deployment | B / B | refused in 6 s | none needed | none | identical | Pass |
| 4b | Registry stopped during a failing release | B / B | 113 s | rollback 54.8 s from the local image | 143.2 s (144.2 s) | identical | Pass |
| 5a | API `kill -9` | B / B | 0 | Docker restart policy, 26.2 s | 25.6 s (26.6 s) | identical | Pass |
| 5b | PostgreSQL stopped 45 s | B / B | readiness `503` at once | ready 7.7 s after start | none at `/health` | identical | Pass |
| 5c | PostgreSQL paused 35 s | B / B | readiness `503` | ready 0.8 s after unpause | none at `/health` | identical | Pass |
| 5d | Agent `kill -9` with runs in flight | B / B | n/a | service back in 15.5 s; **interrupted runs never recovered** | n/a | identical | **D1** |
| 5e | Database stopped with requests and a run in flight | B / B | n/a | ready 0.7 s after start | n/a | identical | **D2, D1** |

Every failed or interrupted release ended on the **exact preceding image** (identity, commit and registry digest
checked), never promoted the failed candidate, and left the baseline rows and canary records identical (revision
0006, 14 tables). Rollbacks used the verified local image; no image was built and none was trusted by tag. The negative case (rollback image missing locally while the registry is down) was verified by nine offline
tests, not live.

### 4.2 Liveness, readiness and the user's journey are different things

| Situation | API and agent liveness (`/health`) | Dependency readiness (`/health/ready`) | A user's journey |
| --- | --- | --- | --- |
| PostgreSQL stopped or paused | `200` throughout | `503 database_unavailable` / agent `not_ready` | **Down.** Workflow requests get `503` (API) or a bare `500` (agent, D2); running agent runs may be left stuck (D1) |
| API process killed | fails for about 26 s | fails | Down for about 26 s |
| Agent process killed | the agent's own fails for about 15 s; the API's is not expected to be affected (not probed separately) | the agent's fails | Agent down; the CLI's direct workflow commands still work |
| Failing release, before rollback | fails | fails | Down for minutes |

**Consequence for alerting.** The checker keys its availability alerts on `/health` (liveness). A database outage
leaves `/health` at `200`, so `api_unavailable` and the availability SLO would **not** record it; only
`api_errors_high` (more than 5% 5xx with at least 20 requests in 5 minutes) could. A database-readiness alert
(`db_up`, `backup_stale`) is on Annie's list and not built ([OBSERVABILITY.md section 10](OBSERVABILITY.md#10-not-done-here-and-who-owns-it),
on `hw3-milestone2`). Risk R-14.

### 4.3 Why measured detection (154 s) exceeded the 90 s readiness timeout

Readiness polling time is not total detection time. In both failing runs the attempt's phase at failure was
`replacement`, so the 90 s readiness loop never ran: `docker compose up` failed first. **Inferred, not observed:**
compose waited for the API's own health check (the agent depends on a healthy API; 20 s start period, 30 s
interval, 3 retries). The extra 41 s of experiment 2 over 4b (about one health interval) is unexplained. It is not
a safety defect: rollback was automatic and the wait is bounded by `--command-timeout`. No change was made to the
deployment mechanism ([details](HW3-M2-RECOVERY.md#why-detection-took-longer-than-90-s)).

### 4.4 Interrupted agent runs and uncertain writes (D1, D2)

After an agent crash, runs stayed `running` indefinitely with no recorded tool calls although their workflows had
been created; a retry returns the stuck run; cancel only sets a flag; nothing sweeps stale runs. A run cannot
legitimately last more than 60 s, so an operator can list and mark rows older than a few minutes `failed` (a
procedure is in the [runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#recovery-procedures-phase-3-2026-12-01)), but this cannot
tell whether an external effect happened. With real providers an interrupted run may have caused one that nothing
records. **Exactly-once execution is not claimed.** I found no sweep or database-error handler in the agent on
`hw3-milestone2` at `e480999`. **D1 and D2 belong to Annie. This document does not accept them on her behalf.**

### 4.5 Evidence attribution corrections (preserved)

Before the Phase 3 closeout fixes, the deployment tool recorded `external_checks: passed_by_protected_workflow` for
checks an operator ran by hand, and the rehearsal manifest tool recorded `smoke_test_result: passed` without
running a smoke test. Both are fixed (PR #89, with tests). Records written during the experiments keep the old
values: the experiments' `external_checks` fields are operator-run checks, and the two broken fixtures' manifests
claim a smoke result they never had. Measurements are unaffected. The "passed" smoke field of release B is true.

### 4.6 Not claimed

No independent teammate recovery. No measured database-restoration RPO or RTO by this work. No zero-downtime. No
real-provider or real-model failure behaviour. No production recovery (production has no digest-pinned release to
roll back to).

## 5. Security and authentication readiness

### 5.1 Verified or measured

| Area | Evidence | Status |
| --- | --- | --- |
| Verified HTTPS domain | `https://syncflow.duckdns.org`: trusted certificate, TLS 1.3, hostname validated, HTTP redirects to HTTPS, 25 of 25 external checks, the IP endpoint kept working (2026-12-01, domain branch) | **Verified** (by the author of the change, from outside) |
| Gateway protection | Nine protected requests (including `//health` and `/%68ealth/provider`) return `401` without a login; the four public `GET`s answer; the same on the disposable gateway in 14 of 14 and 17 of 17 external checks | **Verified**. The one check needing a gateway login (`/health/provider` through the gateway) was not run: [operator action 3](#operator-actions) |
| Private ports | Production: 8000 closed on the domain and the address. Disposable: 8000, 8001, 5432, 5000 closed from outside, no firewall rule for them, listeners only on loopback | **Verified** |
| SSH | Password and keyboard-interactive login off, key login only, on both hosts. Production allows root login **with a key** (one key) and SSH is open to `0.0.0.0/0` (an open hardening decision); about 590 rejected attempts a day. Disposable: from one address only; its SSH key has **no passphrase** and opens only that host | **Verified**; hardening **pending** |
| Secret files | Disposable (checked by the deployed-host verification, 101 checks, 0 failures): runtime, agent, database and gateway password files `ubuntu:600`; login file `root:www-data 640`; TLS key `root:600`; secrets directory `root:711`. Production: not re-checked in Phases 2 to 4 | Disposable **verified**; production **not verified** |
| Runtime restrictions | Non-root user 10001; memory and process limits; secrets mounted read-only; no Docker socket; internal-only database network; log rotation; ports bound to loopback. **Not configured:** read-only root filesystem, dropped capabilities, `no-new-privileges` | Verified; the three missing hardening settings are a gap, not a defect found |
| Immutable image verification | The compose file refuses a tag-only image; the tool checks the manifest, repository allow list, origin, image ID against the registry's configuration digest, platform and smoke result, then the running container; a rollback restores the exact recorded digest | **Verified** on the rehearsal; **not exercised with official GHCR publication** |
| Production isolation | Separate state, network and key; guarded plans; production health checked unchanged after each phase (`/health` ok) | **Verified** (isolation is the script's, not IAM's) |
| Credential and log sanitization | Access log records method, route template, status, duration and request ID, never the query string; uvicorn's own access log is off; events use a field allow list; metric labels are fixed values; repository evidence scanned for addresses and secrets | **Verified** in code and by scan; production logs not re-reviewed |

### 5.2 Authentication integration requirements

Dayana's work is draft PR #87 (`hw3-production-auth`, 38 files, clean, tests reported passing; no deployed or
real-provider verification) and draft PR #88 (provider disconnect and revocation). **Not reviewed for correctness
here, not merged, no authentication flag enabled, and none of it is implemented by this work.** What the
infrastructure must supply once it is accepted:

| Requirement | Today | Needed | Owner |
| --- | --- | --- | --- |
| Production OAuth configuration | None. The production API cannot start with a public origin under the M1 code | `PRODUCTION_SLACK_SIGN_IN=1`, `ENV=production`, `AUTH_MODE=session`, PostgreSQL, `TOKEN_ENCRYPTION_KEY` (separate from the database), session secret of at least 32 characters, allowed workspace IDs, `PRODUCTION_AUTH_ORIGIN` set to the exact HTTPS origin; flags for each provider default to off. Secrets in deployment-managed configuration only | Dayana (code), Yashwanth (secrets on the host) |
| Provider callback registration | Nothing registered | Register the four callbacks on the domain (Slack, Dropbox, Google Calendar, Trello); Google needs a real HTTPS domain and may restrict Testing-mode authorizations to seven days | Dayana |
| Route-specific bearer credential forwarding | The gateway removes `Authorization` on every request | Allow it through only for the routes that the API authenticates itself; **built in PR #103** (the draft's `slack-auth-map.conf` is folded into the one gateway map, and Bearer forwarding is limited to the routes that use it; not yet run on a VM) | Yashwanth, Dayana |
| Browser cookie and CSRF handling | Not forwarded through the gateway for the agent; the agent code on `hw3-milestone2` accepts the session cookie with a CSRF check | Forward cookies and `X-CSRF-Token`; make Nginx overwrite `X-Forwarded-Proto`; trust forwarded headers only from the verified Nginx peer (no wildcard); verify secure cookies. **Gateway and `FORWARDED_ALLOW_IPS` handling built in PR #103; the address and the cookies are verified on the lab** | Yashwanth, Dayana, Annie |
| Agent authentication routes | The agent's `/agent/` route sits behind the Basic login; only `dev:` tokens work end to end | A reviewed route carrying the user's credential to the agent, and the agent's calls to the API using it (the gateway route is built in PR #103; **the agent's calls to the API are refused by the API's origin check: Annie**) | Annie, Dayana, Laya, Yashwanth |
| Legacy shared-credential routes | `/files` and `/workflows/meeting` use the shared Dropbox and calendar credentials | **Keep them behind the gateway login.** The draft's map leaves them protected; verify that no edit to the map exposes them | Yashwanth |
| Database migration 0007 | Production has no database; the disposable stack is at 0006 | `0007` (hashed CLI credentials) must apply cleanly on the target PostgreSQL after `0006`, with the release compatibility identity updated deliberately (`rebaseline` or a normal compatible release), and the restore tools checked against it | Dayana, Shini, Yashwanth |
| Production authentication verification | None. The draft's own checklist leaves deployed verification unticked | Real Slack sign-in, rejected workspace, HTTPS proxy handling, secure cookies, CSRF, logout (browser and CLI independently), expiry, restart persistence, per-user isolation of files, on the disposable VM first | Dayana, with Yashwanth |

Until this lands, the deployed API and agent authenticate users only with development tokens or the shared gateway
login, and every user's review documents use one shared Dropbox account.

### 5.3 Certificate renewal

| Certificate | Evidence | Status |
| --- | --- | --- |
| Production, for the address (short-lived) | Ends 2026-12-05 08:19 UTC. Cron renews three times a day; the first run inside Let's Encrypt's suggested window is about 01:17 UTC on 2026-12-02. A staging dry run succeeded | **Pending: renewal not yet observed** (operator action 2) |
| Production, for the domain | Issued 2026-12-01, ends 2027-03-01; staging dry run succeeded; renewal expected from late January 2027 | **Dry run verified; real renewal not yet due** |
| Disposable | A test certificate valid for the rehearsal; not renewed | n/a (a self-signed test certificate issued for 8 days; an extension past 2026-12-08 also needs a new one) |
| Renewal failure alerting | Host TLS expiry is not in the alert checker | **Pending** (owner: Yashwanth) |

## 6. Cost and resources

| Item | Evidence | Status |
| --- | --- | --- |
| Expected compute and storage cost | Two `E2.1.Micro` instances and 100 of 200 GB of boot storage fit Oracle's Always Free allowance (read 2026-12-01); both free micro instances are in use, so **a third environment or a larger shape is not free** | Expected: none. **Not confirmed by billing** |
| Actual billing | The owner reported $0 to date; the recorded 30-day cost query before the disposable VM existed was 0. **No billing data covers the days since the disposable VM and the Phase 2 and 3 activity** | **Pending** |
| Public IPv4 and other charges | The pricing page states no price for public IPv4 addresses; boot-volume backups (one stored) and egress were not re-checked | **Unverified** |
| Disposable retention | Until the final rehearsal is complete; **2026-12-08** is the recorded date, extended only by an explicit recorded decision. Oracle may reclaim a micro instance idle for 7 days | Open |
| Guarded teardown | Operator ran `destroy-plan` on 2026-12-01: 0 to add, 0 to change, 6 to destroy, all guards passed. Two-step `destroy` with a typed confirmation, then `TEARDOWN VERIFIED`, then a Cost Analysis check the next day. **Not executed** | Ready, not run |
| Cost monitoring | Owner: Yashwanth (tenancy, VM, address, bill). No automated budget alert is evidenced | Manual |

I do not claim zero actual cost. The earlier billing snapshot predates the environment, and "free tier" is an
expectation. Exact operator commands are in [operator action 1](#operator-actions).

## 7. Operational runbooks and ownership

Prefer the linked runbook; this table only says who and when. "Verified" means exercised in this project, on the
stated environment.

| Procedure | Trigger | Owner | Runbook | Verified? | Main limitation |
| --- | --- | --- | --- | --- | --- |
| Normal deployment | A merged, published release | Yashwanth | [DEPLOYMENT.md](DEPLOYMENT.md), [release engineering](HW3-M2-RELEASE-ENGINEERING.md), [rehearsal steps](HW3-M2-DISPOSABLE-RUNBOOK.md#deploying-the-application-by-hand) | Rehearsal only (manual origin) | Never run with official GHCR evidence; production image store unresolved |
| Failed deployment, automatic rollback | Post-deployment readiness or replacement failure | Yashwanth | [Recovery procedures](HW3-M2-DISPOSABLE-RUNBOOK.md#recovery-procedures-phase-3-2026-12-01) | Yes (disposable) | Detection and outage take minutes; run external checks, then `finalize` |
| Interrupted deployment | Process lost, reservation unresolved | Yashwanth | same | Yes (one interruption point) | A second deployment is refused until `recover` |
| Registry unavailable | Registry down | Yashwanth | same | Yes; missing-image case offline only | Rollback needs the verified local image |
| API and agent failure | Container dies | Yashwanth (API), Annie (agent) | [observability runbook](runbooks/observability.md) | API kill and agent kill yes | Agent runs stay stuck (D1) |
| Database unavailable | Readiness `503 database_unavailable` | Shini | [DATABASE-RECOVERY.md](runbooks/DATABASE-RECOVERY.md) | Stop and pause yes (disposable) | No alert on it; agent returns `500` (D2) |
| Restore from backup | Data lost or corrupt | Shini, with Yashwanth | same | Author-run on a laptop; **scratch restore content check on the VM** | **No non-author restore; off-host copy not verified** |
| Interrupted agent-run reconciliation | Run `running` more than a few minutes | Annie | runbook section above | Operator `UPDATE` tried on synthetic data | Cannot tell whether an effect happened |
| Provider failure | `provider_failures` alert | Shini, then the provider's owner | [observability runbook](runbooks/observability.md#provider-failures) | Fake stack only | No real provider tested |
| Excessive traffic and uploads | p95 above target, swap or memory thresholds | Yashwanth | [capacity report](HW3-M2-CAPACITY.md#12-recommended-limits-and-launch-restrictions) | Measured on the VM | No enforced limit or alert |
| Emergency write pause, new-run pause | Wrong writes, model outage | Anyone on the team, then the owner | [observability runbook](runbooks/observability.md), [OBSERVABILITY.md section 7](OBSERVABILITY.md#7-overload-and-stop-controls) | **Locally only** (Annie) | A pause file is lost on restart; **not exercised on a deployed host** |
| Alert investigation and escalation | Any alert | Per rule: Yashwanth, Annie, Shini | [observability runbook](runbooks/observability.md) | One local drill (author-run) | Teammate investigation record blank |
| TLS renewal failure | Expiry within a few days | Yashwanth | [DEPLOYMENT.md](DEPLOYMENT.md#certificate-renewal) (and the domain document, unpushed) | Dry runs only | No expiry alert |
| Disposable teardown | After the final rehearsal is complete (recorded date 2026-12-08, extended explicitly if needed) | Yashwanth | [teardown](HW3-M2-DISPOSABLE-RUNBOOK.md#teardown) | `destroy-plan` only | Needs the OCI passphrase |

## 8. Independent teammate exercise: handoff

**Status (updated 2026-12-02): done.** Performed by Shini on 2026-12-02 with Yashwanth as outside observer; `C_port` rolled back
automatically, known-good unchanged, data `IDENTICAL`, outside outage 139.11 s ([evidence](evidence/recovery/independent-shini-2026-12-02.md)). Three closing checks are
still open: the performer's SSH sessions ending, the deployed-host verification and production `/health` after the exercise
([runbook 5.5](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#55-closing-the-exercise)). The text below is the handoff as written.

The exercise counts only if someone other than the procedure's author performs it. Nothing the
assistant or the author ran counts, and this document is not a record that it happened. Suggested performer: Laya,
Dayana or Shini (any one who did not write the recovery runbook), observed by Yashwanth for access only.

**Scenario (about 30 minutes): a failing release is rolled back automatically.** It is bounded (one outage of a few
minutes on a disposable host), uses fixtures already on the VM and touches no real data. Fall back to experiment 3
(interrupted deployment) only if time allows. The full checklist is in the
[runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#checklist-for-a-teammate-who-runs-this-independently).

**Temporary access** (never share a private key or password): the operator (a) appends the teammate's own **public** SSH
key to the VM's `authorized_keys`, (b) adds the teammate's source address to the disposable security list's
three rules (22, 80, 443; time out otherwise) and removes both afterwards, and (c) lets the teammate read the gateway
password on the VM (`~/rehearsal/gateway-password`, mode 600) without copying it into chat. The laptop-side helper
`scripts/recovery/external.py` resolves the address from the operator's local state, so the teammate uses
`curl --cacert <host-published certificate>` for outside checks, never `-k`.

1. **Safety checks (stop if any fails).** On the VM: `hostname` starts with `dsam2lab` (the VM's own check refuses
   to run elsewhere); `~/recovery/baseline/` exists and `sha256sum -c SHA256SUMS` passes there; `df` and `free` show at
   least 3 GiB disk, 150 MiB available memory, swap under 1.2 GiB; `docker ps` shows exactly three healthy containers.
   The operator first confirms with `disposable.ps1 -Action verify -State deployed` (OCI passphrase) that the host is
   the disposable one, with 0 failures.
2. **Record the start.** `snapshot.py snapshot before --t0 <baseline t0>`; the known-good deployment ID, commit, image
   ID and registry digest; `docker ps` (three containers healthy, restart counts).
3. **Failure.** Start the rehearsal registry; deploy bundle `C_port` with a new deployment ID. Expect
   `rollback_host_verified_pending_external_checks`.
4. **Recovery.** Run the outside checks; `finalize`. Expect `rollback_succeeded`, external verification `passed`,
   candidate outcome `failed`, known-good unchanged.

   *Tooling note.* The VM's checkout is still `d932d82` and its deployment tool predates PR #89's
   `--external-checks-source` option, so omit it there (the repository's `scripts/recovery/common.sh` does this by
   itself). Advancing the checkout is a deliberate operator decision, not part of the exercise: the deployed-host
   verification expects the checkout to be at the release commit and will flag a change.
5. **Verify.** Image ID and registry digest equal to the "before" record; `snapshot.py compare before.json after.json`
   prints `IDENTICAL`; baseline and canary hashes match; three containers healthy.
6. **Restore the environment.** Stop the registry; confirm no override or fault is active. The operator then re-runs
   the deployed-host verification and confirms production `/health` is unchanged.
7. **Measure.** Detection time (`replacement_started` to `rollback_pending`), rollback duration, total recovery,
   the outage seen by an outside prober, and every step the performer had to improvise.

**Evidence template** (a short sanitized file under `docs/evidence/`; no addresses, keys, passwords or raw logs):

| Field | Value |
| --- | --- |
| Performer (not the author) / observer / date | |
| Scenario and starting release (commit, image ID, digest) | |
| Safety checks passed (list) | |
| Detection, rollback, total recovery (s); outage seen outside (s) | |
| Final release identity equals starting identity? | |
| Data comparison result (`IDENTICAL` or differences) | |
| Operator interventions and anything not covered by the runbook | |
| Environment restored and verified? | |
| Pass / fail / not verified, and why | |

## 9. Staged production rollout

**Not executed in Phase 4.** Thresholds marked **T** are the team's, from [LAUNCH-READINESS.md](LAUNCH-READINESS.md)
and [OBSERVABILITY.md](OBSERVABILITY.md); those marked **P** are proposed here and need the team's agreement.

| Step | Gate (all measurable) | Who |
| --- | --- | --- |
| 1. Confirm contributions and approved PRs | #75, #89, this PR, the domain branch, #87 and #88 (if used), Annie's and Shini's work merged to `hw3-milestone2` after a review by someone other than the author (**T**: stage 1, CI green: tests, ruff, mypy, image build, migrations on PostgreSQL 17); D1 decision recorded by Annie (**P**) | Team |
| 2. Resolve the production image store | A written, reviewed migration plan, rehearsed on a disposable host; boot-volume backup and saved image taken first; rollback tested (**P**) | Yashwanth. **Done 2026-12-02** ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)): operator-reported, no observer; the rollback was rehearsed, not exercised on production |
| 3. Backups and rollback targets | Fresh boot-volume backup; encrypted database backup restored by someone other than its author with the content check passing, and off-host copy verified; known-good digest recorded (**P**) | Yashwanth, Shini |
| 4. Production authentication and gateway | Callbacks registered; gateway map reviewed against the legacy routes; secrets installed; checked on the disposable VM first (**P**) | Dayana, Yashwanth |
| 5. Publish the official release | Protected workflows registered, environments and secrets configured, publication run green, manifest digest and smoke result recorded from the workflow, not by hand (**T** for the pipeline; the repository owner configures it) | Dayana, Yashwanth |
| 6. Deploy that release to the disposable VM | Normal deploy then `finalize`: API and agent on the intended image, known-good moved only after verification | Yashwanth |
| 7. Integrated verification | One readiness question and one review preparation (**T**: stage 3), approval and Dropbox verification; two users never see each other's data; failed-release rollback and one process crash repeated on the official image; alert fired and cleared **on the deployed host**; both stop switches exercised on it (**P**) | Annie, Yashwanth, a teammate |
| 8. Go or no-go | A signed entry in LAUNCH-READINESS (the decision line is blank today): ready / ready with restrictions / not ready, agreed by named people. **No-go if any [blocker](#13-remaining-production-blockers-by-owner) is open** | Team |
| 9. Controlled release window | Announced at least an hour before (**T**, error-budget rule); expect about 31 s of interruption for the replacement and longer if the image store is migrated in the same window; boot-volume backup immediately before | Yashwanth |
| 10. Production smoke tests | `/health` and `/health/ready` 200; `docstore_build_info` shows the commit (**T**); outside checks against the gateway; protected routes `401`; one readiness run; alert checker shows nothing firing | Yashwanth, Annie |
| 11. Restricted launch | At most 10 simultaneous users, test accounts only (**T**, draft); files of 10 MiB or less, one larger upload at a time (**P**, from Phase 2); alert checker running | Team |
| 12. Monitor | Ordinary API p95 below 500 ms and p99 below 1 s, unexpected failures below 1%, agent completion p95 below 60 s, correct tasks at least 95%, zero unapproved writes or cross-user reads, availability at least 99% of probes (**T**); also swap below 1 GiB and available memory above 200 MiB, and no run `running` longer than 5 minutes (**P**) | Annie, Yashwanth |
| 13. Pause or roll back | See below | Whoever sees it, then the owner |

**Pause (stop new work, investigate):** any **T** target missed over its window; error budget below 50% or one
incident above 25% (**T**: only fixes and rollbacks deploy); an alert from the six rules; swap above 1 GiB or memory
below 200 MiB for 5 minutes (**P**); a stuck agent run older than 5 minutes (**P**); the model's spending limit reached
(**T**). Use the agent switch for new runs and the write switch for approvals.

**Roll back (previous digest by `scripts/deploy_release.py`):** the post-deployment readiness fails (automatic);
error budget exhausted (**T**); any cross-user read or unapproved write (**T**: hard gate, immediately); 5xx above 1%
over a day or above 5% over 5 minutes (**T**); a failed external check after replacement. A rollback does not undo
documents or events already written.

## 10. Risk register

Severity is mine and is a proposal. Owners are those named in the team's documents. "Blocks launch" is my assessment
for the team to confirm; I do not accept or close any other owner's risk.

| ID | Risk | Sev. | Evidence | Mitigation | Owner | Status | Blocks launch? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R-1 | **CPU throttling** (steal 19 to 65%) caps the single API process at 0.5 to 0.7 cores | High | Measured, [capacity](HW3-M2-CAPACITY.md#9-bottlenecks-in-the-order-they-appeared) | Restricted workload; upgrade conditions in [3.3](#33-scaling-decision) | Yashwanth | Open, accepted for a restricted launch only | No, with restrictions |
| R-2 | **Large uploads** slow everyone for about 30 s; three at once stall the host | High | Measured | Gateway limit and per-client concurrency are recommended, **not applied**; 10 MiB guidance | Yashwanth (gateway), Shini (API) | Open | **Yes**, unless the restriction is enforced or accepted as procedural |
| R-3 | **No load shedding** on ordinary requests: overload becomes latency up to 20 s | Medium | Measured | Gateway `limit_req` or an API limit (suggested) | Shini (API), Yashwanth | Open | No at 5 req/s |
| R-4 | **Agent admission retry ordering** and slow refusals on the throttled host | Low | Measured; the retry fix is `ad6ecb3` on `hw3-milestone2` | Re-measure on the VM after the merge | Annie | Fixed in code, **not re-measured** | No |
| R-5 | **D1: interrupted agent runs stay `running` indefinitely** | **High** | Measured live; no sweep found on `hw3-milestone2` | Operator reconciliation procedure (cannot show whether an effect happened); a startup sweep and retry/cancel behaviour need a design decision | **Annie** | **Unresolved. Owner's decision needed before launch** | Owner to decide; **not accepted here** |
| R-6 | **D2: bare agent `500` during a database failure** | Medium | Measured live | JSON dependency error as the API does | Annie | Unresolved | Owner to decide |
| R-7 | **Real-provider and real-model performance unverified**; first-feedback p95 20.6 s against the 5 s target | High | [capacity section 13](HW3-M2-CAPACITY.md#13-what-is-measured-estimated-and-unverified); Annie's evaluation | Measure through the real providers on the disposable VM; show progress in clients | Annie, Laya, Yashwanth | Open | **Yes** (target missed) |
| R-8 | **Single-instance deployment** interrupts service on every release and for minutes on failure | Medium | Measured (31 to 189 s) | Announce windows; accept for the class launch | Yashwanth | Accepted limitation | No |
| R-9 | **Interrupted deployment** needs an operator to run `recover`; one interruption point exercised | Medium | Measured | Runbook; independent exercise | Yashwanth | Open | No |
| R-10<a id="r-10"></a> | **Production Docker image store** (containerd) makes every official release fail identity checks | High | Observed on production, 2026-12-01 | Rehearsed migration with rollback, in a window | Yashwanth | **Resolved 2026-12-02** ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)): overlay2, digest `sha256:40a35438…`, outage 277.79 s. The release tool's first run on the host is still to come | No |
| R-11 | **Authentication and gateway integration**: callbacks, bearer and cookie forwarding, agent route, legacy routes | High | #87 and #88 drafts, unverified | [5.2](#52-authentication-integration-requirements) | Dayana, Yashwanth, Annie | Draft PRs | **Yes** |
| R-12 | **Migration 0007 compatibility** with the deployed schema and the restore tools | Medium | In #87, applied only on test databases | Apply on the disposable VM; confirm backup and restore at 0007 | Dayana, Shini | Open | **Yes**, if #87 is used |
| R-13 | **Database restoration evidence**: author-run laptop drill, a scratch restore content check on the VM, **no non-author restore, no off-host copy verified, no RPO/RTO from this work** | High | [Shini's evidence](evidence/phase3-db-recovery.json) (on `hw3-milestone2`), [safety backup](evidence/recovery/safety-backup.json) | A teammate restores from an off-host copy and records it | Shini, Yashwanth | **Pending** | **Yes** |
| R-14 | **No alert on database readiness**: `/health` stays `200` during a database outage | Medium | Measured (5b, 5c) | `db_up` and `backup_stale` rules; probe `/health/ready` | Annie, Shini | Open | No |
| R-15 | **Independent teammate recovery evidence** | High | [Shini, 2026-12-02](evidence/recovery/independent-shini-2026-12-02.md) | [Section 8](#8-independent-teammate-exercise-handoff) | A teammate; Yashwanth enables | **Done 2026-12-02** (`C_port`, pass); three closing checks open (section 8) | No, once the closing checks pass |
| R-16 | **Alert delivery and clearing** proven once, locally, by the runbook's author; not on the deployed host; teammate investigation record empty | Medium | [drill record](runbooks/observability.md#drill-record-nov-30-2026), 2026-11-30 | Run the checker on the VM and repeat the drill, performed by someone else | Annie, a teammate | Partially verified | **Yes** for deployed alerting |
| R-17 | **Emergency stop controls** tested locally and in unit tests, not on a deployed host | Medium | [SLO-RESULTS](SLO-RESULTS.md) (stop switch), tests | Exercise both switches during the integrated verification | Annie, Yashwanth | Implemented, not verified deployed | **Yes** (a launch stop action) |
| R-18 | **Dynamic public IP and DuckDNS**: an instance replacement or IP change breaks the domain and the IP certificate; the record is updated by hand; DuckDNS has no SLA | Medium | Domain document (unpushed) | Reserved IP is a separate decision; documented recovery | Yashwanth | Open | No for a one-week class launch |
| R-19 | **Disposable ingress is pinned to one operator address**; if it changes, SSH and the gateway time out | Low | [runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#when-your-address-changes-manual-change-2026-12-01) | Edit three rules; the teammate exercise needs the same | Yashwanth | Known | No |
| R-20 | **Certificate renewal** of the short-lived address certificate unverified | High | [5.3](#53-certificate-renewal) | Check after 01:17 UTC on 2026-12-02; manual renewal steps exist | Yashwanth | **Pending** | No if renewed; the address endpoint expires 2026-12-05 |
| R-21 | **GHCR publication identity**: protected environments and teammate approval worked; validation, build, smoke test and push succeeded, but the final registry configuration-digest check failed, so no validated manifest or official release exists | High | [Deadline release evidence](evidence/release/hw3-m2-release-2026-12-02.md) | Correct the runner image-store identity check, republish, validate the manifest, then deploy it | Yashwanth, approver | **Open; failed release gate** | **Yes** |
| R-22 | **Historical PR review queue** from Dec 1 is superseded for the core release: the required core work was integrated and frozen for the Dec 2 publication attempts; optional Slack work remains outside this release | Medium | Frozen-SHA and merged-PR record in the [deadline release evidence](evidence/release/hw3-m2-release-2026-12-02.md) | Keep optional work out; new fixes still require normal review | Team | Closed for the frozen core candidate | No; publication and live gates remain separate blockers |
| R-23 | **Real alerting for the host**: memory, disk and TLS expiry are outside the checker | Medium | [OBSERVABILITY.md](OBSERVABILITY.md) section 6 | Add host thresholds | Yashwanth | Open | No |
| R-24 | **Production hardening**: SSH open to the internet; root key login; no scheduled boot-volume backup; Terraform state on one machine; notification subscription `PENDING`; read-only rootfs and capability drops not set | Medium | Audit and Terraform docs | Separate hardening tasks | Yashwanth | Open | No |
| R-25 | **Domain and certificate configuration exists only on the host and an unpushed local commit** (not reviewable, drift risk) | Medium | `yashwanth-hw3-m2-domain` | Push and open a PR into `hw3-milestone2` | Yashwanth | Open | No, but fix before the release window |
| R-26 | **Per-user provider isolation is implemented and simulated, not verified live**: production-mode workflows use the signed-in user's connections and refuse shared fallback, but the integrated release was not deployed and the two-user matrix did not run | High | LAUNCH-READINESS section 5; production-workflow and auth tests; deadline release evidence | Deploy the validated release and pass `ISO-01` to `ISO-05`, `ISO-07` and `PROV-08` with two test users | Dayana | Implemented; live gate pending | **Yes** |

## 11. HW3 requirement mapping

The assignment sheet is not in the repository. These rows use the identifiers the team's own documents cite
(rubric 10.1 to 10.7 in [LAUNCH-READINESS.md](LAUNCH-READINESS.md), 16.1 to 16.4 and "Level 5" in
[OBSERVABILITY.md](OBSERVABILITY.md), the Level 5 game-day rule in the [runbook](runbooks/observability.md)) plus the
topics Phase 4 names. **Check the list against the assignment sheet.** Statuses: **V** verified, **I** implemented
but not verified, **P** partially verified, **Pending**, **N/A**.

| Requirement | Status | Evidence | Pending: owner and minimum remaining work |
| --- | --- | --- | --- |
| Launch criteria: audience, traffic mix, targets with reasons (10.1) | **V** (documented) | LAUNCH-READINESS section 1 | None. The first-feedback target is missed with the real model (R-7) |
| Capacity estimate across the request path (10.2) | **P** | Annie's estimate; Phase 2 measured on the OCI shape with controlled providers | Annie, Yashwanth: measure through real providers on the disposable VM |
| Capacity measured on the deployed shape | **P** | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md): controlled providers, scripted model, override stack, no real authentication | Re-run the read-only scenarios through the gateway with real sign-in on the official image |
| Dependency-failure predictions and tests (10.4) | **P** | Storage and model failures on the fake stack (Annie); database, API, agent and registry failures on the OCI VM (Phase 3) | Annie: real-provider failure; the agent's behaviour (D1, D2) |
| SLIs, SLOs, error budget (16.x) | **V** (defined); **Pending** (launch-week values) | OBSERVABILITY section 8; STATUS shows "pending" | Annie, Yashwanth: collect launch-week availability and latency |
| Observability: metrics, events, operations view | **I** | Code and tests; measured locally and by the Phase 2 load runs | Yashwanth: install and read them on the deployed host |
| Alerts, delivery and clearing (16.x) | **P** | One local drill, delivered and cleared, receipt confirmed by a teammate; unit tests | Annie, a teammate: checker on the VM and a drill by a non-author |
| Stop controls (10.5) | **I** | Local test, unit tests | Annie, Yashwanth: exercise on the deployed host |
| Staged rollout plan and stop action (10.5) | **P** | LAUNCH-READINESS section 4 and [section 9](#9-staged-production-rollout) here | Team: approve criteria; execute |
| Release engineering: immutable images, rollback, interrupted recovery | **V** on the rehearsal | [HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md) | Yashwanth: repeat with an official GHCR image; resolve the production image store |
| Independent game day / recovery performed by another teammate | **V** (2026-12-02) | [Shini's exercise](evidence/recovery/independent-shini-2026-12-02.md) | Closing checks (section 8); Annie's drill row is separate |
| Backup and restoration | **P** | Laya's non-author run restored and verified the snapshot, measured RPO and observed downtime; promotion failed safely, then the scripts/runbook were fixed and regression-tested | A non-author: repeat fixed promotion on the lab from the required off-host copy and record full recovery RTO |
| User-data correctness and isolation | **P** | 30 of 30, 0 leaks (Phase 2); 0 unapproved writes in 33 checks (Annie); rows preserved through every Phase 3 failure | Dayana, Annie: per-user provider connections and real providers |
| Infrastructure as code, state isolation, guarded teardown | **V** | Terraform docs; runbook; the operator's `destroy-plan` | Yashwanth: destroy the VM after the exercises |
| Cost evidence | **Pending** | Section 6 | Yashwanth: Cost Analysis on 2026-12-02 and after teardown |
| Launch decision (10.7) | **V** (conditional decision); deadline launch **not ready** | Whole team signed `ready with restrictions` on Dec 2, conditional on deployment and stage 3 smoke; deadline evidence records those conditions were not met | Re-evaluate only after a validated publication, deployment and live gates |
| Zero-downtime deployment, multi-instance availability | **N/A** | Single-instance by design for a class launch; not claimed | Revisit only if the launch grows |

## 12. Readiness decision

### Infrastructure rehearsal readiness: ready, with conditions

The release mechanism, rollback paths, interrupted-deployment recovery, registry loss, process and dependency
failures and capacity were exercised on the production shape with measurements and preserved data. The disposable VM
is healthy on rehearsal release B. **Conditions:** retain the VM until the final rehearsal is complete, and
extend the recorded 2026-12-08 date only by an explicit, recorded decision if the rehearsal goes beyond it; treat everything as controlled-provider evidence; run the independent teammate
exercise and the official-image rehearsal there before production.

### Final production launch readiness: not ready (no-go for now)

Not because an infrastructure experiment failed, but because the mandatory release and live gates remain unresolved.
The publication run built, smoke-tested and pushed an image but failed its final registry identity check, so there is
no validated manifest or official release; production therefore still runs M1. Per-user provider isolation is
implemented and simulated, but the two-user live matrix has not run. D1 and D2 settlement code has not been exercised
on the integrated lab. Alerting and stop controls remain unproven on a deployed host. Shini completed the independent
recovery exercise with three closing checks outstanding; separately, Laya restored and verified a database snapshot,
but promotion failed safely, the required off-host-copy evidence is absent, and the corrected promotion path still
needs a non-author rerun for full recovery RTO. The latest real-model rerun met the 5 s target, but the earlier 20.6 s
p95 remains the planning figure until a deployed sample exists. Certificate renewal is unverified. **This turns into
"ready with restrictions" only when the blockers in the next section are closed and the team signs a new decision
line.** Passing infrastructure experiments does not make the product launch-ready.

## 13. Remaining production blockers, by owner

| Owner | Blocking work |
| --- | --- |
| **Yashwanth** | Production image-store migration: **done 2026-12-02**; verify certificate renewal; push the domain branch and PR; run the alert checker and host checks on the deployed VM; enforce or formally accept the upload and rate restrictions at the gateway; first official publication and disposable deployment with Dayana; cost verification; extend the disposable VM's recorded date only by an explicit decision |
| **Dayana** | Review and finish #87 and #88; callbacks and provider configuration; gateway map review; migration 0007; repository environments, protections and workflow registration for publication |
| **Annie** | Decide D1 and D2; verify the retry fix and admission behaviour on the VM; real-model latency against the 5 s target; run an alert drill with a non-author; exercise the stop switches on the deployed host; collect launch-week SLO values |
| **Shini** | Database restore by a non-author from an off-host copy with RPO and RTO; backup freshness probe; migration 0007 with the restore tools |
| **Laya** | Client progress display; a teammate-run investigation record; CLI and Slack integration with the production credential |
| **A teammate (not the author)** | ~~The independent recovery exercise~~ done by Shini, 2026-12-02 ([section 8](#8-independent-teammate-exercise-handoff)) |
| **Team** | Review order and merges; the go/no-go signature; agree the proposed thresholds marked **P** |

### Operator actions

These need the owner's own terminal; the assistant cannot supply credentials and ran none of them.

1. **Billing verification (OCI passphrase; read-only: lists, gets and a cost query).** On 2026-12-02 or later, so the
   30-day window covers 2026-12-01 (it ends at the previous midnight UTC). Do not paste identifiers or output into
   chat or the repository. Also open Cost Analysis in the console, grouped by service, and look for any public IP or
   backup line items; this command does not itemize them.

   ```powershell
   $env:PYTHONUTF8 = '1'
   $env:OCI_CLI_PASSPHRASE = Read-Host 'OCI key passphrase'    # typed by you, never stored
   python -I .\infra\terraform\scripts\disposable\disposable_checks.py --name m2-lab capacity
   Remove-Item Env:OCI_CLI_PASSPHRASE
   ```

   It prints "recorded cost, last 30 days" next to the allowance check. **Pending.**
2. **Production certificate renewal (read-only), after 01:17 UTC on 2026-12-02.** Over your usual SSH session to
   production: `sudo /opt/certbot/bin/certbot certificates` and
   `sudo tail -n 40 /var/log/letsencrypt/letsencrypt.log`. The address certificate must show an expiry later than
   2026-12-05. If it did not renew, follow the renewal recovery in [DEPLOYMENT.md](DEPLOYMENT.md#certificate-renewal)
   before 2026-12-05. **Pending.**
3. **Gateway login check.** `curl -i -u <your login> https://syncflow.duckdns.org/health/provider` should answer
   `200`, and `401` without `-u`. **Pending.**
4. **Push the domain branch** (`yashwanth-hw3-m2-domain`, one commit) as its own PR into `hw3-milestone2`, after you
   review it. Nothing was pushed from this branch.

### Rapid operational-readiness evidence insertion

Populate this table only from sanitized, committed evidence after an authorized deployment. Do not replace the
deadline evidence or mark a gate passed from a verbal report. Every mandatory row needs the exact immutable release
identity, UTC interval, named operator, repository-relative evidence path and—where specified—an independent verifier.
Never record hosts, credentials, cookies, tokens, user identifiers, provider content, request file paths or raw logs.
The executable commands, expected results, failure stops and capture locations are in
[HW3-M2-CRITICAL-PATH.md](HW3-M2-CRITICAL-PATH.md), the [final execution runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md)
and the [validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md). SLO values and resource measurements go in the
[rapid SLO insertion block](SLO-RESULTS.md#rapid-live-result-insertion), not in this table.

| Mandatory gate | Current evidence | Live result to insert | Evidence / independent check | State |
| --- | --- | --- | --- | --- |
| Authorized candidate and approval | Frozen deadline SHA recorded; conditional team decision did not open launch | `commit=<full SHA>; approval=<run/check>; UTC=<...>` | Publication summary; approver was not the change author | **PENDING NEW RELEASE** |
| Official publication identity | Build, smoke and push succeeded; final configuration-digest identity check failed | `manifest=<path>; registry digest=<...>; image ID=<...>; config identity=pass` | Successful protected publication run and committed manifest | **BLOCKING** |
| Lab preflight and immutable deployment | Lab was prepared, but no validated published digest was deployed | `preflight=pass; deployed identity=<...>; known-good=<...>` | Deploy summary; API and agent `build_info`; manifest equality | **BLOCKING** |
| Lab health, readiness and gateway | Not run on the integrated release | `health=<codes>; readiness=<codes>; gateway checks=<pass/fail>` | Sanitized command output and matrix rows | **BLOCKING** |
| Authentication and two-user isolation | Implemented and simulated; live matrix pending | `AUTH=<rows>; ISO-01..05=<verdicts>; ISO-07=<verdict>; PROV-08=<verdict>` | Two-user matrix; zero cross-user reads/writes; independent reviewer | **SECURITY STOP UNTIL PASS** |
| Approval boundary and correct provider effect | Local/deterministic evidence only | `unapproved effects=0; approved effect count=<...>; correct account=<pass/fail>` | Proposal/workflow evidence plus sanitized account-level verification | **SECURITY STOP UNTIL PASS** |
| Observability and operator controls | Local tests and earlier local drill; deployed evidence pending | `OBS-01..05=<verdicts>; OBS-07..09=<verdicts>` | SLO results, status snapshot, non-author alert receipt and matrix | **BLOCKING** |
| Log rotation and sanitization | Configuration/tests verified; deployed rotation pending | `rotation=<pass/fail>; prohibited fields found=<0/...>` | Sanitized config/output; never commit raw logs | **PENDING LIVE** |
| D1 and D2 recovery (lab only) | Settlement code merged; no integrated live result | `AGT-03=<verdict>; AGT-04=<verdict>; final run states=<...>` | Matrix rows; no rerun or uncertain approved effect | **BLOCKING** |
| Database restore and promotion | Non-author scratch restore/verification passed; promotion failed safely; fixes tested locally | `off-host copy=<pass/fail>; restore=<s>; promotion=<pass/fail>; full RTO=<...>; RPO=<...>` | Non-author rerun of corrected path; restored-data verification | **BLOCKING** |
| Rollback readiness | Rehearsal rollback passed; official-image and production known-good identity pending | `previous identity=<...>; rollback trigger=<...>; final identity=<...>; data preserved=<pass/fail>` | Deploy/recover summary; identity equality; approval and DB volumes unchanged | **BLOCKING** |
| Production deployment and smoke | Production remains M1 | `deployment=<pass/fail>; internal/external checks=<pass/fail>; signed-in smoke=<pass/fail>` | Authorized manifest, production summary and matrix `OBS-09`; no production chaos/load | **BLOCKING** |
| Final decision | Deadline status is `not ready` | `decision=<ready/restricted/not ready>; restrictions=<...>; signers/date=<...>` | Attributable team decision after every blocking row is reconciled | **NOT READY** |

Mandatory stop rules remain unchanged: any identity mismatch, cross-user access, unapproved provider effect, failed
readiness check, uncertain write, unsuccessful rollback, missing approval or missing attributable evidence is a no-go.
Lab destructive checks are exclusive and sequential. Production validation is read-only except for the explicitly
approved signed-in smoke journey; never run overload, dependency injection, stop-switch, D1 or D2 exercises there.

## 14. Evidence index

| What | Where |
| --- | --- |
| Capacity report and raw results | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md), [docs/evidence/capacity/](evidence/capacity/) |
| Recovery report, per-experiment record, baseline, timelines, safety backup | [HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md), [docs/evidence/recovery/](evidence/recovery/) |
| Disposable environment, runbook, recovery procedures, teammate checklist, teardown | [HW3-M2-DISPOSABLE-RUNBOOK.md](HW3-M2-DISPOSABLE-RUNBOOK.md), [phase 1](evidence/phase1-disposable-deployment.json), [phase 2D](evidence/phase2d-disposable-environment.json) |
| Release engineering, Terraform, infrastructure audit, integration, adoption | [release](HW3-M2-RELEASE-ENGINEERING.md), [Terraform](HW3-M2-TERRAFORM.md), [audit](HW3-M2-INFRASTRUCTURE-AUDIT.md), [integration](HW3-M2-INTEGRATION.md), [adoption](HW3-M2-ADOPTION-RUNBOOK.md) |
| Deployment, observability, launch readiness, SLO results, status | [DEPLOYMENT.md](DEPLOYMENT.md), [OBSERVABILITY.md](OBSERVABILITY.md), [LAUNCH-READINESS.md](LAUNCH-READINESS.md), [SLO-RESULTS.md](SLO-RESULTS.md), [STATUS.md](STATUS.md) (the last four are newer on `hw3-milestone2`) |
| Database design and recovery | [HW3-M2-DATABASE.md](HW3-M2-DATABASE.md), [DATABASE-RECOVERY.md](runbooks/DATABASE-RECOVERY.md) |
| Alerts and drills | [runbooks/observability.md](runbooks/observability.md) |
| Domain and HTTPS | `docs/HW3-M2-DOMAIN-HTTPS.md` on the unpushed local branch `yashwanth-hw3-m2-domain` (`0974759`) |
| Draft authentication | PRs #87 and #88 and `authentication.md` on `hw3-production-auth` |

**Conventions kept.** No address, key, passphrase, password, Terraform state, plan hash or cloud identifier appears
in this document. Raw logs stay outside the repository. Measured values are never presented as real-provider
production performance, and no experiment was repeated for this document.
