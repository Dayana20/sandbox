# HW3 Milestone 2: final release and submission checklist

**Revision 4, 2026-12-02**, reconciled with the deadline evidence at `094560f` and the signed launch decision. Companion to the
[critical-path command sheet](HW3-M2-CRITICAL-PATH.md), [execution runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md) and the
[validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md).

**Source of the requirements.** The assignment sheet is not in the repository. Rows use the identifiers the team's documents
cite (rubric 6.1, 7.3, 8.3, 8.4, 10.1 to 10.7, 16.x and "Level 5" in [LAUNCH-READINESS.md](LAUNCH-READINESS.md),
[OBSERVABILITY.md](OBSERVABILITY.md), [evals](evals/README.md), [AGENT.md](AGENT.md), [CLI README](../clients/cli/README.md)) and
the [readiness mapping](HW3-M2-OPERATIONAL-READINESS.md#11-hw3-requirement-mapping). **Check this list against the sheet before
submitting.**

**Status words.** **Done** = live evidence in the repository. **Partial** = some evidence, gap stated. **Pending** = not started,
not blocked. **Blocked** = waits for the named item. A script, a test or a procedure alone is never **Done**.

## 1. Mandatory requirements

| # | Requirement | Status | What exists | Remaining evidence | Owner | Runbook / matrix |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Working product with real user access** | **Partial** | Sign-in, CLI PKCE, per-user providers, agent origin forwarding, own-Dropbox projects and Trello list choice merged (#87 to #111); production-mode tests with simulated providers | Matrix gate rows on the lab and production | Dayana (validation), Yashwanth (deployment) | 10, 11, 13 |
| 2 | **Official GitHub Release** | **Partial** | Protected publication ran with teammate approval; validation, build, smoke test and registry push succeeded, but the final registry identity check failed, so no validated manifest or GitHub Release exists ([deadline evidence](evidence/release/hw3-m2-release-2026-12-02.md)) | Correct the runner image-identity check, publish a validated manifest, then create the GitHub Release | Yashwanth, approver | 9, 16 |
| 3 | **Immutable deployed image identity** | **Partial** | Rehearsals proved digest/image-ID enforcement; the lab was rebaselined and prepared at the frozen SHA, but no validated publication was deployed; production remained on M1 | Successful publication; lab and production known-good identities equal to its manifest | Yashwanth | 10.8, 13.3; OBS-02 |
| 4 | **Capacity and overload** | **Partial** | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md) (controlled providers, scripted model) | Real model latency and cost on a deployed host (OBS-08); restrictions announced | Yashwanth | OBS-07, OBS-08 |
| 5 | **Independent recovery exercise** | **Done** (closing checks open) | [Shini, 2026-12-02](evidence/recovery/independent-shini-2026-12-02.md): `C_port`, rollback succeeded, known-good unchanged, `IDENTICAL`; outside outage 139.11 s independently observed | Session termination, deployed-host verification, production `/health` after the exercise (runbook 5.5) | Yashwanth | 5 |
| 6 | **Database restoration, RPO and RTO** | **Partial** | Laya's non-author run restored and verified a separate database in 5 s; measured RPO 21 h 25 min 56 s and observed 12 min 54 s API downtime. Promotion failed safely and the service returned on the original data; scripts/runbook were fixed and regression-tested ([record](evidence/recovery/independent-db-restore-laya-2026-12-02.md)) | A non-author repeats the fixed promotion on the lab and records full recovery RTO onto restored data; off-host-copy requirement remains | Yashwanth performs, Shini supports | 5.6 |
| 7 | **Monitoring and alerting** | **Partial** | Metrics, events, status view; one local drill by the author | Drill on a deployed host confirmed by a non-author; status view of the release | Yashwanth; Laya or Dayana confirms | 14.2, 14.3 |
| 8 | **Rollback and stop controls** | **Partial** | Automatic rollback proven independently (row 5); stop switches tested locally | Production rollback identity recorded; stop switches on a deployed host (OBS-05) | Yashwanth | 13.3, 15; OBS-05 |
| 9 | **Two-user demonstration** | **Pending** | Fake-provider and simulated checks | `ISO-01` to `ISO-05`, `ISO-07` with two real users | Dayana | 11, 13.7 |
| 10 | **Staff onboarding instructions** | **Done locally; team review pending** | [Restricted-launch guide](STAFF-ONBOARDING.md): access, test accounts, production login, safe tasks, limits, stop conditions and contacts; linked from README | Dayana confirms availability and contacts before sharing | Laya, Dayana | B-14 |
| 11 | **Known limitations and risks** | **Partial** | Readiness risk register; section 4 below | Update after the release | Team | 4 |
| 12 | Launch criteria, capacity estimate, dependency failures, rollout (10.1, 10.2, 10.4, 10.5) | **Partial** | LAUNCH-READINESS; controlled-provider capacity; dependency tests; real-model evaluation and restrictions | Publish and deploy the release, then execute the restricted rollout and deployed-path measurements | Yashwanth (Annie reviews) | 13.7 |
| 13 | **Launch decision** (10.7) | **Done, conditional** | Whole-team `ready with restrictions` decision signed Dec 2; opening conditions require successful deployment and stage 3 smoke ([decision](LAUNCH-READINESS.md#5-launch-decision-rubric-107)) | Conditions were not met by the deadline, so the actual deadline launch status is `not ready`; re-evaluate after successful deployment | Team | 11.3, 14.4 |
| 14 | SLIs, SLOs, error budget with values; VM section of SLO-RESULTS | **Partial** | Definitions, corrected 5-day budget, local and disposable-VM results, real-model evaluation, conditional recommendation and deadline `not ready` status | Per-probe availability source, post-release VM measurements, deployed status snapshots and launch-week values | Yashwanth | 14.1, 14.3, 14.4 |
| 15 | Agent behaviour and evaluation (7.3, 8.3, 8.4) | **Done** | Dec. 2 re-run for prompt/tools `2026-12-02.1`: 35/35 main cases; targeted Trello-list evaluation 5/5 | Preserve the committed result files and include the measured latency/cost in the submission | Claude; Annie reviews | 14.10 |
| 16 | Product brief | **Done** | Project board, team/partner conversations, scope and evidence limits recorded in the merged brief | Include the merged brief in the submission | Laya | 14.5 |
| 17 | Infrastructure as code, guarded teardown | **Partial** | Terraform docs; `destroy-plan` run | Teardown after the release (`TEARDOWN VERIFIED`) | Yashwanth | [teardown](HW3-M2-DISPOSABLE-RUNBOOK.md#teardown) |
| 18 | Cost evidence | **Pending** | Expected free tier | Cost Analysis after teardown | Yashwanth | readiness operator action 1 |

## 2. Optional: Slack bot (extra credit)

| Item | Status | Needed | Owner |
| --- | --- | --- | --- |
| PR #105 | Open; **changes requested**; migration now `0011` revising `0010` with its own `GRANT DELETE` (head `d48d1e7`) | Review and merge | Laya, Shini |
| Optional gateway routes | Branch `yashwanth-hw3-m2-slack-gateway`, no PR | Review against #105, PR | Yashwanth |
| Release | Not started | A separate publication, lab test and production deployment after the core release | Yashwanth |

The core release does not depend on any of these.

## 3. Release-day gates, in order

- [x] #108 merged (`37f493e`); #111 merged (`cf0c61e`); #113 merged (`3708446`)
- [x] Independent recovery exercise performed and passed (Shini, 2026-12-02)
- [ ] Lab access restored after the address change; local expected CIDR reconciled (runbook 8.1)
- [ ] Exercise closing checks: performer sessions ended, deployed-host verification, production `/health` (5.5, gate G1)
- [ ] Staged lab credentials restored **after** the previous line (8.3)
- [ ] No overlap with `10.254.254.0/29` on either VM; lab gateway address read (8.4)
- [x] #109 and #112 merged
- [x] **Freeze announced** with `RELEASE_SHA`; final frozen deadline candidate `094560f` (9.1)
- [ ] Publication green; manifest checked; package read access confirmed (9.3). Two approved attempts are recorded; neither produced a validated manifest
- [ ] Lab: `rec-s1-deploy-b` rebaselined under the new Compose file and files; migrated to `0010`; published digest deployed and finalized; image ID equals the manifest; trust proof `401 403 403 401` (10, gate G2)
- [ ] Lab gate rows passed (11, gates G3 to G5); go/no-go signed (G10)
- [ ] Production: B-4 keys `same` (12.4, G6); boot-volume backup `AVAILABLE`; M1 inputs saved (12.5, G7)
- [ ] M1 running with the first-deployment file; data stack `0010`; gateway installed (12.6 to 12.8)
- [ ] Fail-closed deployment finalized; trust rebaselined and proven (13.2 to 13.4, G8)
- [ ] Providers one at a time; production gate rows with two users (13.5, 13.7, G9)
- [ ] First production backup and off-host copy (12.9)
- [ ] GitHub Release; freeze lifted (16)

## 4. Known limitations to state in the submission

| Limitation | Mitigation |
| --- | --- |
| Single instance; every release and rebaseline interrupts service (31 s to minutes); a failed rebaseline is an outage until the previous files are restored | Announced windows; automatic rollback on deployment; files saved before every rebaseline |
| Exactly-once execution not claimed | Approval before writes; `uncertain` state reads the provider before retrying; interrupted runs never re-run |
| Real-model first feedback was p95 20.6 s in the earlier evaluation and 4.1 s in the latest 35-run rerun; deployed-path performance remains unmeasured | Retain 20.6 s as the planning figure; measure the deployed path and report both samples |
| Capacity restrictions not enforced by the system | Announced; monitoring; stop switches |
| No alert for database readiness, backup freshness, host memory, disk or TLS expiry | Manual checks |
| Logical daily backups; manual off-host copy | RPO 24 h policy; Laya measured 21 h 25 m 56 s from the available snapshot, but the required off-host copy and full promoted recovery RTO remain unverified |
| Trust by address: the gateway and the agent's fixed `10.254.254.3` may claim HTTPS; the agent relays a claim only for a request its own gateway marked HTTPS, and holds no credential | Exact addresses only; the four-request proof on each host |
| `10.254.254.0/29` is fixed in Compose; a host network in that range blocks the release | Checked on both VMs before deployment |
| Release-rehearsal evidence uses a `localhost:5000` digest; no validated GHCR manifest existed at the deadline | Never deploy the rehearsal image as the release; publish an authorized manifest and prove configuration-image equality on the lab and production |
| Pause files are lost on restart | Environment variable for a lasting pause |
| Google Testing-mode grants may expire after 7 days | Test users only; reconnect |
| DuckDNS, dynamic address, short-lived address certificate | Checked before each window |
| Returning to M1 after the first M2 release is finalized is manual and unrehearsed | Boot-volume backup; legacy image tag |
| Old containerd store retained on production (about 2.4 GiB) | Removal is a separate later decision |
| Production SSH open to the internet with root key login (R-24) | Key-only login |

### Rapid limitations reconciliation

Do not convert a failed or pending mandatory gate into an accepted limitation. Publication identity, authentication,
cross-user isolation, approval-before-write, D1/D2 settlement, recoverable database promotion, immutable rollback and
production health are release gates. Any one pending or failed keeps the recommendation **not ready**. Optional Slack bot work
is outside the core release and must not delay or be included in this reconciliation.

After live validation, update only the rows supported by committed, sanitized evidence. Allowed dispositions are
`closed`, `accepted restriction`, `blocking` and `deferred out of scope`. Every accepted restriction needs its user impact,
mitigation, owner and review date; it cannot waive a security, isolation, approval or rollback requirement.

| Item to reconcile | Deadline disposition | Live evidence / replacement value | Final disposition, owner and review date |
| --- | --- | --- | --- |
| Official publication identity and manifest | **Blocking:** final registry configuration-identity check failed | **PENDING:** successful protected run, non-author approval, immutable manifest, registry digest and configuration image ID | **PENDING** |
| Integrated lab and production deployment | **Blocking:** lab prepared but not deployed; production remained on M1 | **PENDING:** deployed identity equals manifest and known-good record; health/readiness/outside checks | **PENDING** |
| Authentication, two-user isolation and approval boundary | **Blocking:** implemented/simulated; live matrix not run | **PENDING:** required `AUTH`, `ISO` and `PROV` rows; zero cross-user or unapproved effects | **PENDING** |
| D1/D2 interrupted-run and database-outage settlement | **Blocking:** code present; integrated lab evidence absent | **PENDING:** `AGT-03` and `AGT-04`, final states and no rerun/uncertain approved effect | **PENDING** |
| Database restore, off-host copy and promoted recovery | **Blocking:** non-author scratch restore passed; promotion failed safely; fixed path not rerun | **PENDING:** off-host source, corrected promotion, data verification, RPO and full RTO | **PENDING** |
| Deployed observability and operator controls | **Blocking:** deterministic/local evidence only | **PENDING:** VM resources, status, log rotation, non-author alert fire/delivery/clear and lab stop controls | **PENDING** |
| Real-path latency and capacity restrictions | **Accepted only with evidence:** controlled-provider VM capacity passed; real-path sample pending | **PENDING:** valid sample sizes, latency/error/task results and resource measurements | **PENDING** |
| Single-instance release interruption | **Accepted restriction:** 31 s to minutes measured in rehearsal | **PENDING:** observed production deployment interruption and rollback timing | **PENDING** |
| Exactly-once execution not claimed | **Accepted restriction:** approval and uncertainty controls; interrupted runs must never rerun | **PENDING:** live approval/recovery matrix evidence | **PENDING** |
| Monitoring gaps for database, backup, host and TLS | **Accepted restriction only if manual checks are assigned** | **PENDING:** manual check result, owner, cadence and escalation path | **PENDING** |
| Dynamic address/certificate, fixed Compose subnet and pause-file persistence | **Accepted restrictions** | **PENDING:** preflight results and operator acknowledgement | **PENDING** |
| Production hardening debt and retained containerd store | **Deferred after explicit review:** not a waiver for release identity or access controls | **PENDING:** owner and dated follow-up | **PENDING** |

For the final submission, list only limitations that remain after the mandatory gates pass. For each, use:

```text
Limitation: <fact>. Evidence: <repository path>. User impact: <impact>. Mitigation/restriction: <action>. Owner: <name>. Review date: <date>. Launch effect: <accepted restriction or deferred out of scope>.
```

If evidence is absent, write `unverified` and keep the applicable gate blocking; do not infer closure from a healthy smoke test.

## 5. Evidence status at the deadline

| Evidence | Status | File / remaining work |
| --- | --- | --- |
| Exercise closing checks | **Pending** | Add dated lines to `docs/evidence/recovery/independent-shini-2026-12-02.md` after runbook 5.5 |
| Non-author restore, RPO, RTO | **Partial** | [Laya's run](evidence/recovery/independent-db-restore-laya-2026-12-02.md) proves restore integrity and measures RPO, restore time and observed downtime; repeat the fixed promotion for full recovery RTO and use the required off-host copy |
| Publication and manifest | **Partial / failed gate** | [Deadline release evidence](evidence/release/hw3-m2-release-2026-12-02.md) records approved attempts and the identity failure; no validated manifest exists |
| Lab deployment of the published digest | **Pending** | Lab preparation/rebaseline is recorded in the deadline release evidence; published-digest deployment was not reached |
| Production deployment and rebaselines | **Pending** | Deadline evidence records production remained on M1 |
| Matrix results | **Pending** | No live row ran; Result columns remain blank intentionally |
| VM measurements, status view, deployed alert drill | **Partial** | Local/Phase 2 and author alert evidence exist; post-release VM/status and non-author deployed-lab alert drill remain |
| Evaluation re-run | **Done** | `docs/evals/results/` and the evaluation README: 35/35 main, 10/10 targeted Trello-list evaluation |
| Launch recommendation and decision | **Done, then superseded by unmet conditions** | Conditional `ready with restrictions` is signed in LAUNCH-READINESS; SLO-RESULTS and deadline evidence record actual `not ready` because publication/deployment gates were not met |
| Product brief | **Done** | Merged brief included in the submission |
| Staff onboarding review | **Partial** | STAFF-ONBOARDING is complete and linked; Dayana's contact/availability confirmation remains |

No address, key, passphrase, password, token, cookie, plan hash, cloud identifier or raw log in the repository (the raw probe file
`probe-shini.txt` stays with the operator).
