# HW3 Milestone 2: final integration, validation and production release runbook

**Revision 3, 2026-12-02**, audited at `origin/hw3-milestone2` **`57b9fc1`** (PR #112 CLI cold-run fixes,
PR #116 evaluation results and PR #117 product brief merged). Revision 1 (`721326a`) is in this file's history.

**This document executes nothing.** Neither VM was accessed while writing it, no credential was read, no cloud resource was
changed, no workflow was dispatched. Every command is **written, not run**, unless a result is quoted with its source.

Companions: [critical-path command sheet](HW3-M2-CRITICAL-PATH.md),
[validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md) (row IDs `AUTH-*`, `PROV-*`, `ISO-*`, `AGT-*`, `OBS-*`) and
[release checklist](HW3-M2-FINAL-RELEASE-CHECKLIST.md). Authoritative procedures are linked, not copied.

## Contents

1. [Conventions](#1-conventions)
2. [State at `3708446`](#2-state-at-3708446)
3. [Status board](#3-status-board)
4. [Remaining blockers](#4-remaining-blockers)
5. [Phase 4: independent recovery exercise (completed)](#5-phase-4-independent-recovery-exercise-completed)
6. [Release engineering decisions](#6-release-engineering-decisions)
7. [Critical path and effort](#7-critical-path-and-effort)
8. [One-time preparation](#8-one-time-preparation)
9. [Official publication](#9-official-publication)
10. [Lab deployment of the published digest](#10-lab-deployment-of-the-published-digest)
11. [Lab release gates](#11-lab-release-gates)
12. [Production preparation](#12-production-preparation)
13. [Production deployment and activation](#13-production-deployment-and-activation)
14. [Observability and launch evidence (Annie's handoff)](#14-observability-and-launch-evidence-annies-handoff)
15. [Rollback: three different things](#15-rollback-three-different-things)
16. [GitHub Release](#16-github-release)

## 1. Conventions

### Where each command runs

| Label | Where | Shell |
| --- | --- | --- |
| `[PowerShell]` | The operator's Windows laptop | Windows PowerShell 5.1 |
| `[Git Bash]` | The operator's Windows laptop, in a clone of the repository | Git Bash (POSIX `sh`) |
| `[lab SSH]` | The disposable VM, hostname `dsam2lab*` | `bash` as `ubuntu` |
| `[prod SSH]` | Production, hostname `document-storage-api` | `bash` as `ubuntu` |
| `[browser]` | A browser on the laptop | n/a |

`ssh <lab>` and `ssh <prod>` are the operator's own SSH configuration entries. **No address appears in this document**;
addresses come from local settings (`infra/terraform/scripts/adoption/adoption_checks.py get public_ip` for production; the
disposable environment folder `~/.docstore/disposable/m2-lab/` for the lab). `<…>` is a placeholder to fill in.

### Rules

- Never `cat` an env file, never put a secret on a command line, never paste output holding a value. Checks print
  **names, booleans and counts**.
- Docker needs `sudo` on both VMs.
- On a release host **never run plain `docker compose …` in `~/sandbox`** except the read-only `config`. `compose.yaml` there
  is the development file (`build: .`, project `sandbox`, which owns production's M1 container). Database scripts run as
  `sudo env COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE=<ref> scripts/db/<script>.sh`, as `scripts/recovery/backup.sh` does.
- Never push a tag matching `deploy-oci-*` (it starts the Milestone 1 host-build workflow).
- Never `terraform apply` the disposable environment ([GATEWAY-AUTH section 6](HW3-M2-GATEWAY-AUTH.md#6-lab-deployment-checklist)).
- Never `alembic downgrade`, `docker compose down -v`, `docker volume rm` or `docker system prune`.
- **`rebaseline` is not a rollback.** It recreates the current known-good release with the current files and does not roll
  back if that fails ([RELEASE-ENGINEERING](HW3-M2-RELEASE-ENGINEERING.md#changing-configuration-re-baselining)).

### Variables

```bash
# [Git Bash]
export GH_REPO=Dayana20/sandbox                 # gh reads GH_REPO
export IMAGE_REPO=ghcr.io/dayana20/sandbox
export LAB_DOMAIN=syncflow-m2-lab-61202.duckdns.org
export PROD_DOMAIN=syncflow.duckdns.org
export RELEASE_SHA=<full SHA frozen in 9.1>
export PUBLISH_RUN_ID=<publish-image.yml run id from 9.2>
```

### Owners

| Owner | Responsibilities in this runbook |
| --- | --- |
| **Yashwanth** | Cloud and deployment: both VMs, security lists, gateway, release tooling, publication dispatch, backups off-host, alert checker, status view, VM measurements and model-key custody |
| **Dayana** | Provider integration validation: Slack, Dropbox, Trello, Google apps and callbacks; the shared-key check (B-4); signed-in agent runs, the Trello-list workflow, approval and two-user isolation on the lab and production; repository owner (package visibility) |
| **Shini** | Database: production initialization review, grants, backup schedule, support for the non-author restore |
| **Laya** | Product brief and staff-onboarding review, CLI and interface checks, the CLI feedback-time row; Slack bot (optional) |
| **Annie** | Unavailable for the rest of 2026-12-02. Her open items are reassigned in [14](#14-observability-and-launch-evidence-annies-handoff); she reviews afterwards |
| **Approver** | A teammate other than the dispatcher, for each protected environment |

## 2. State at `3708446`

### 2.1 Repository

| Item | State |
| --- | --- |
| `hw3-milestone2` tip | `3708446` (merge of PR #113), after `cf0c61e` (merge of PR #111) |
| CI on the tip | `CI` push and pull-request runs: **success**. `Terraform validation` on `cf0c61e`: success |
| Migration head | **`0010`**, one head, unchanged by #111 and #113 |
| `scripts/deploy_release.py`, `scripts/run_digest_deployment.sh`, both release workflows | **Unchanged** since revision 1 |
| `compose.production.yaml` | **Changed by #111**: a new internal network `agent-api` (`10.254.254.0/29`), the API at `10.254.254.2` (alias `execution-api`), the agent at `10.254.254.3`; the agent's `EXECUTION_API_URL` is `http://execution-api:8000` |
| Gateway contract | Unchanged: the Nginx map and Bearer forwarding of PR #103. The agent's calls to the API stay inside Docker |
| Lab templates | `infra/lab/runtime.env.example`: the API's `FORWARDED_ALLOW_IPS` lists the gateway address **and `10.254.254.3`**. `infra/lab/agent.env.example`: new `FORWARDED_ALLOW_IPS` = the gateway address only |
| Agent prompt and tools | `PROMPT_VERSION` and `TOOL_VERSION` `2026-12-02.1` (new tool `find_trello_lists`; optional `trello_list_id`). **Not re-evaluated** ([evals note](evals/README.md)) |
| New production-mode test | `tests/test_agent_production_workflow.py`: real agent, real API in production mode, real HTTP, **simulated providers and a scripted model**. It shows the pieces fit; it is **not live-provider evidence** |

### 2.2 Open pull requests

| PR | State | Effect on this plan |
| --- | --- | --- |
| #109 (this) | Open | Merge before the freeze |
| #112 CLI cold-run fixes and Level 2 evidence (`clients/cli`, docs) | Merged at `28dc052` | Included in the release candidate; no further action |
| #105 Slack bot | Open, changes requested; its migration is now **`0011` revising `0010` with its own `GRANT DELETE`** (head `d48d1e7`) | Optional; outside the core release |
| #107, #54, #19, #14, #13 | Milestone submissions | Never merged ([AGENTS.md](../AGENTS.md)) |

### 2.3 How PR #111 changes deployment

| Area | Before #111 | After #111 |
| --- | --- | --- |
| Agent → API | `http://api:8000`, refused in production mode | `http://execution-api:8000` on `agent-api`; for a request that reached the agent over HTTPS the agent sends `Host`, `X-Forwarded-Proto: https`, `X-Forwarded-For` (`services/agent/auth.py`, `api_client.py`) |
| API `FORWARDED_ALLOW_IPS` | Gateway address | Gateway address **and `10.254.254.3`** |
| Agent `FORWARDED_ALLOW_IPS` | Not used | The gateway address as the agent sees it. Without it the agent's Uvicorn sees `http`, claims nothing, and the API refuses its calls (`403`): fail closed |
| Projects | `GET /files` (shared account) | `GET /v1/projects` (the user's own Dropbox) whenever `ENV=production` |
| Trello list | Never sent | Chosen in code from the user's own lists before any workflow; asked when there are several |
| Release tool | The compatibility record holds `compose_file_sha256` | **Unchanged tool, changed file**: every known-good record made with the old compose file no longer matches. The lab's `rec-s1-deploy-b` must be re-baselined before any further release (decision D-5) |
| Host networks | None fixed | `10.254.254.0/29` must not overlap any Docker network or route on the VM (8.4) |

The release tool validates the rendered Compose services (image, user, ports, limits, `ENV`, mounts) but **not networks**;
an overlapping subnet surfaces only when Compose creates the network. 8.4 checks it read-only first.

## 3. Status board

### 3.1 Already completed (do not repeat)

| Work | Evidence |
| --- | --- |
| Release tooling, digest deployment, automatic rollback, interrupted recovery, registry loss | [HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md) (lab, rehearsal) |
| **Independent recovery exercise**, `C_port`, by Shini | [evidence](evidence/recovery/independent-shini-2026-12-02.md); section 5 |
| Capacity and overload (controlled providers, scripted model) | [HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md) |
| Production Docker image store on overlay2 | [results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md) |
| HTTPS on both domains; gateway authentication and Bearer forwarding tested in real Nginx | [DOMAIN-HTTPS](HW3-M2-DOMAIN-HTTPS.md), [GATEWAY-AUTH](HW3-M2-GATEWAY-AUTH.md) |
| CLI PKCE, provider connections, migration `0010` grant | PRs #98, #104, #106 (tests; not live) |
| Agent origin forwarding, own-Dropbox projects, Trello list choice | PR #111 (tests with simulated providers; not live) |
| Workflows registered; protected environments with reviewers; secrets present | Section 2 of revision 1; `gh api` reads |
| D1/D2 settlement code | PR #92 (not yet run live) |
| Local alert drill; model evaluation of the previous prompt | [drill record](runbooks/observability.md#drill-record-nov-30-2026), [evals](evals/README.md) |

### 3.2 One-time preparation (section 8)

Lab access after the address change; closing the recovery exercise; restoring the staged lab credentials; subnet and
gateway-address checks; production read-only checks; backup key and off-host location; provider callbacks for both
domains; OCI boot-volume backup; gateway render.

### 3.3 Mandatory release gates

| Gate | Where |
| --- | --- |
| G1 Exercise closing checks done | 5.5 |
| G2 Lab runs the **published** digest; image ID equals the manifest | 10 |
| G3 Lab: real Slack sign-in, CLI PKCE, the four-request trust proof, each provider connected | 11; matrix sections 1 and 2, rows marked `G` |
| G4 Lab: signed-in agent run through the gateway, a real workflow with the user's Trello list, approval, document in that user's Dropbox | 11; `AGT-01`, `AGT-08`, `ISO-07`, `OBS-01`, `OBS-02` |
| G5 Lab: two users never see each other's data | 11; `ISO-01` to `ISO-05` |
| G6 B-4 values `same` on production | 12.4 |
| G7 Production boot-volume backup `AVAILABLE`; M1 inputs saved | 12.5 |
| G8 Production first deployment finalized; trust rebaselined and proven | 13.2, 13.4 |
| G9 Production: G3 to G5 reduced to one pass with the two test users | 13.7 |
| G10 Signed go/no-go | 11.3 |

### 3.4 Mandatory before submission, not deployment gates

Non-author database restore with RPO/RTO (5.6); live alert drill by a non-author (14.2); status view and VM measurements (14.1,
14.3); confirm the merged prompt/tool evaluation (14.10) and product brief; onboarding review (14.5); launch recommendation
(14.4).

### 3.5 Optional extra credit

Slack bot (#105 and branch `yashwanth-hw3-m2-slack-gateway`): a separate release after the core one. Matrix section 6.

### 3.6 Safe to defer (not before the release)

Full matrix rows beyond the gates (`AUTH-07` refresh wait, `AUTH-09`, `AGT-03` to `AGT-07`, `OBS-06`); load test on the
integrated release; production alert drill (the lab drill counts); removing the old containerd store; the disposable
teardown (after the release); hardening (R-24).

**Not repeated:** the full test suite (CI runs it on every merge and in `publish-image.yml`); the recovery experiments; the
capacity runs; the Docker migration.

## 4. Remaining blockers

| ID | Item | Kind | Owner | Mandatory? |
| --- | --- | --- | --- | --- |
| ~~B-1, B-2, B-3~~ | Agent Trello list, origin forwarding, own-Dropbox projects | **Resolved in code by #111**; live proof is gate G4 | Dayana validates | n/a |
| **B-4** | One `DROPBOX_APP_KEY` and one `TRELLO_API_KEY` serve both the legacy shared path and per-user OAuth; production's staged values must equal M1's | Configuration | Dayana, Yashwanth (12.4) | **Yes** |
| B-5 | Production's gateway address is unknown before the first deployment | Ordering, now **decided** (D-1): fail-closed first deployment | Yashwanth | Procedure |
| ~~B-6~~ | Slack migration revision clash | **Resolved in #105's head** (`0011`, grant included); still optional | Laya, Shini | No |
| B-7 | No workflow deploys an official manifest to the lab | **Decided** (D-3): rehearsal registration of the pulled GHCR image | Yashwanth | Procedure |
| ~~B-8~~ | Independent recovery exercise | **Done**; closing checks remain (G1) | Yashwanth | G1 |
| **B-9** | Non-author restore from an off-host copy, RPO/RTO | Evidence | Yashwanth performs (not the restore runbook's author), Shini supports | Yes (submission) |
| ~~B-10~~ | `OBSERVABILITY.md` put `RELEASE` in `.env`, which the tool refuses | **Resolved in the source doc:** release identity comes from the manifest through `DOCSTORE_RELEASE` | Annie reviews | n/a |
| ~~B-11~~ | `HW3-M2-DATABASE.md` cron line lacked the data Compose file and image reference | **Resolved in the source doc:** the line now matches 12.9 | Shini reviews | n/a |
| **B-13** | GHCR package does not exist until the first publication; read access unproven | Configuration | Dayana | **Yes** |
| ~~B-14~~ | Staff onboarding page | **Resolved:** [restricted-launch staff onboarding](STAFF-ONBOARDING.md), linked from README | Laya, Dayana review | n/a |
| B-15 | Deploy workflow's outside checks use the short-lived address certificate | Operational | Yashwanth (12.3) | Yes (release day) |
| **B-16** | **Staged `agent.env` files predate #111**: no `FORWARDED_ALLOW_IPS`; the staged API lists lack `10.254.254.3` | Configuration | Yashwanth (10.3, 13.4) | **Yes** |
| **B-17** | **Staged lab credentials removed from the lab** for the exercise; encrypted archive on the laptop | Configuration | Yashwanth (8.3) | **Yes** |
| **B-18** | **Operator's address changed**; lab SSH and gateway time out | Access | Yashwanth (8.1) | **Yes** |
| B-19 | Prompt and tools `2026-12-02.1` not re-evaluated | Evidence | Yashwanth (14.10) | Yes (submission) |

## 5. Phase 4: independent recovery exercise (completed)

### 5.1 Result

Performed by **Shini** on 2026-12-02, observed by **Yashwanth** (access and outside measurements). Starting release
`rec-s1-deploy-b` (`d932d82`, schema `0006`). Full record: [evidence](evidence/recovery/independent-shini-2026-12-02.md).

| Measure | Value | Source |
| --- | --- | --- |
| Scenario | `C_port` (never becomes ready), deployment `indep-shini-1` | Teammate-reported |
| Start, host-verified rollback pending outside checks | 18:09:49, 18:12:55 UTC | Teammate-reported (`timeline.py`) |
| Detection (`replacement_started` → `rollback_pending`) | 111 s (111.1) | Teammate-reported |
| Rollback (host recovery) | 52 s (51.6; tool's `host_recovery_duration_seconds` 51.694) | Teammate-reported |
| Outcome | `deployment_failed; rollback=rollback_succeeded`; outside verification `passed`; known-good `rec-s1-deploy-b` unchanged | Teammate-reported (`last-outcome.json`, screenshot) |
| Data | `snapshot.py compare`: `IDENTICAL` | Teammate-reported (screenshot) |
| Containers | Three healthy; rehearsal registry stopped | Teammate-reported |
| Outside outage | 1 outage, **139.11 s** observed, **140.13 s** upper bound; 272 failed (`502`) of 1,761 samples | **Independently observed** by the outside prober; recomputed from the raw file `probe-shini.txt` (first failure 18:10:13.360, last 18:12:32.467 UTC). The raw file is not committed |

### 5.2 Acceptance against the criteria of revision 1

Criteria 1 to 8 and 10 are met by the record. Criterion 9 (environment restored and verified) is **partly met**: see 5.5.

### 5.3 What the exercise does not cover

The database restore (5.6); the interrupted-deployment and runtime-failure scenarios (author-run evidence only).

### 5.4 Runbook improvements the performer asked for

Listed in the evidence ("What the performer had to work out"): macOS commands, `ServerAliveInterval`, re-sourcing
`~/recovery/common.sh`, the probe's fixed 900 s, exact commands in readiness section 8. Not applied here (the exercise is done).

### 5.5 Closing the exercise

**Owner:** Yashwanth. **Gate G1.** Must be done before 8.3 (credentials) and before any lab change.

| Item | State |
| --- | --- |
| Performer's public key removed (0 matching entries) | **Done** (observer) |
| Three temporary ingress rules removed; original four present | **Done** (observer) |
| Performer's SSH sessions ended | **Open** |
| Deployed-host verification after the exercise | **Open** |
| Production `/health` after the exercise | **Open** |

After 8.1 (access restored):

```bash
# [lab SSH] sessions: read locally, never paste (the output shows source addresses)
who
sudo loginctl list-sessions --no-legend
sudo ss -tn state established '( sport = :22 )' | tail -n +2 | wc -l      # equals the number of your own sessions
grep -c '<performer key comment or fingerprint fragment>' ~/.ssh/authorized_keys   # 0
```

Expected: only your own session(s). Otherwise `sudo loginctl terminate-session <id>` for each foreign session, then repeat.

```powershell
# [PowerShell] deployed-host verification (OCI passphrase typed, never stored)
$env:OCI_CLI_PASSPHRASE = Read-Host 'OCI key passphrase'
.\infra\terraform\scripts\disposable\disposable.ps1 -Action verify -State deployed
Remove-Item Env:OCI_CLI_PASSPHRASE
```

```bash
# [Git Bash] production unchanged (20 of 20, certificate verification on)
bash scripts/production_external_checks.sh
```

Expected: verification ends with every check passing; 20 of 20. Record the three results in the evidence file's correction
table (a dated line each). Failure: stop; investigate before anything else touches the lab.

### 5.6 Separate requirement: non-author database restore, off-host copy, RPO and RTO

| | |
| --- | --- |
| **Performer** | Yashwanth (did not write `DATABASE-RECOVERY.md`); **Shini** supports and observes |
| **Where** | The lab after section 10 (schema `0010`, synthetic data). Production data is never copied to the lab |
| **Off-host location** | Recommended: the operator's laptop, in a folder outside the repository. The backup is already `age`-encrypted to the public key; the private key stays in the team's password manager |
| **Procedure** | [DATABASE-RECOVERY section 3](runbooks/DATABASE-RECOVERY.md#3-restore-from-a-backup-only-if-the-data-is-gone-or-corrupt), steps 2 to 5 and 8, scratch target only (no `promote_restore.sh`) |

```bash
# [lab SSH] in ~/sandbox; REF = the running release's reference from known-good.json
REF=$(python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['image_reference'])")
db() { sudo env COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE="$REF" DB_BACKUP_ENVIRONMENT=disposable APP_COMMIT="$(git rev-parse --short HEAD)" "$@"; }
db scripts/db/backup.sh            # last line: backup_ok id=<id> ...
```

```bash
# [Git Bash] off-host round trip, then the files are put back as if the VM's copies were lost
scp <lab>:~/sandbox/backups/<id>.dump.age <lab>:~/sandbox/backups/<id>.manifest.json <off-host folder>/
sha256sum <off-host folder>/<id>.dump.age        # equals the manifest's artifact checksum
```

Then on the lab: move the VM's two files aside, copy them back from the laptop, write the private key to a mode-600 temporary
file, `db scripts/db/restore.sh <id> <key>` (ends `restore_ok`, prints `restore_target=docstore-restore-<time>`), count rows as
in step 5, `db scripts/db/cleanup_restore.sh <target>`, `shred -u` the key.

**RPO**: the policy claims 24 h (daily backup); the drill measures the gap between the manifest's `snapshot_started_at_utc` and the
declared failure. **RTO**: declared failure to verified restore, wall clock. Evidence file:
`docs/evidence/recovery/database-restore-<date>.md` (ids, checksums, timings; no addresses).

## 6. Release engineering decisions

Read from the tooling at `3708446`, not from earlier analysis.

### D-1. Is a dark first production deployment still needed? **No: use a fail-closed first deployment.**

What the tool requires (`scripts/deploy_release.py`): with `PRODUCTION_SLACK_SIGN_IN=1`, the runtime file must contain
`FORWARDED_ALLOW_IPS`, a non-empty list of exact addresses; an empty value is refused in either file; the agent file may omit it.

`10.254.254.3` is fixed by `compose.production.yaml` and **known before the first deployment**. So the first production release
can carry the **complete** sign-in configuration with `FORWARDED_ALLOW_IPS=10.254.254.3` only, and no `FORWARDED_ALLOW_IPS` in
`agent.env`:

| | Fail-closed first deployment (**recommended**) | Dark first deployment (revision 1) |
| --- | --- | --- |
| Sign-in settings validated | At the first deployment, which **rolls back to M1 automatically** if the API refuses to start | At a later `rebaseline`, which **does not roll back**: a bad setting leaves the service down |
| User-facing state until the gateway address is added | Sign-in and agent requests refused (`403`, nobody trusted at the gateway); legacy routes and health work | Sign-in routes absent |
| Steps after the first deployment | One small rebaseline: add the gateway address to both files | One larger rebaseline: sign-in on plus the addresses |
| Risk | None added: only the agent's fixed address is trusted, and the agent claims HTTPS only when its own Uvicorn trusted a gateway, which it does not yet | Sign-in misconfiguration found late, with an outage |

### D-2. Can the gateway addresses be established before the first deployment? **Lab: yes. Production: no.**

Nginx reaches the containers through the published loopback ports; Docker forwards from the gateway address of the project's
`default` network. The internal `agent-api` network publishes nothing.

- **Lab:** the network already exists. Read it (8.4) before changing anything, then prove it after deployment (four requests).
- **Production:** `document-storage-production_default` is created by the first deployment; its subnet is chosen by Docker from
  its address pools. Predicting it is guessing, so it is **not** done. Discover it after the first deployment (13.4).
- **Both:** `10.254.254.3` is fixed. The subnet `10.254.254.0/29` must not overlap anything on the VM (8.4).

### D-3. Can the exact published digest be tested on the lab with supported tooling? **Yes, through the rehearsal path.**

- `deploy-image-oci.yml` deploys only to `OCI_HOST` (production).
- Official mode by hand on the lab would need a hand-made `trusted-origin.json` (no reviewed procedure) **and** a lab with no
  rehearsal known-good: `require_same_kind` refuses an official release over a rehearsal one. Not recommended.
- **Recommended:** pull `ghcr.io/dayana20/sandbox@sha256:<digest>` on the lab, tag it into the loopback rehearsal registry, run
  `smoke.sh` and `prepare_release.sh`, and deploy with `--rehearsal` (10.4 to 10.7). All existing, documented tools.

This **replaces** the laptop-built rehearsal image of revision 1: one lab deployment instead of two. Trade-off: the freeze
starts at publication, and a code defect found on the lab means a new publication (about 20 minutes plus an approval).

### D-4. Does the rehearsal registry preserve enough identity evidence? **Yes for the image; not for the registry path.**

| Link | Proven by |
| --- | --- |
| The lab pulled exactly the published manifest | `docker pull <repo>@sha256:<digest>` verifies the digest |
| The image the lab runs is the image CI smoke-tested and pushed | Docker image ID (configuration digest, which covers every layer's content) equals the manifest's `image_id` and `registry_config_digest`; `smoke.sh` re-checks the ID, revision label (`RELEASE_SHA`) and source label |
| The deployment tool's record | Names a `localhost:5000` digest and a `manual_rehearsal` origin, **not** the GHCR digest. State this in the evidence |
| GHCR pull with the read identity, the workflow's trust binding, the production host | **Not** covered on the lab; proven only by the production deployment (13.2) |

### D-5. How do the Compose and configuration changes affect the rollback baseline?

The compatibility record (`compatibility_record`) holds the Compose file's SHA-256, both env files' keyed fingerprints and
variable names, the secret files and the model provider. A deployment refuses unless the known-good record matches all of them
(`verify_rollback_compatibility`), so a rollback always restarts the old image with exactly the files it was verified with.

| Host | Effect of #111 and the new staged files | Required action |
| --- | --- | --- |
| Lab | `rec-s1-deploy-b` was recorded with the old Compose file and the old env files | **One** `rebaseline --rehearsal` of `rec-s1-deploy-b` with the new checkout **and** the restored, updated staged files (10.3). `d932d82` has no production sign-in code and ignores those settings, so it starts; the new image then validates them at deployment, with automatic rollback to `d932d82` |
| Production | No known-good record yet; the first deployment records the M1 legacy baseline with the current files | M1 must be **running with exactly the runtime file** the release uses (legacy environment check), so M1 is recreated with the first-deployment file before the release (12.6) |
| Both, later | Each change to `.env`, `agent.env`, a secret file or the Compose file | One `rebaseline` per change; **a failed rebaseline is an outage until the previous files are put back and the same `--confirm` is run again** |

After a production rebaseline the rollback target is the last finalized M2 release under the new files; the M1 legacy
baseline is a target only during the first deployment.

## 7. Critical path and effort

```text
NOW: 8.1 lab access ─► 5.5 closing checks ─► 8.3 restore lab credentials ─► 8.4 subnet/gateway checks
     8.5 production read-only checks · 8.6 backup key · 8.7 callbacks (Dayana) · 8.8 boot-volume backup   (in parallel)
     Confirm #109 and #112 remain in the frozen integration tip
                      │
                      ▼
9  FREEZE + publish (approval) ─► 10 lab: register digest, rebaseline once, migrate, deploy, finalize, trust proof
                                        │
                                        ▼
11 lab gates G3-G5 (Dayana) ─► go/no-go signed ─► 12 production preparation ─► 13.2 fail-closed deployment
                                        │                                           │
        5.6 restore drill, 14.x evidence (parallel)                                 ▼
                                             13.4 trust rebaseline ─► 13.5 providers ─► 13.6 model ─► 13.7 two users
                                                                                                    │
                                                                                                    ▼
                                                                       16 GitHub Release; lift the freeze
```

**Estimated active effort** (hands on keyboard, excluding waiting for teammates, approvals and certificate or DNS delays):

| Block | Who | Hours |
| --- | --- | --- |
| One-time preparation (8) | Yashwanth; Dayana for callbacks | 1.5 |
| Publication and manifest checks (9) | Yashwanth | 0.5 |
| Lab deployment (10) | Yashwanth | 1.5 |
| Lab gates (11) | Dayana, Yashwanth | 2.5 |
| Production preparation and deployment through two users (12, 13) | Yashwanth, Dayana, Shini | 3.0 |
| Observability, VM measurements, alert drill, status view (14.1 to 14.4) | Yashwanth, a non-author | 1.0 |
| Evaluation re-run (14.10) | Yashwanth | 1.0 |
| Restore drill (5.6) | Yashwanth, Shini | 1.0 |
| Product brief, onboarding page (14.5, checklist) | Laya, Dayana | 1.5 |
| GitHub Release, evidence PR (16) | Yashwanth | 0.5 |
| **Total** | | **about 14 h** (Yashwanth about 9 h) |

## 8. One-time preparation

### 8.1 Lab access after the address change (B-18)

**Owner:** Yashwanth. Procedure: [DISPOSABLE-RUNBOOK, "When your address changes"](HW3-M2-DISPOSABLE-RUNBOOK.md#when-your-address-changes-manual-change-2026-12-01).

```powershell
# [PowerShell]
(Invoke-RestMethod https://checkip.amazonaws.com).Trim()      # your new address; do not paste it anywhere
```

1. In the OCI console (or the OCI CLI, passphrase typed), edit **only** the disposable security list's three operator rules
   (22, 80, 443) to the new `/32`. Leave the fourth original rule and every other resource unchanged; production's list is
   never touched.
2. In `~/.docstore/disposable/m2-lab/`, copy `variables.tfvars.json` and `expect.json` to `*.before-cidr-change-<time>`, then set
   `ssh_source_cidr` and `gateway_source_cidr` to the new `/32` in both files (local only, never committed).
3. `disposable.ps1 -Action verify -State deployed` (5.5) must pass; it compares the live rules with `expect.json`.

Terraform state keeps the old address until the next `destroy-plan` refresh; the teardown guard ignores source addresses.

### 8.2 Close the exercise

Section 5.5 (gate G1).

### 8.3 Restore the staged lab credentials (B-17), only after 5.5

**Owner:** Yashwanth. **Precondition:** every row of 5.5 done; no foreign session. **Never earlier.**

```bash
# [lab SSH] the target folder, empty and private
install -d -m 700 ~/.docstore/m2-auth-preparation
ls -la ~/.docstore/m2-auth-preparation          # expect no runtime.env or agent.env
```

On the laptop, decrypt the archive **with the tool and key it was made with** (recorded in the operator's private notes, not
in this repository) into a new temporary folder outside the repository, readable only by you. Then:

```bash
# [Git Bash]
scp -p <temp folder>/runtime.env <temp folder>/agent.env <lab>:~/.docstore/m2-auth-preparation/
```

```bash
# [lab SSH]
chmod 600 ~/.docstore/m2-auth-preparation/*.env
stat -c '%a %U %n' ~/.docstore/m2-auth-preparation/*.env          # 600 ubuntu
sha256sum ~/.docstore/m2-auth-preparation/*.env                    # equals the checksums recorded when the archive was made, if recorded
```

Delete the laptop's temporary plaintext folder immediately (`Remove-Item -Recurse -Force <temp folder>` in PowerShell); keep the
encrypted archive. If the checksums differ or the archive cannot be opened, stop: do not re-enter values from memory.

### 8.4 Subnet conflicts and gateway addresses (read-only, both VMs)

```bash
# [lab SSH] and [prod SSH]: any overlap with 10.254.254.0/29? Prints subnets, never addresses of people
python3 - <<'PY'
import ipaddress, json, subprocess
target = ipaddress.ip_network("10.254.254.0/29")
run = lambda *a: subprocess.run(list(a), capture_output=True, text=True, check=True).stdout
seen = []
for nid in run("sudo", "docker", "network", "ls", "-q").split():
    net = json.loads(run("sudo", "docker", "network", "inspect", nid))[0]
    for cfg in (net.get("IPAM") or {}).get("Config") or []:
        if cfg.get("Subnet"):
            seen.append((f"docker:{net['Name']}", cfg["Subnet"]))
for line in run("ip", "-4", "-o", "route", "show").splitlines():
    if not line.startswith("default"):
        seen.append(("route", line.split()[0]))
bad = [(n, s) for n, s in seen if ipaddress.ip_network(s, strict=False).overlaps(target)]
for n, s in seen:
    print(("OVERLAP " if (n, s) in bad else "ok      ") + n + " " + s)
print("RESULT:", "CONFLICT" if bad else "no overlap with 10.254.254.0/29")
PY
sudo python3 -c "import json;print(json.load(open('/etc/docker/daemon.json')).get('default-address-pools'))" 2>/dev/null
sudo docker network ls --filter name=agent-api --format '{{.Name}}'        # expect nothing yet
```

Go: `RESULT: no overlap`; address pools `None` or not covering `10.254.254.0/29`; no pre-existing `*agent-api` network.
**Conflict:** stop. The fix is a reviewed change to `compose.production.yaml` and the two templates (owner: Yashwanth with
Annie's review), not a host edit.

```bash
# [lab SSH] the lab's gateway addresses, as both containers see them (production: 13.4)
sudo docker inspect -f '{{.Name}}{{range $n, $net := .NetworkSettings.Networks}} {{$n}} gw={{$net.Gateway}}{{end}}' \
  document-storage-api document-storage-agent
```

Expected on the lab: both containers on `document-storage-production_default` with the same gateway (staged candidate
`172.19.0.1`), plus `docstore-backend`. Record the default network's gateway as `GW` for 10.3. It is proven in 10.8.

### 8.5 Production read-only checks

Section 12.1 to 12.4. Can run now.

### 8.6 Backup key and off-host folder

Laptop: `age-keygen -o docstore-backup-key.txt`; the private key goes to the team's password manager; only the `# public key:`
line goes to production's `~/sandbox/infra/db/backup-recipients.txt` (git-ignored, mode 600) in 12.7
([HW3-M2-DATABASE section 8 step 2](HW3-M2-DATABASE.md#8-production-checklist-for-oci-yashwanth)). Off-host folder: the
laptop, outside the repository (5.6).

### 8.7 Provider callbacks (Dayana)

Registered exactly, for **both** origins: `https://<origin>/v1/auth/slack/callback`, `/v1/auth/dropbox/callback`,
`/v1/auth/trello/callback`, `/v1/auth/calendar/callback`; Google consent screen in Testing with both test users added.

### 8.8 Production boot-volume backup

OCI console or the operator's adoption tooling; name `document-storage-api-pre-m2-<yyyymmdd>`; wait for `AVAILABLE`. Any time
before 12.6.

## 9. Official publication

| | |
| --- | --- |
| **Owner** | Yashwanth dispatches; another teammate approves `ghcr-publishing`; Dayana confirms package access |
| **Preconditions** | 8.1 to 8.4 done; #109 and #112 merged; freeze announced |
| **Evidence** | `RELEASE_SHA`, CI run, `PUBLISH_RUN_ID` and attempt, approver, manifest file, 9.3 output |
| **Failure** | Red `validate`/`build_and_test`: nothing pushed; fix through a PR (freeze lifted), start again. Red `publish` after push: do not deploy that image; dispatch again from the same tip |

### 9.1 Freeze and verify

```bash
# [Git Bash]
git fetch origin --prune
export RELEASE_SHA=$(git rev-parse origin/hw3-milestone2)
[ "$(gh api repos/$GH_REPO/git/ref/heads/hw3-milestone2 --jq .object.sha)" = "$RELEASE_SHA" ] && echo "tip confirmed"
gh run list --branch hw3-milestone2 --commit "$RELEASE_SHA" --json workflowName,event,conclusion \
  --jq '.[]|"\(.workflowName) \(.event) \(.conclusion)"'          # CI push: success
git diff --stat 3708446 "$RELEASE_SHA" -- compose.production.yaml scripts/deploy_release.py migrations/   # re-read section 6 if not empty
```

### 9.2 Dispatch and approve

```bash
# [Git Bash]
gh workflow run publish-image.yml --ref hw3-milestone2 -f release_sha="$RELEASE_SHA"
gh run list --workflow publish-image.yml --branch hw3-milestone2 --limit 3 \
  --json databaseId,headSha,status --jq '.[]|"\(.databaseId) \(.headSha) \(.status)"'
export PUBLISH_RUN_ID=<the run whose headSha is RELEASE_SHA>
gh run watch "$PUBLISH_RUN_ID"
```

The approver approves `ghcr-publishing` only if the run's head SHA is the announced `RELEASE_SHA`, both earlier jobs are green,
and the branch tip still equals it.

### 9.3 Manifest and registry identity

```bash
# [Git Bash]
ATTEMPT=$(gh run view "$PUBLISH_RUN_ID" --json attempt --jq .attempt)
gh run download "$PUBLISH_RUN_ID" --name "release-manifest-$RELEASE_SHA-$PUBLISH_RUN_ID-$ATTEMPT" --dir "release-$PUBLISH_RUN_ID"
python - "release-$PUBLISH_RUN_ID/release-manifest.json" "$RELEASE_SHA" <<'PY'
import json, sys
m = json.load(open(sys.argv[1])); sha = sys.argv[2]
for k, v in {
    "commit": m["git_commit_sha"] == sha,
    "reference is repository@digest": m["image_reference"] == f'{m["image_repository"]}@{m["image_digest"]}',
    "registry config == tested image id": m["registry_config_digest"] == m["image_id"],
    "platform": m["target_architecture"] == "linux/amd64",
    "smoke": m["smoke_test_result"] == "passed",
}.items(): print(f"{k}: {v}")
print("image_reference:", m["image_reference"]); print("image_id:", m["image_id"])
PY
gh api repos/$GH_REPO/actions/runs/$PUBLISH_RUN_ID --jq '{path,event,conclusion,head_branch,head_sha,run_attempt}'
```

Go: every line `True`; the run is `publish-image.yml`, `workflow_dispatch`, `success`, `hw3-milestone2`, `RELEASE_SHA`. Dayana
confirms in the package settings that the identity behind `GHCR_READ_USERNAME` can read the new package (B-13).

### 9.4 If the tip moves after publication

Both workflows recheck the live tip (publication before push; deployment at authorization, after manifest validation and
immediately before the host step). A merge makes the published image undeployable. Do not force-push or revert: publish again
from the new tip and repeat section 10 for the new digest. A redeploy of an older digest through the workflow is impossible once
the tip has moved; host-side automatic rollback is unaffected.

## 10. Lab deployment of the published digest

| | |
| --- | --- |
| **Owner** | Yashwanth |
| **Preconditions** | 5.5, 8.1, 8.3, 8.4 done; 9.3 go; lab on `rec-s1-deploy-b`; no `reservation.json` |
| **Evidence** | 10.1 record; backup id; identity line; rebaseline line; `release_data.sh` lines; deploy and finalize lines; four-request proof. Under `docs/evidence/release/lab-<date>.md` |
| **Never** | Reinitialize `docstore-pgdata`; run `terraform apply` |

### 10.1 Record the starting state and back up

```bash
# [lab SSH]
hostname; cd ~/sandbox && git rev-parse HEAD                     # dsam2lab...; d932d82...
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['deployment_id'],k['git_commit_sha'],k['image_id'],k['compatibility']['compatibility_id'])"
ls ~/sandbox/.release-state/reservation.json 2>/dev/null && echo "UNRESOLVED RESERVATION: stop"
bash ~/recovery/backup.sh                                         # backup plus scratch-restore content check
d=$(date -u +%Y%m%d-%H%M); install -d -m 700 ~/pre-release-$d
cp -p ~/sandbox/.env ~/sandbox/agent.env ~/sandbox/db.env ~/pre-release-$d/
sudo cp -a /etc/nginx/sites-available /etc/nginx/sites-enabled ~/pre-release-$d/
```

Keep `rec-s1-deploy-b`'s compatibility id as `OLDCID`.

### 10.2 Gateway (stage A), if the lab still serves the old config

[GATEWAY-AUTH stage A](HW3-M2-GATEWAY-AUTH.md#stage-a-the-gateway-only-the-application-is-unchanged), steps 1 and 3 to 5,
rendered at `RELEASE_SHA`. Go: `nginx -t` successful; `lab_gateway_checks.sh` as that step states (a `/v1` row answered `404` by
the old image, never `2xx`, is recorded and re-checked after 10.7). Failure: [GATEWAY-AUTH section 7 step 1](HW3-M2-GATEWAY-AUTH.md#7-rollback).

### 10.3 Advance the checkout, prepare the files, rebaseline once

```bash
# [lab SSH] compare helpers first; copy any changed file from the repository at RELEASE_SHA
sha256sum ~/recovery/*.sh
bash ~/recovery/checkout.sh https://github.com/Dayana20/sandbox.git hw3-milestone2 <RELEASE_SHA>
```

Update the restored staged files for #111 (addresses only; no secret is typed):

```bash
# [lab SSH] GW from 8.4
P=~/.docstore/m2-auth-preparation
sed -i "s/^FORWARDED_ALLOW_IPS=.*/FORWARDED_ALLOW_IPS=<GW>,10.254.254.3/" $P/runtime.env
grep -q '^FORWARDED_ALLOW_IPS=' $P/agent.env && sed -i "s/^FORWARDED_ALLOW_IPS=.*/FORWARDED_ALLOW_IPS=<GW>/" $P/agent.env \
  || printf 'FORWARDED_ALLOW_IPS=%s\n' '<GW>' >> $P/agent.env
grep -c '^FORWARDED_ALLOW_IPS=[0-9.]*,10\.254\.254\.3$' $P/runtime.env      # 1
grep -c '^FORWARDED_ALLOW_IPS=[0-9.]*$' $P/agent.env                        # 1
```

Checks, names and booleans only:

```bash
# [lab SSH]
diff <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' ~/sandbox/.env | sort) \
     <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' $P/runtime.env | sort)            # only sign-in names added
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=$/EMPTY: \1/p' $P/runtime.env $P/agent.env          # none
awk -F= '/^[A-Za-z_][A-Za-z0-9_]*=/{ if ($0 ~ /[[:space:]]#/ || $0 ~ /\$\{/) print FILENAME": line "NR": "$1 }' $P/runtime.env $P/agent.env   # none
DB_ENV=~/sandbox/db.env ORIGIN_HOST=syncflow-m2-lab-61202.duckdns.org python3 - "$P" <<'PY'
import os, sys, pathlib, urllib.parse
def env(p):
    out = {}
    for line in pathlib.Path(p).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1); out[k.strip()] = v.strip().strip('"').strip("'")
    return out
prep = pathlib.Path(sys.argv[1]); db = env(os.path.expanduser(os.environ["DB_ENV"]))
rt, ag = env(prep / "runtime.env"), env(prep / "agent.env")
u = lambda s: urllib.parse.urlsplit(s.get("DATABASE_URL", ""))
print("roles:", u(rt).username, u(ag).username)
print("app password matches db.env:", urllib.parse.unquote(u(rt).password or "") == db.get("DOCSTORE_APP_PASSWORD"))
print("agent password matches db.env:", urllib.parse.unquote(u(ag).password or "") == db.get("DOCSTORE_AGENT_PASSWORD"))
print("sign-in:", rt.get("PRODUCTION_SLACK_SIGN_IN"), " origin ok:", urllib.parse.urlsplit(rt.get("PRODUCTION_AUTH_ORIGIN", "")).hostname == os.environ["ORIGIN_HOST"])
print("provider flags:", [rt.get(f"PRODUCTION_USER_{p}_OAUTH", "0") for p in ("DROPBOX", "TRELLO", "CALENDAR")])
print("calendar/tracker:", rt.get("CALENDAR_IMPL", "fake"), rt.get("TRACKER_IMPL", "fake"), " model:", ag.get("AGENT_MODEL_PROVIDER", "fake"))
print("API trusts agent:", "10.254.254.3" in rt.get("FORWARDED_ALLOW_IPS", "").split(","), " agent list size:", len([x for x in ag.get("FORWARDED_ALLOW_IPS", "").split(",") if x]))
print("agent trusts no container:", not any(x.startswith("10.254.254.") for x in ag.get("FORWARDED_ALLOW_IPS", "").split(",")))
PY
```

Expected: `docstore_app docstore_agent`; both passwords `True`; sign-in `1`; origin `True`; flags `['0','0','0']`; `fake fake`,
model `fake`; `API trusts agent: True`, agent list size `1`; `agent trusts no container: True`. **No-go** on any other value.

Activate and rebaseline `rec-s1-deploy-b` under the new Compose file and files (decision D-5):

```bash
# [lab SSH]
install -m 600 $P/runtime.env ~/sandbox/.env && install -m 600 $P/agent.env ~/sandbox/agent.env
cd ~/sandbox && python3 -m scripts.deploy_release rebaseline --rehearsal --compose-file compose.production.yaml \
  --runtime-env ~/sandbox/.env --agent-env ~/sandbox/agent.env --secrets-dir ~/sandbox/secrets \
  --state-dir ~/sandbox/.release-state --authorized-image-repository localhost:5000/rehearsal/document-storage \
  --deployment-id rebaseline-m2-$(date -u +%Y%m%d%H%M) --confirm "<OLDCID>" --docker-sudo
sudo docker network inspect document-storage-production_agent-api -f '{{range .IPAM.Config}}{{.Subnet}}{{end}} internal={{.Internal}}'
```

Expected: `... : rebaselined`; `10.254.254.0/29 internal=true`; both containers healthy on `d932d82`. **Failure** (service down):
`install -m 600` the 10.1 copies back, `git -C ~/sandbox checkout --detach d932d82f28fe…` (full SHA from 10.1), and run the same
command with the same `--confirm "<OLDCID>"`. Then find out why (a network-creation error points at 8.4).

### 10.4 Pull and register the published image

```bash
# [lab SSH]
REF=<image_reference from the manifest>; WANT=<image_id from the manifest>
sudo docker login ghcr.io -u <read user>      # only if the package is private; token typed at the prompt
sudo docker pull "$REF"; sudo docker logout ghcr.io
[ "$(sudo docker image inspect "$REF" --format '{{.Id}}')" = "$WANT" ] && echo "image id equals manifest"
TAG=localhost:5000/rehearsal/document-storage:published-<sha12>
sudo docker tag "$REF" "$TAG"
sudo docker save "$TAG" | gzip > ~/rehearsal/published-<sha12>.tar.gz
SMOKE_REPORT=~/rehearsal/smoke-published.json bash ~/recovery/smoke.sh "$TAG" "$WANT" <RELEASE_SHA>
SMOKE_REPORT=~/rehearsal/smoke-published.json bash ~/recovery/prepare_release.sh published-<sha12> "$TAG" "$WANT" \
  <RELEASE_SHA> hw3-milestone2 ~/rehearsal/published-<sha12>.tar.gz
```

Go: `image id equals manifest`; smoke receipt `"result": "passed"`; bundle written with `reference.txt`.

### 10.5 Migrate (existing volume, forward only)

```bash
# [lab SSH]
cd ~/sandbox && sudo scripts/release_data.sh "$(cat ~/recovery/bundles/published-<sha12>/reference.txt)"
sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' \
  <<< "SELECT has_table_privilege('docstore_app','provider_oauth_transactions','DELETE');"   # t
```

Expected: `schema current=0006 expected=0010`, `backup_ok`, `migrate_ok revision=0010`, five `ok`, `release_data_ok`. The running
`d932d82` keeps serving (newer schema is `ahead`, servable). Failure: leave it running, never downgrade, investigate with Shini.

### 10.6 Deploy

```bash
# [lab SSH]
cd ~/sandbox && B=~/recovery/bundles/published-<sha12>
python3 -m scripts.deploy_release deploy --rehearsal \
  --manifest "$B/release-manifest.json" --trusted-origin "$B/trusted-origin.json" \
  --compose-file compose.production.yaml --runtime-env "$HOME/sandbox/.env" \
  --agent-env "$HOME/sandbox/agent.env" --secrets-dir "$HOME/sandbox/secrets" \
  --state-dir "$HOME/sandbox/.release-state" \
  --authorized-image-repository localhost:5000/rehearsal/document-storage \
  --deployment-id published-$(date -u +%Y%m%d%H%M) --docker-sudo --readiness-timeout 180 --command-timeout 300
```

Expected: `host_verified_pending_external_checks`. The new API validates the sign-in settings at start; a refusal fails
readiness and the tool restores `d932d82` by itself.

### 10.7 Outside checks and finalize

```bash
# [Git Bash] CACERT: the lab's host-published certificate
CACERT=<lab certificate file> bash scripts/lab_gateway_checks.sh "$LAB_DOMAIN"
```

Then the same command as 10.6 with `finalize` and `--external-checks-source operator_manual`: `... : succeeded`. An interrupted
run: `recover` with the same deployment id. Stop the rehearsal registry afterwards (`sudo docker stop rehearsal-registry`).

### 10.8 Prove the trust and readiness

[GATEWAY-AUTH stage B step 9](HW3-M2-GATEWAY-AUTH.md#stage-b-production-sign-in-with-slack-only-provider-flags-stay-0), all
four requests: **`401`, `403`, `403`, `401`**. A first `403`: the gateway address is wrong (add the other network's gateway,
rebaseline). A third `401`: trust too broad, **stop**. A fourth `403`: `10.254.254.3` missing.

```bash
# [lab SSH]
for p in 8000 8001; do for u in /health /health/ready /; do printf '%s %s ' $p $u; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$p$u; done; done
curl -s http://127.0.0.1:8000/metrics | grep build_info                # RELEASE_SHA
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['git_commit_sha'],k['image_id'])"   # RELEASE_SHA, the manifest image_id
```

Go: all `200`; identity equals the manifest (gate G2). Then section 11.

## 11. Lab release gates

| | |
| --- | --- |
| **Owner** | Dayana (sign-in, providers, agent, isolation); Yashwanth (rebaselines, operations) |
| **Preconditions** | 10.8 go; two test users `U1`, `U2` in an allowed workspace, each with own Dropbox, Trello and Google test accounts, a `/projects/<TESTKEY>/` folder and a test board |
| **Evidence** | The matrix Result column, with date and image ID |

### 11.1 Order

1. `AUTH-01`, `AUTH-03`, `AUTH-04`, `AUTH-05`, `AUTH-06`, `AUTH-08`, `AUTH-10`, `AUTH-11`, `AUTH-12` (gate G3).
2. Providers one per rebaseline: set one `PRODUCTION_USER_<P>_OAUTH=1` in `~/sandbox/.env`, rebaseline as in 10.3 with the
   **current** compatibility id from `known-good.json`, then `PROV-00` and that provider's rows. Order Dropbox, Trello, Calendar.
3. `AGT-01` (signed-in agent run, CLI and browser), `AGT-08` (list rules), `ISO-07` (real workflow, Trello list, approval,
   document in the right Dropbox), `OBS-01`, `OBS-02` (gate G4).
4. `ISO-01` to `ISO-05` (gate G5).

### 11.2 Expected behaviour while not all providers are connected

With sign-in on, every workflow uses the caller's own Dropbox, Trello list and Google Calendar (no shared fallback). Until a user
has connected all three, workflows end `partially_completed` with the missing provider's step failed. That is the design.

### 11.3 Go/no-go

Every gate row passed, or an owner-accepted exception written in the matrix; any cross-user read, unapproved write or credential
accepted after revocation is an automatic no-go. The team signs the line in [LAUNCH-READINESS.md](LAUNCH-READINESS.md) section 5
(ready / ready with restrictions / not ready) with names and date (gate G10).

## 12. Production preparation

Production runs M1 (`483e58c`) on overlay2; containerd store and rollback image retained
([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)). 12.1 to 12.4 are read-only and can run now; 12.5 onwards are in the
announced window after 11.3.

| | |
| --- | --- |
| **Owner** | Yashwanth; Dayana (B-4); Shini (database checks in 12.7) |
| **Evidence** | 12.1 identity and 20/20; 12.2 numbers; 12.3 dates; 12.4 output; 12.5 backup name; 12.6 to 12.8 lines |
| **Failure** | Before 13.2: restore the M1 inputs (12.5). The database volume is kept |

### 12.1 M1 health and rollback identity

```bash
# [prod SSH]
hostname                                                   # document-storage-api
cd ~/sandbox && git rev-parse HEAD && git status --porcelain --untracked-files=no   # 483e58ca...; nothing
sudo docker info -f '{{.Driver}} {{.DriverStatus}}'        # overlay2, no io.containerd.snapshotter
sudo docker inspect -f '{{.Image}} {{.Config.User}} {{json .HostConfig.PortBindings}} {{.RestartCount}}' document-storage-api
sudo docker image inspect document-storage-rollback:m1-483e58c --format '{{.Id}}'
sudo docker compose config --images                        # read-only: the image name M1's compose.yaml uses
sudo docker image inspect "$(sudo docker compose config --images | head -n1)" --format '{{.Id}}'
sudo docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' document-storage-api   # sandbox
ls ~/sandbox/.release-state 2>/dev/null                    # absent
```

Expected: container image, rollback tag and compose image all
`sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`; user `10001` or `appuser`; binding `127.0.0.1:8000`
only; project `sandbox`. Then `bash scripts/production_external_checks.sh` (20 of 20) and, with the gateway login,
`curl -s -o /dev/null -w '%{http_code}' -u <login> https://$PROD_DOMAIN/health/provider` is `200`.

### 12.2 Capacity

```bash
# [prod SSH]
df -h / ; free -m ; swapon --show ; sudo du -sh /var/lib/docker 2>/dev/null
```

Go: at least 3 GiB free (the retained containerd store holds about 2.4 GiB and stays); memory well above the tool's 128 MiB
floor; swap present. Limits after the release: API 512 MiB, agent 192 MiB, database 192 MiB. No prune.

### 12.3 Certificates (B-15)

```bash
# [prod SSH]
sudo /opt/certbot/bin/certbot certificates 2>/dev/null | grep -E 'Certificate Name|Expiry Date'
```

Go: the address certificate expires after the deployment day plus two days.

### 12.4 Staged production files (names and booleans only)

```bash
# [prod SSH]
P=~/.docstore/m2-auth-preparation
stat -c '%a %U %n' $P/runtime.env $P/agent.env $P/db.env           # 600 ubuntu
grep -c 'change-me' $P/db.env                                      # 0
comm -23 <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' ~/sandbox/.env | sort -u) \
         <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' $P/runtime.env | sort -u)     # no output
for k in DROPBOX_APP_KEY DROPBOX_APP_SECRET DROPBOX_REFRESH_TOKEN TRELLO_API_KEY TRELLO_TOKEN TRELLO_LIST_ID \
         CALENDAR_IMPL TEAM5_TOKEN_FILE TRACKER_IMPL; do
  a=$(grep -m1 "^$k=" ~/sandbox/.env | sha256sum); b=$(grep -m1 "^$k=" $P/runtime.env | sha256sum)
  [ "$a" = "$b" ] && echo "$k same" || echo "$k DIFFERENT"
done
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=$/EMPTY: \1/p' $P/runtime.env $P/agent.env
awk -F= '/^[A-Za-z_][A-Za-z0-9_]*=/{ if ($0 ~ /[[:space:]]#/ || $0 ~ /\$\{/) print FILENAME": line "NR": "$1 }' $P/runtime.env $P/agent.env
```

Then the Python check of 10.3 with `DB_ENV=$P/db.env ORIGIN_HOST=syncflow.duckdns.org`.

Expected: no missing names; every key `same` (gate G6); at most `EMPTY: FORWARDED_ALLOW_IPS` (known, B-16); no lint lines; roles
and passwords `True`; sign-in `1`; origin `True`; flags `['0','0','0']`; calendar/tracker the same as M1's (check above); model
`fake`. **No-go** on `DIFFERENT` until Dayana decides.

### 12.5 Preserve the M1 inputs

```bash
# [prod SSH]
d=$(date -u +%Y%m%d-%H%M); B=~/m2-release-backup-$d; install -d -m 700 "$B"; echo "$B"
cp -p ~/sandbox/.env "$B/env.m1"
sudo sh -c "sha256sum /home/ubuntu/sandbox/secrets/* > $B/secrets.sha256; chown ubuntu $B/secrets.sha256; chmod 600 $B/secrets.sha256"
sudo cp -a /etc/nginx "$B/nginx"
git -C ~/sandbox rev-parse HEAD > "$B/m1-commit"; chmod 600 "$B"/m1-commit
```

**Restoring the M1 inputs** (before 13.2 finalizes; the failure action for 12.6 to 12.8):

```bash
# [prod SSH]
sudo docker stop document-storage-db 2>/dev/null || true          # the volume is kept
cd ~/sandbox && git checkout --detach "$(cat $B/m1-commit)"
install -m 600 "$B/env.m1" ~/sandbox/.env
sudo docker compose up -d --no-build --force-recreate api           # M1's compose.yaml at 483e58c
```

then 20 of 20 and the authenticated provider check.

### 12.6 First-deployment files and M1 recreated with them (D-1)

```bash
# [prod SSH]
install -m 600 ~/.docstore/m2-auth-preparation/runtime.env ~/sandbox/.env.m2-first
sed -i 's/^FORWARDED_ALLOW_IPS=.*/FORWARDED_ALLOW_IPS=10.254.254.3/' ~/sandbox/.env.m2-first
grep -c '^FORWARDED_ALLOW_IPS=10\.254\.254\.3$' ~/sandbox/.env.m2-first    # 1
grep -c '^PRODUCTION_SLACK_SIGN_IN=1$' ~/sandbox/.env.m2-first             # 1
grep -c '^PRODUCTION_USER_[A-Z]*_OAUTH=1' ~/sandbox/.env.m2-first          # 0
install -m 600 ~/.docstore/m2-auth-preparation/agent.env ~/sandbox/agent.env.m2-first
sed -i '/^FORWARDED_ALLOW_IPS=/d' ~/sandbox/agent.env.m2-first             # absent until 13.4 (an empty value is refused)
install -m 600 ~/sandbox/.env.m2-first ~/sandbox/.env
cd ~/sandbox && git rev-parse HEAD                                          # still 483e58c
sudo docker compose up -d --no-build --force-recreate api
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health      # 200
```

M1 reads only its own names and ignores the rest. Go: `200`; 20 of 20; authenticated `/health/provider` `200` (the shared Dropbox
credential still works, B-4). There is no read-only Team 4/5 check: `scripts/smoke_team4_issue_tracker.py` and
`scripts/smoke_team5_calendar.py` **create and delete** a card and an event; run them only with Dayana's agreement.

### 12.7 Database, agent file, checkout, PostgreSQL

```bash
# [prod SSH]
install -m 600 ~/.docstore/m2-auth-preparation/db.env ~/sandbox/db.env
install -m 600 ~/sandbox/agent.env.m2-first ~/sandbox/agent.env
cd ~/sandbox && git fetch origin hw3-milestone2
[ "$(git rev-parse FETCH_HEAD)" = "<RELEASE_SHA>" ] && git checkout --detach <RELEASE_SHA>
git status --porcelain --untracked-files=no                       # nothing
```

Put the backup public key into `~/sandbox/infra/db/backup-recipients.txt` (8.6). Pull and prepare:

```bash
# [prod SSH]
REF=<image_reference>; WANT=<image_id>
sudo docker login ghcr.io -u <read user>        # only if private; token typed at the prompt
sudo docker pull "$REF"; sudo docker logout ghcr.io
[ "$(sudo docker image inspect "$REF" --format '{{.Id}}')" = "$WANT" ] && echo "image id equals manifest"
sudo scripts/release_data.sh "$REF"
```

Expected: `db_ready ... volume=docstore-pgdata`; `schema current=none expected=0010`; `empty database: nothing to back up before
the first migration`; `migrate_ok revision=0010`; five `ok`; `release_data_ok`. Shini reviews:

```bash
# [prod SSH]
sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' \
  <<< "SELECT has_table_privilege('docstore_app','provider_oauth_transactions','DELETE');"     # t
sudo ss -ltnp | grep 5432                                          # nothing
sudo docker network inspect docstore-backend -f '{{.Internal}}'    # true
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health    # M1 still 200
```

### 12.8 Gateway

```bash
# [Git Bash] rendered files hold the address: keep them out of the repository and delete them afterwards
python scripts/render_gateway_config.py --domain "$PROD_DOMAIN" --domain-cert-name docstore-domain \
  --address <production address> --address-cert-name docstore-ip --out prod-gateway
```

Install as GATEWAY-AUTH stage A step 4 (confirm the certificate names with `sudo nginx -T 2>/dev/null | grep ssl_certificate`).
Go: `nginx -t` ok; 20 of 20; authenticated provider check `200`; `https://$PROD_DOMAIN/v1/projects` answers `404` from M1 (nothing
exposed). Failure: copy `$B/nginx/sites-available` back, `nginx -t`, reload.

### 12.9 Backup schedule

Corrected line (B-11), root's crontab so Docker needs no interactive `sudo`; update `<REF>` with each release:

```cron
15 3 * * * cd /home/ubuntu/sandbox && COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE=<REF> DB_BACKUP_ENVIRONMENT=oci scripts/db/backup.sh >> /home/ubuntu/docstore-backup.log 2>&1
```

The first `backup.sh` builds `document-storage-db-tools:17.12` on the host: run it once by hand after 13.2, outside busy hours;
last log line `backup_ok`. Copy each backup to the off-host folder (5.6) and record its checksum.

## 13. Production deployment and activation

| | |
| --- | --- |
| **Owner** | Yashwanth dispatches; a teammate approves `oci-m2-digest-deployment`; Dayana (sign-in, providers, users); Shini (database) |
| **Preconditions** | All of 12; freeze holding; tip equals `RELEASE_SHA`; no `reservation.json` |
| **Evidence** | 13.8 |

### 13.1 Checklist

Tip unchanged; 11.3 signed; M1 on the first-deployment file; data stack `0010`; gateway installed; boot-volume backup `AVAILABLE`;
address certificate valid; stop switches known to everyone on call
([LAUNCH-READINESS section 4](LAUNCH-READINESS.md#4-rollout-plan-and-stop-action-rubric-105)).

### 13.2 Fail-closed first deployment

```bash
# [Git Bash]
gh workflow run deploy-image-oci.yml --ref hw3-milestone2 -f release_sha="$RELEASE_SHA" -f publication_run_id="$PUBLISH_RUN_ID"
gh run list --workflow deploy-image-oci.yml --limit 3 --json databaseId,headSha,status --jq '.[]|"\(.databaseId) \(.headSha) \(.status)"'
export DEPLOY_RUN_ID=<run id>; gh run watch "$DEPLOY_RUN_ID"
```

The approver checks the inputs equal the recorded `RELEASE_SHA` and `PUBLISH_RUN_ID`. The tool verifies the M1 baseline
(identity, user, loopback, readiness, **environment equals `.env`**), tags `document-storage-rollback:legacy-<deployment id>`, checks
schema `0010`, starts the API and agent (both now on `agent-api`), the runner checks outside, then `finalize`. Expected:
`host_verified_pending_external_checks`, then `succeeded`. Artifact `digest-deployment-<run>-<attempt>`.

**Automatic rollback** (a sign-in setting refused at start, readiness failure, outside check failure): M1 restored (API only),
verified outside (`rollback_succeeded`); the workflow ends red on purpose. `manual_recovery_required` or `unconfirmed`: read
`~/sandbox/.release-state/last-outcome.json` and the reservation; `recover` with the same deployment id
([recovery procedures](HW3-M2-DISPOSABLE-RUNBOOK.md#recovery-procedures-phase-3-2026-12-01)); never delete the reservation.

### 13.3 Verify

```bash
# [prod SSH]
for p in 8000 8001; do for u in /health /health/ready /; do printf '%s %s ' $p $u; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$p$u; done; done
curl -s http://127.0.0.1:8000/metrics | grep build_info
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['git_commit_sha'],k['image_reference'],k['image_id'])"
sudo docker ps --format '{{.Names}} {{.Status}}'; sudo docker image ls document-storage-rollback
```

Go: all `200`; identity equals the manifest; three containers; both rollback tags; 20 of 20; authenticated provider check `200`.
Expected while fail-closed: `https://$PROD_DOMAIN/v1/auth/slack/start` is refused by the API (`403`).

### 13.4 Trust: discover, rebaseline once, prove

```bash
# [prod SSH]
sudo docker inspect -f '{{.Name}}{{range $n, $net := .NetworkSettings.Networks}} {{$n}} gw={{$net.Gateway}}{{end}}' \
  document-storage-api document-storage-agent
B=~/m2-release-backup-<stamp from 12.5>
cp -p ~/sandbox/.env "$B/env.m2-first"; cp -p ~/sandbox/agent.env "$B/agent.env.m2-first"
sed -i 's/^FORWARDED_ALLOW_IPS=.*/FORWARDED_ALLOW_IPS=<GW>,10.254.254.3/' ~/sandbox/.env
printf 'FORWARDED_ALLOW_IPS=%s\n' '<GW>' >> ~/sandbox/agent.env
CID=$(python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['compatibility']['compatibility_id'])")
cd ~/sandbox && python3 -m scripts.deploy_release rebaseline --compose-file compose.production.yaml \
  --runtime-env "$HOME/sandbox/.env" --agent-env "$HOME/sandbox/agent.env" --secrets-dir "$HOME/sandbox/secrets" \
  --state-dir "$HOME/sandbox/.release-state" --authorized-image-repository ghcr.io/dayana20/sandbox \
  --deployment-id rebaseline-trust-$(date -u +%Y%m%d%H%M) --confirm "$CID" --docker-sudo
```

`<GW>` is the gateway of `document-storage-production_default` (the same for both containers). `~/sandbox` is at `RELEASE_SHA`, so
its Compose file is the released one. Expected: `rebaselined`; then the four requests of GATEWAY-AUTH step 9 with the production
host: `401`, `403`, `403`, `401`; then `lab_gateway_checks.sh "$PROD_DOMAIN"` all `PASS`. **Failure** (service down):
`install -m 600 "$B/env.m2-first" ~/sandbox/.env`, `install -m 600 "$B/agent.env.m2-first" ~/sandbox/agent.env`, same command, same
`--confirm "$CID"`.

### 13.5 Providers, one at a time

Dropbox, Trello, Calendar: save the current `.env` in `$B`, set one flag with `sed -i`, rebaseline with the current compatibility
id, run that provider's rows with `U1`. Same failure action.

### 13.6 Real model, when authorized

Blocked until the owner authorizes a key and a spending limit. In `~/sandbox/agent.env` (editor, `set +o history`):
`AGENT_MODEL_PROVIDER`, `AGENT_MODEL_NAME`, the matching key, `AGENT_PRICE_INPUT_PER_MTOK`, `AGENT_PRICE_OUTPUT_PER_MTOK`;
rebaseline. The tool refuses a live provider without name and key. Pause new runs at once if needed:
`sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused`.

### 13.7 Two users and the restricted launch (gate G9)

One pass with `U1`, `U2`: the matrix rows whose Env includes `Prod` and that are marked `G`. Then 15
minutes with no 5xx and memory within limits, and open to the restricted audience (at most 10 simultaneous users, test accounts,
files of 10 MiB or less).

### 13.8 Rollback triggers and evidence

Roll back (section 15) on any cross-user read or unapproved write, a readiness failure, 5xx above 5 % over 5 minutes or 1 % over a
day, a failed outside check. Pause first (stop switches) for a missed target, an alert, swap above 1 GiB or memory below 200 MiB
for 5 minutes, a stuck run, or the model spending limit
([readiness section 9](HW3-M2-OPERATIONAL-READINESS.md#9-staged-production-rollout)).

Evidence (`docs/evidence/release/production-<date>.md`, sanitized): publication and deployment run ids, manifest, identity lines,
each rebaseline line with compatibility ids, outside check outputs, matrix results, first backup id and off-host checksum. Evidence
PRs merge **after** section 16.

#### Rapid stop and rollback decision table

Containment does not itself authorize recovery or resume. Pause files disappear when a container restarts; use the documented
environment setting for a lasting pause. Never rerun an interrupted or uncertain write to make a check pass. Never use a database
restore for an application-image failure, and never use an application rollback to claim corrupted data was recovered.

| Trigger | Immediate action | Correct recovery path | Resume condition and evidence |
| --- | --- | --- | --- |
| Publication lacks approval, a validated manifest or configuration-image identity | Stop before deployment; do not pull, register or dispatch | Fix and rerun the protected publication workflow with non-author approval | Green publication summary, immutable manifest and matching tested/registry configuration identity |
| Deployed API/agent identity differs from the authorized manifest or known-good record | Do not finalize; stop new agent work and risky approvals | Application rollback: allow automatic rollback; if `manual_recovery_required` or `unconfirmed`, use `deploy_release.py recover` exactly as the release runbook specifies | `rollback_succeeded`; exact prior local image identity; expected containers; readiness and outside checks pass |
| Any cross-user read/action, wrong provider account, unapproved effect or credential exposure | **Security stop:** pause agent and writes immediately; close the launch; preserve sanitized evidence | Application rollback if introduced by the release; separately reconcile any provider effect; the credential owner revokes/rotates exposed material out of band. Do not resume by accepting a restriction | Zero further effects, affected credential rotated, exact prior identity, isolation/approval rows rerun and independently verified; new signed no-go/go decision |
| Health/readiness failure or any failed external/gateway check after deployment | Do not finalize; pause new work | Application rollback to the recorded known-good image | Health/readiness and every outside check pass on the exact rollback identity |
| Unexpected API 5xx/no-answer rate above 5% for 5 minutes or above 1% for a day | Pause new agent work and approvals; declare the release unhealthy | Application rollback when attributable to the release; otherwise contain the failing dependency and keep launch closed | Eligible counts/window recorded; rollback identity and outside checks pass; error rate returns below target |
| Latency/agent target missed, alert fires, available memory below 200 MiB or swap above 1 GiB for 5 minutes | Pause new agent work; stop uploads/bulk work; do not change limits in place | Remove competing work and diagnose. Roll back only for a release regression or persistent readiness/resource failure | Resource/status snapshot, valid sample sizes, alert clear and healthy readiness; explicit operator resume decision |
| Container OOM, unexpected restart or memory at/over its limit | Pause agent and writes; preserve container/status evidence | Application rollback if caused by the release; otherwise keep closed for host recovery | Zero new restarts/OOMs, resources within limits, exact identity and outside checks pass |
| Stuck, `running`, `uncertain` or interrupted workflow with possible provider effect | Pause agent; pause writes if an effect may have occurred; never retry blindly | D1/D2/operator reconciliation; read the provider state before any owner-authorized action | Final workflow state, effect reconciliation, no duplicate, no unapproved effect and attributable owner decision |
| Model spending limit reached or model authorization revoked | `sudo docker exec document-storage-agent touch /tmp/docstore-agent.paused` | Keep the agent paused; change authorization/budget only through the owner | Owner records authorization and budget; a controlled post-resume run succeeds once |
| Risky approvals must stop while reads/rejections remain available | `sudo docker exec document-storage-api touch /tmp/docstore-writes.paused` | Diagnose; roll back only if the release caused the fault | Approval is refused before any write, reject/read remain safe, and one controlled approval succeeds after authorized resume |
| Confirmed database loss or corruption | Stop writes and agent; team decides the recovery point; do not overwrite the live volume | Database recovery only: restore to a separate volume, verify, then promote with the approved tools | Non-author verification, RPO/full RTO, restored data, volume/fingerprint change and approval/provider-effect reconciliation recorded |
| Docker image-store migration failure | Stop; do not deploy M2 images | Docker-store rollback plan **only before 12.7** | Docker/production M1 health and store identity verified. After 12.7 this path is forbidden because it hides M2 images/containers |
| Rollback result is `manual_recovery_required`, `unconfirmed`, or outside checks still fail | Keep both stop controls active; do not finalize, publish a release or reopen launch | Follow the matching recovery procedure and escalate to the named owner; do not improvise another rollback type | Attributable `rollback_succeeded`, exact identity, healthy checks and independent confirmation |

Run the two stop-switch drills and D1/D2 only on the lab. Production uses these controls only to contain a real condition; never
inject a production failure to prove them. Any security stop, missing approval, identity mismatch, unsuccessful recovery or
unattributed result keeps the launch recommendation **not ready**.

## 14. Observability and launch evidence (Annie's handoff)

Annie is unavailable for the rest of 2026-12-02; these are her open items, reassigned. Each produces a file she can review.

**Tunnel** used by 14.2 and 14.3 (keeps `/metrics` on loopback; no webhook on the VM):

```bash
# [Git Bash] leave running in its own window
ssh -N -L 18000:127.0.0.1:8000 -L 18001:127.0.0.1:8001 <lab or prod>
```

| ID | Task | Owner | Preconditions | Commands | Expected | Evidence | On failure |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 14.1 | VM section of [SLO-RESULTS.md](SLO-RESULTS.md): after the integrated release, the same measurements as "OCI VM baseline before the integrated release" | Yashwanth | 13.3 (production); once on the lab too after 10.8 | `[prod SSH]` `sudo docker ps --format '{{.Names}} {{.Status}}'`; `sudo docker stats --no-stream`; `free -m`; `swapon --show`; `df -h /`; `uptime`; `curl -s http://127.0.0.1:8000/health`; `curl -s http://127.0.0.1:8000/metrics \| grep build_info` | Three containers; API below 512 MiB, agent below 192, database below 192; available memory and swap recorded | New subsection "OCI VM after the integrated release (<date>)" with the same table columns | Memory below 200 MiB available or swap above 1 GiB: pause new agent work; record it |
| 14.2 | Live alert delivery and recovery | Yashwanth runs; a non-author (Laya or Dayana) confirms receipt | Tunnel to the **lab** (a deployed host; stopping production's agent is not needed); webhook from the team's secrets | `[Git Bash]` `read -s ALERT_SLACK_WEBHOOK_URL && export ALERT_SLACK_WEBHOOK_URL`; `python -m scripts.observability.alerts --api http://127.0.0.1:18000 --agent http://127.0.0.1:18001 --interval 10 --evidence docs/evidence/observability/alerts-lab-<date>.jsonl`; `[lab SSH]` `sudo docker stop document-storage-agent`, wait for the message, then `sudo docker start document-storage-agent` | `agent_unavailable` posted after about 30 s; a teammate confirms; "cleared" within one interval after the start | The drill table in [runbooks/observability.md](runbooks/observability.md#alert-drill) (new dated record), screenshot cropped, `alerts.jsonl` | No message: check the webhook and the checker's output; a container not back: `sudo docker start`, then `/health` |
| 14.3 | Status view | Yashwanth | Tunnel | `[Git Bash]` `python -m scripts.observability.status --api http://127.0.0.1:18000 --agent http://127.0.0.1:18001 --window 60 --markdown docs/evidence/observability/status-prod-<date>.md` | Both services healthy with release `RELEASE_SHA`; nothing `UNKNOWN`; model cost shown once prices are set | The Markdown file | `UNKNOWN`: the tunnel or `/metrics`; fallback in [runbooks/observability.md](runbooks/observability.md#if-the-operations-view-or-alerts-are-down) |
| 14.4 | Final launch recommendation | Yashwanth drafts; the team signs | 11.3, 13.7, 14.1 to 14.3 | Edit "Launch recommendation" in SLO-RESULTS and the decision line in LAUNCH-READINESS section 5 | One of ready / ready with restrictions / not ready, with the restrictions, the missed 5 s first-feedback target stated, names and date | The two edits in one PR after section 16 | Disagreement: "not ready" until resolved |
| 14.5 | Confirm merged [PRODUCT-BRIEF.md](PRODUCT-BRIEF.md) and review [staff onboarding](STAFF-ONBOARDING.md) | Dayana | Product brief merged; onboarding draft completed | `grep -n "TO FILL" docs/PRODUCT-BRIEF.md` prints nothing; confirm onboarding contacts, limits and project-board link | Real statements only; no invented evidence | PR | Correct only attributable facts; otherwise record the review decision |
| 14.6 | Signed-in agent run through the trusted HTTPS gateway | Dayana; Yashwanth on call | 10.8 (lab) / 13.4 (prod); `U1` signed in | `[Git Bash]` `DOCUMENTAGENT_API_URL=https://<origin> DOCUMENTAGENT_AGENT_URL=https://<origin>/agent documentagent ask "Which projects do I have?"`; browser: console `fetch('/v1/me').then(r=>r.json()).then(m=>fetch('/agent/v1/agent/runs',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':m.csrf_token},body:JSON.stringify({message:'Which projects do I have?'})})).then(r=>r.status)` | Answer lists `U1`'s own folders; the browser call `201`; status `completed` | Matrix `AGT-01` row | `502 execution_api_error (forbidden)`: the four-request proof (10.8/13.4); `401`: credential forwarding |
| 14.7 | Real production-mode workflow with the user's Trello list | Dayana | 14.6; Dropbox and Trello connected for `U1`; at least two open lists on the test board | `documentagent ask "Prepare my project review for <TESTKEY> on <date>"`; answer the list question | The agent asks which list; the proposal is `awaiting_approval`; the workflow's stored input equals the chosen list (the API's response does not return inputs; Shini or the operator reads it: `[lab SSH]` `sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' <<< "select inputs::json->>'trello_list_id' from workflows where id='<wf id>';"`) | Matrix `ISO-07` (part 1) | `400 Select a valid Trello list ID.` or `unknown_trello_list`: record the run id; Annie reviews |
| 14.8 | Explicit approval, then the document in the correct user's Dropbox | Dayana | 14.7 | Approve in the CLI; open `U1`'s Dropbox at `/projects/<TESTKEY>/reviews/`; open `U2`'s; operator: `curl -s -o /dev/null -w '%{http_code}' -u <gateway login> "https://<origin>/files?path=/projects/<TESTKEY>/reviews"` (the shared account) | One review document in `U1`'s Dropbox containing the chosen list's issues; none in `U2`'s; the shared account has no such file (`404`) | Matrix `ISO-07` (part 2); folder screenshots (names only) | A file in the wrong account: **security stop**, roll back (section 15) |
| 14.9 | Two-user isolation | Dayana | `U1` and `U2` fully connected to different accounts | Matrix `ISO-01` to `ISO-05` | `404` on every cross-user read or action | Matrix rows | **Security stop** |
| 14.10 | Confirm prompt/tools `2026-12-02.1` evaluation evidence | Claude; Annie reviews later | Merged evaluation artifacts at `57b9fc1` | `[Git Bash] git show --stat fc718e1 -- docs/evals/ services/agent/evals/` | Main re-run is 35/35 and targeted Trello-list evaluation is 5/5; prompt/tool versions, latency and cost are recorded | Committed files under `docs/evals/results/` and the results table in `docs/evals/README.md` | Missing or inconsistent evidence: stop submission and reconcile the committed artifacts; do not re-run without the key holder's approval |

## 15. Rollback: three different things

| | Application rollback | Database recovery | Docker image-store rollback |
| --- | --- | --- | --- |
| **Changes** | The API and agent containers, to the known-good image by local ID | Database contents, from an encrypted backup | Which image store Docker uses |
| **Never changes** | The database; documents, events and cards written | The live volume (restore goes to a new container; promotion repoints and keeps the old volume) | Data on disk |
| **Tool** | `deploy_release.py`: automatic; `recover`; `finalize` | `restore.sh`, `verify_restore.sh`, `promote_restore.sh` ([DATABASE-RECOVERY](runbooks/DATABASE-RECOVERY.md)) | [Migration plan section 8](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md) |
| **Target** | First production deployment: the M1 legacy baseline. After `finalize`: the last finalized M2 release, under the files it was recorded with | The chosen backup; loses every write after its snapshot | The retained containerd store |
| **When** | Readiness or outside-check failure; 13.8 | Data lost or corrupt, by team decision | **Only before 12.7.** Afterwards it would hide the M2 images and containers |
| **Side effects** | Rollback to M1 removes the agent; schema stays `0010`; the `agent-api` network stays | `promote_restore.sh` writes `DB_VOLUME_NAME` into `.env`: fingerprint change, rebaseline before the next release; reconcile approvals and provider effects | Docker restart, minutes of outage |

Migrations are not reversed (`downgrade` drops the tables of `0005` to `0009`). Returning to M1 after the first M2 release is
finalized is a manual emergency procedure (stop the M2 containers, check out `483e58c`, restore `env.m1`,
`docker compose up -d --no-build api`, move `.release-state/` aside before any later release); not rehearsed; owner's decision.

### Rollback/recovery event record

For every real rollback or recovery, create `docs/evidence/release/<environment>-recovery-<UTC>.md` with sanitized values only:

| Field | Required value |
| --- | --- |
| Environment / UTC trigger and detection time | **PENDING** |
| Trigger / affected gate / observed user impact | **PENDING** |
| Authority and operator | **PENDING** |
| Authorized manifest and identity before action | **PENDING** |
| Containment used and confirmation it took effect before another write | **PENDING** |
| Recovery type | **PENDING:** application rollback / database recovery / Docker-store rollback |
| Tool outcome and duration | **PENDING** |
| Identity or database-volume fingerprint after action | **PENDING** |
| Database/provider effects preserved or reconciled | **PENDING** |
| Health, readiness and outside-check results | **PENDING** |
| Independent verifier | **PENDING** |
| Resume/no-go decision, restrictions and signer | **PENDING** |

Do not record secrets, addresses, cookies, user identifiers, provider content, request paths, plan hashes or raw logs. An event is
not closed until its expected final identity/data state, external checks and independent verification are recorded.

## 16. GitHub Release

| | |
| --- | --- |
| **Owner** | Yashwanth; the team chooses the tag name |
| **Preconditions** | 13.7 passed; 14.4 signed |
| **Failure** | Wrong notes: `gh release edit`; never delete and re-create a tag others may have fetched |

```bash
# [Git Bash] the tag must NOT start with deploy-oci-
gh release create hw3-m2-<version> --target "$RELEASE_SHA" --title "HW3 Milestone 2: <version>" --notes-file release-notes.md
gh release upload hw3-m2-<version> "release-$PUBLISH_RUN_ID/release-manifest.json"
```

Notes (sanitized): commit, image reference by digest, image ID, publication and deployment run ids, migration head `0010`, matrix
summary, known limitations (checklist section 4), rollback identity. Then lift the freeze and merge the evidence PRs.
