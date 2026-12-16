# HW3 Milestone 2: final release and submission checklist

**Revision 2, 2026-12-02**, at `3708446`. Companion to the [execution runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md) and the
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
| 2 | **Official GitHub Release** | **Pending** | Workflows registered; protected environments; secrets | Publication run, manifest, `gh release create` with digest and run ids | Yashwanth, approver | 9, 16 |
| 3 | **Immutable deployed image identity** | **Partial** | Lab rehearsal releases by digest and image ID; production on overlay2 | Production known-good from the protected workflow equal to the manifest; lab image ID equal to the manifest (D-4) | Yashwanth | 10.8, 13.3; OBS-02 |
| 4 | **Capacity and overload** | **Partial** | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md) (controlled providers, scripted model) | Real model latency and cost on a deployed host (OBS-08); restrictions announced | Yashwanth | OBS-07, OBS-08 |
| 5 | **Independent recovery exercise** | **Done** (closing checks open) | [Shini, 2026-12-02](evidence/recovery/independent-shini-2026-12-02.md): `C_port`, rollback succeeded, known-good unchanged, `IDENTICAL`; outside outage 139.11 s independently observed | Session termination, deployed-host verification, production `/health` after the exercise (runbook 5.5) | Yashwanth | 5 |
| 6 | **Database restoration, RPO and RTO** | **Partial** | Shini's author-run drill; lab scratch-restore content check | Non-author restore from an off-host copy with RPO and RTO | Yashwanth performs, Shini supports | 5.6 |
| 7 | **Monitoring and alerting** | **Partial** | Metrics, events, status view; one local drill by the author | Drill on a deployed host confirmed by a non-author; status view of the release | Yashwanth; Laya or Dayana confirms | 14.2, 14.3 |
| 8 | **Rollback and stop controls** | **Partial** | Automatic rollback proven independently (row 5); stop switches tested locally | Production rollback identity recorded; stop switches on a deployed host (OBS-05) | Yashwanth | 13.3, 15; OBS-05 |
| 9 | **Two-user demonstration** | **Pending** | Fake-provider and simulated checks | `ISO-01` to `ISO-05`, `ISO-07` with two real users | Dayana | 11, 13.7 |
| 10 | **Staff onboarding instructions** | **Done (page); live walk-through after the deploy** | [GETTING-STARTED.md](GETTING-STARTED.md) (#131, #135): sign-in, the three connections, a sample task, the CLI, limits, problems; linked from README and the CLI README | One person follows it on the deployed product | Shini, Laya | B-14 |
| 11 | **Known limitations and risks** | **Partial** | Readiness risk register; section 4 below | Update after the release | Team | 4 |
| 12 | Launch criteria, capacity estimate, dependency failures, rollout (10.1, 10.2, 10.4, 10.5) | **Partial** | LAUNCH-READINESS | Real-model rows; the rollout executed | Yashwanth (Annie reviews) | 13.7 |
| 13 | **Launch decision** (10.7) | **Done** | [LAUNCH-READINESS.md, section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107) (#130): ready with restrictions, agreed by the team on Dec 2; opens after the deploy and the stage 3 smoke test | — | Team | 11.3, 14.4 |
| 14 | SLIs, SLOs, error budget with values; VM section of SLO-RESULTS | **Pending** | Definitions; Dec 1 VM baseline | VM measurements after the release; status snapshots; launch recommendation | Yashwanth | 14.1, 14.3, 14.4 |
| 15 | Agent behaviour and evaluation (7.3, 8.3, 8.4) | **Done** | [Re-run for prompt and tools `2026-12-02.1`](evals/README.md#re-evaluation-after-pr-111-dec-2-2026) (#116): 35/35, plus the targeted Trello list evaluation 10/10 | — | Yashwanth (key holder; Annie reviews) | 14.10 |
| 16 | Product brief | **Done** | [PRODUCT-BRIEF.md](PRODUCT-BRIEF.md) (#117): no `TO FILL` left | — | Laya | 14.5 |
| 17 | Infrastructure as code, guarded teardown | **Partial** | Terraform docs; `destroy-plan` run | Teardown after the release (`TEARDOWN VERIFIED`) | Yashwanth | [teardown](HW3-M2-DISPOSABLE-RUNBOOK.md#teardown) |
| 18 | Cost evidence | **Partial** | [COST.md, running cost](COST.md#running-cost-of-the-deployed-product-hw3): owners, estimates and teardown dates | Billing reading (Cost Analysis) after the lab teardown | Yashwanth | readiness operator action 1 |

## 2. Optional: Slack bot (extra credit)

| Item | Status | Needed | Owner |
| --- | --- | --- | --- |
| PR #105 | **Merged** (Dec 2); migration `0011` revises `0010` with its own guarded `GRANT DELETE`, so the core release migrates to `0011` | — | Laya, Shini |
| Gateway routes and deployment | **Merged** in #137: only `POST /slack/commands` and `/slack/interactions` are public; the token exchange stays internal | — | Yashwanth |
| Release | Not started | A separate publication, lab test and production deployment after the core release | Yashwanth |

The core release does not depend on any of these.

## 3. Release-day gates, in order

- [x] #108 merged (`37f493e`); #111 merged (`cf0c61e`); #113 merged (`3708446`)
- [x] Independent recovery exercise performed and passed (Shini, 2026-12-02)
- [ ] Lab access restored after the address change; local expected CIDR reconciled (runbook 8.1)
- [ ] Exercise closing checks: performer sessions ended, deployed-host verification, production `/health` (5.5, gate G1)
- [ ] Staged lab credentials restored **after** the previous line (8.3)
- [ ] No overlap with `10.254.254.0/29` on either VM; lab gateway address read (8.4)
- [ ] #109 merged; #112 merged or held until after the release; **freeze announced** with `RELEASE_SHA` (9.1)
- [ ] Publication green; manifest checked; package read access confirmed (9.3)
- [ ] Lab: `rec-s1-deploy-b` rebaselined under the new Compose file and files; migrated to `0011`; published digest deployed and finalized; image ID equals the manifest; trust proof `401 403 403 401` (10, gate G2)
- [ ] Lab gate rows passed (11, gates G3 to G5); go/no-go signed (G10)
- [ ] Production: B-4 keys `same` (12.4, G6); boot-volume backup `AVAILABLE`; M1 inputs saved (12.5, G7)
- [ ] M1 running with the first-deployment file; data stack `0011`; gateway installed (12.6 to 12.8)
- [ ] Fail-closed deployment finalized; trust rebaselined and proven (13.2 to 13.4, G8)
- [ ] Providers one at a time; production gate rows with two users (13.5, 13.7, G9)
- [ ] From `hw3-m2-1.2.0`: the agent's internal check finds no legacy route on the lab and production, `404 route absent` twice and `[]` (10.8, 13.3, matrix `ISO-09`)
- [ ] First production backup and off-host copy (12.9)
- [ ] GitHub Release; freeze lifted (16)

## 4. Known limitations to state in the submission

| Limitation | Mitigation |
| --- | --- |
| Single instance; every release and rebaseline interrupts service (31 s to minutes); a failed rebaseline is an outage until the previous files are restored | Announced windows; automatic rollback on deployment; files saved before every rebaseline |
| Exactly-once execution not claimed | Approval before writes; `uncertain` state reads the provider before retrying; interrupted runs never re-run |
| Real-model first feedback misses the 5 s target (20.6 s measured for the earlier prompt) | Progress in clients; re-measured after 14.10 |
| Capacity restrictions not enforced by the system | Announced; monitoring; stop switches |
| No alert for database readiness, backup freshness, host memory, disk or TLS expiry | Manual checks |
| Logical daily backups; manual off-host copy | RPO 24 h as policy, measured by the drill |
| Trust by address: the gateway and the agent's fixed `10.254.254.3` may claim HTTPS; the agent relays a claim only for a request its own gateway marked HTTPS, and holds no credential | Exact addresses only; the four-request proof on each host |
| `10.254.254.0/29` is fixed in Compose; a host network in that range blocks the release | Checked on both VMs before deployment |
| Lab test of the published digest uses the rehearsal registry: the lab record names a `localhost:5000` digest, not the GHCR digest | Image ID equality with the manifest; production proves the GHCR path |
| Pause files are lost on restart | Environment variable for a lasting pause |
| Google Testing-mode grants may expire after 7 days | Test users only; reconnect |
| DuckDNS, dynamic address, short-lived address certificate | Checked before each window |
| Returning to M1 after the first M2 release is finalized is manual and unrehearsed | Boot-volume backup; legacy image tag |
| Old containerd store retained on production (about 2.4 GiB) | Removal is a separate later decision |
| Production SSH open to the internet with root key login (R-24) | Key-only login |

## 5. Evidence still to be produced

| Evidence | Produced in | File |
| --- | --- | --- |
| Exercise closing checks | Runbook 5.5 | Dated lines in `docs/evidence/recovery/independent-shini-2026-12-02.md` |
| Non-author restore, RPO, RTO | 5.6 | `docs/evidence/recovery/database-restore-<date>.md` |
| Publication and manifest | 9 | `docs/evidence/release/publication-<run id>.md`, manifest JSON |
| Lab deployment of the published digest | 10 | `docs/evidence/release/lab-<date>.md` |
| Production deployment and rebaselines | 13 | `docs/evidence/release/production-<date>.md` |
| Matrix results | Matrix | Result columns |
| VM measurements, status view, alert drill | 14.1 to 14.3 | SLO-RESULTS subsection; `docs/evidence/observability/`; drill record |
| Evaluation re-run | 14.10 | `docs/evals/results/`; evals README note replaced |
| Launch recommendation and decision | 14.4 | SLO-RESULTS, LAUNCH-READINESS |
| Product brief, staff onboarding | 14.5, B-14 | PRODUCT-BRIEF; a new page linked from README |

No address, key, passphrase, password, token, cookie, plan hash, cloud identifier or raw log in the repository (the raw probe file
`probe-shini.txt` stays with the operator).
