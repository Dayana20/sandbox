# HW3 Milestone 2: final release and submission checklist

Written 2026-12-02 at `721326a`. Companion to the [execution runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md) and the
[validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md).

**Source of the requirements.** The assignment sheet is not in the repository. The rows use the identifiers the team's
documents cite (rubric 6.1, 7.3, 8.3, 8.4, 10.1 to 10.7, 16.x and "Level 5" in [LAUNCH-READINESS.md](LAUNCH-READINESS.md),
[OBSERVABILITY.md](OBSERVABILITY.md), [docs/evals](evals/README.md), [docs/AGENT.md](AGENT.md),
[clients/cli/README.md](../clients/cli/README.md)) and the
[readiness mapping](HW3-M2-OPERATIONAL-READINESS.md#11-hw3-requirement-mapping). **Check this list against the sheet
before submitting.**

**Status words.** **Done** = live evidence exists in the repository for the deployed or lab system. **Partial** = some
evidence, with a stated gap. **Pending** = nothing yet, not blocked. **Blocked** = cannot start until the named item
lands. A script, a test or a written procedure alone is never **Done**.

## 1. Mandatory requirements

| # | Requirement | Status | What exists | Remaining evidence for the highest level | Owner | Runbook / matrix |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Working product with real user access** (signed-in users, their own providers, the agent) | **Blocked** | Code merged for sign-in, CLI PKCE, per-user providers; gateway tested in a real Nginx; production runs M1 | B-1, B-2, B-3 fixed; matrix AUTH, PROV, AGT rows pass on Lab and Prod | Annie (B-1 to B-3), Dayana, Yashwanth | 6, 11; AUTH/PROV/AGT |
| 2 | **Official GitHub Release** | **Pending** | Workflows registered; environments with reviewers; secrets present. No HW3 release, no GHCR package | Publication run, manifest artifact, `gh release create` with the digest and run ids | Yashwanth, approver, Dayana | 8, 13 |
| 3 | **Immutable deployed image identity** | **Partial** | Rehearsal releases on the lab by digest and image ID (manual origin); production identity tooling ready; production store migrated to overlay2 | Production known-good record from the protected workflow: commit, `image_reference@sha256`, image ID equal to the manifest; `build_info` showing the commit | Yashwanth | 11.3; OBS-02 |
| 4 | **Capacity and overload evidence** | **Partial** | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md): declared load passes, knee, admission, uploads (controlled providers, scripted model) | Real model and real providers on the deployed shape (OBS-06, OBS-08); restrictions announced; upload limit enforced or formally accepted (R-2) | Yashwanth, Annie | OBS-06 to 08 |
| 5 | **Independent recovery exercise** | **Pending** | Procedure and evidence template ([readiness section 8](HW3-M2-OPERATIONAL-READINESS.md#8-independent-teammate-exercise-handoff)); author-run experiments ([HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md)) are not independent | A non-author performs the `C_port` scenario; acceptance criteria 1 to 10 recorded | Independent operator; Yashwanth enables | 5 |
| 6 | **Database restoration with RPO and RTO** | **Partial** | Shini's author-run drill (about 11 s to recover, about 1 s data loss, laptop); scratch-restore content check on the lab | A non-author restores from an **off-host** copy; RPO and RTO measured with the method; off-host destination chosen | Shini, a non-author, Yashwanth | 5.6; 10.9 |
| 7 | **Monitoring and alerting** | **Partial** | Metrics, events, operations view in code; one local alert drill by the author | Checker running against the deployed host; a drill by a non-author delivered and cleared (OBS-04); database readiness alert still missing (R-14) | Annie, Yashwanth | 11.8; OBS-01 to 04 |
| 8 | **Rollback and stop controls** | **Partial** | Automatic rollback, interrupted recovery and registry loss exercised on the lab (rehearsal); stop switches tested locally | Production rollback identity recorded (legacy tag, known-good); stop switches exercised on a deployed host (OBS-05); the independent exercise (row 5) | Yashwanth, Annie | 11.9, 12; OBS-05 |
| 9 | **Two-user demonstration** | **Blocked** | Fake-provider isolation checks (0 leaks in 40, 0 unapproved writes in 33) | ISO-01 to ISO-08 with two real users and their own provider accounts, through the CLI and the agent | Dayana, Annie | ISO |
| 10 | **Staff onboarding instructions** | **Pending (no document exists)** | CLI "Getting started"; a blank teammate cold-run table (rubric 6.1) | A short page: how staff get access (allowed workspace, test accounts), `documentagent login` against the domain, what they can try, known limits, who to contact; plus a teammate cold run recorded in the CLI README | Laya, Dayana | B-14 |
| 11 | **Known limitations and risks** stated honestly | **Partial** | Readiness risk register (R-1 to R-26); LAUNCH-READINESS remaining risks | Update after the release: section 4 below, the launch decision line, STATUS with launch-week values | Team | 4 |
| 12 | Launch criteria, capacity estimate, dependency failures, rollout plan (10.1, 10.2, 10.4, 10.5) | **Partial** | Written and partly measured in LAUNCH-READINESS | Real-model rows in 10.2 and 10.4; the rollout executed (11.7) | Annie | 11.7 |
| 13 | **Launch decision** (10.7) | **Pending** | Draft "ready with restrictions"; decision line blank | Signed line naming people and date, after 6B | Team | 9 |
| 14 | SLIs, SLOs, error budget (16.x) with launch-week values | **Pending** | Defined in OBSERVABILITY section 8; STATUS "pending" | Daily `status --window 0 --markdown` snapshots; filled STATUS table | Annie, Yashwanth | OBS-03 |
| 15 | Agent behaviour: asking and cancelling (7.3), improvement round (8.3), injected instruction (8.4) | **Partial** | Documented and evaluated locally ([AGENT.md](AGENT.md), [evals](evals/README.md)) | One live repeat with the real model on the lab (AGT-02, AGT-05) | Annie | AGT |
| 16 | Infrastructure as code, state isolation, guarded teardown | **Partial** | Terraform docs, adoption, disposable lifecycle; `destroy-plan` run | Disposable teardown **after** 6B (`TEARDOWN VERIFIED`) and a Cost Analysis check the next day | Yashwanth | [teardown](HW3-M2-DISPOSABLE-RUNBOOK.md#teardown) |
| 17 | Cost evidence | **Pending** | Expected free tier; no billing data since the lab existed | Cost Analysis screenshot (sanitized) after teardown | Yashwanth | readiness operator action 1 |

## 2. Optional: Slack bot (extra credit)

| Item | Status | Needed | Owner |
| --- | --- | --- | --- |
| PR #105 Slack bot | Open; CI green; changes requested | Renumber its migration to `0011` (revises `0010`) and give `docstore_app` `DELETE` on its replay table in that migration (B-6); review; merge | Laya, Shini |
| Optional gateway routes | Branch `yashwanth-hw3-m2-slack-gateway`, no PR | Review against PR #105 once fixed; PR into `hw3-milestone2` | Yashwanth |
| Release | Not started | A **separate** publication, lab test and production deployment after the core release; never in the same window | Yashwanth |
| Evidence | None | SLK-01, SLK-02 | Laya |

The core release does not depend on any of these. If the Slack work is not ready, it is reported as not done.

## 3. Release-day gates (all must be ticked, in order)

- [ ] Independent recovery exercise accepted; evidence PR merged (runbook 5.4)
- [ ] B-1, B-2, B-3 merged; the two agent `xfail` marks removed; CI green
- [x] #108 merged (2026-12-02, `37f493e`)
- [ ] The runbook PR merged; **freeze announced** with `RELEASE_SHA`
- [ ] Lab on the integrated release; matrix Lab rows passed or exceptions written (runbook 6, 7)
- [ ] Publication run green; manifest checked; read access to the package confirmed (8.4, 8.5; B-13)
- [ ] Published digest deployed on the lab; image ID equals the manifest (9)
- [ ] Go/no-go signed in LAUNCH-READINESS
- [ ] B-4 values confirmed `same` on production (10.4)
- [ ] Boot-volume backup `AVAILABLE`; M1 inputs saved (10.5)
- [ ] M1 running with the dark `.env`; data stack at `0010`; gateway installed (10.6 to 10.8)
- [ ] Address certificate valid beyond the window (10.3; B-15)
- [ ] Dark deployment finalized; known-good equals the manifest (11.2, 11.3)
- [ ] Sign-in rebaselined; proxy proof `401`/`403`/`403` (11.4)
- [ ] Providers turned on one at a time; matrix rows passed (11.5)
- [ ] Two-user rows passed on production (11.7)
- [ ] First production backup and off-host copy verified (10.9)
- [ ] GitHub Release created with the digest; freeze lifted (13)

## 4. Known limitations and outstanding risks to state in the submission

| Limitation | Why it stays | Mitigation in place |
| --- | --- | --- |
| Single instance; every release and rebaseline interrupts service (31 s to minutes) | Class-launch scale | Announced windows; automatic rollback |
| Exactly-once execution is **not** claimed | A crash between a provider write and its record can leave an unrecorded effect | Approval before writes; `uncertain` state reads the provider before retrying; interrupted runs are never re-run |
| Real-model first feedback misses the 5 s target (20.6 s measured on a laptop) | Model latency | Clients show progress (Laya); recorded in SLO-RESULTS |
| Capacity restrictions (10 users, about 5 req/s, 10 MiB files, one large upload) are **not enforced** by the system | No gateway rate or upload limit applied | Announced to users; monitoring; stop switches |
| Database readiness, backup freshness, host memory, disk and TLS expiry have no alert | Not built (R-14, R-23) | Manual checks in the runbook |
| Logical backups only, daily; off-host copy manual | No point-in-time recovery | RPO 24 h stated as policy, measured by the drill |
| Pause files are lost on a container restart | Design of the switch | Use the environment variable for a pause that must survive |
| Google Calendar Testing-mode grants may expire after 7 days | Google policy for unverified apps | Test users only; reconnect |
| DuckDNS and a dynamic address; short-lived address certificate | Free services | Documented recovery; certificate checked before each window |
| Returning to M1 after the first M2 release is finalized is manual and unrehearsed | The release tool only rolls back to the last finalized release | Boot-volume backup; legacy image tag retained |
| Old containerd image store retained on production (about 2.4 GiB) | Kept as the image-store rollback until the M2 release is accepted | Separate approval to remove later; no prune |
| Production SSH open to the internet with root key login allowed (R-24) | Separate hardening task | Key-only login |

## 5. Evidence still to be produced (index)

| Evidence | Produced in | File (to be created) |
| --- | --- | --- |
| Independent recovery exercise | Runbook 5 | `docs/evidence/recovery/independent-exercise-<date>.md` |
| Non-author restore, RPO, RTO, off-host round trip | Runbook 5.6 | `docs/evidence/recovery/database-restore-<date>.md` |
| Lab integrated deployment | Runbook 6 | `docs/evidence/release/lab-integrated-<date>.md` |
| Publication and manifest | Runbook 8 | `docs/evidence/release/publication-<run id>.md` and the manifest JSON |
| Published digest on the lab | Runbook 9 | `docs/evidence/release/lab-published-<date>.md` |
| Production deployment, rebaselines, smoke tests | Runbook 11 | `docs/evidence/release/production-<date>.md` |
| Matrix results | Matrix | The matrix's Result columns |
| Alert drill by a non-author | OBS-04 | `docs/runbooks/observability.md` drill record |
| Launch-week SLO values | OBS-03 | `docs/STATUS.md`, `docs/evidence/observability/status-<date>.md` |
| Staff onboarding | B-14 | A new page linked from README |

All evidence follows the existing convention: no address, key, passphrase, password, token, cookie, plan hash, cloud
identifier or raw log in the repository.
