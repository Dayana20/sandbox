# HW3 Milestone 2: final integration, validation and production release runbook

Written 2026-12-02 from `origin/hw3-milestone2` at **`721326a`** (PRs #103, #104 and #106 merged; CI green on that
commit). Rechecked after PR #108 (docs only, merged 16:55 UTC as `37f493e`): no code changed. **This document executes nothing.** Neither VM was accessed while writing it, no credential was read, no
workflow was dispatched and no image was published. Every command below is **written, not run**, unless a result is
quoted with its source.

Companions:

- [HW3-M2-FINAL-VALIDATION-MATRIX.md](HW3-M2-FINAL-VALIDATION-MATRIX.md): the live tests, with IDs used below (`AUTH-*`, `PROV-*`, `ISO-*`, `AGT-*`, `OBS-*`).
- [HW3-M2-FINAL-RELEASE-CHECKLIST.md](HW3-M2-FINAL-RELEASE-CHECKLIST.md): what the submission still needs.

This runbook links to the authoritative procedures instead of copying them. Where it adds steps, it says why.

## Contents

1. [Conventions](#1-conventions)
2. [Integration audit at `721326a`](#2-integration-audit-at-721326a)
3. [Blockers and decisions](#3-blockers-and-decisions)
4. [Critical path](#4-critical-path)
5. [Phase 4: independent recovery completion](#5-phase-4-independent-recovery-completion)
6. [Phase 5B: integrated lab deployment](#6-phase-5b-integrated-lab-deployment)
7. [Phase 5C: live validation](#7-phase-5c-live-validation)
8. [Phase 6A: official publication](#8-phase-6a-official-publication)
9. [Phase 6B: the published digest on the lab](#9-phase-6b-the-published-digest-on-the-lab)
10. [Phase 6C: production preparation](#10-phase-6c-production-preparation)
11. [Phase 6D: production deployment and staged activation](#11-phase-6d-production-deployment-and-staged-activation)
12. [Rollback: three different things](#12-rollback-three-different-things)
13. [Phase 6E: GitHub Release and evidence](#13-phase-6e-github-release-and-evidence)

## 1. Conventions

### Where each command runs

Every command block starts with one of these labels. A block without one is not a command.

| Label | Where | Shell |
| --- | --- | --- |
| `[PowerShell]` | The operator's Windows laptop | Windows PowerShell 5.1 |
| `[Git Bash]` | The operator's Windows laptop, in a clone of the repository | Git Bash (POSIX `sh`) |
| `[lab SSH]` | The disposable VM, hostname `dsam2lab*`, over the operator's SSH session | `bash` as `ubuntu` |
| `[prod SSH]` | Production, hostname `document-storage-api`, over the operator's SSH session | `bash` as `ubuntu` |
| `[browser]` | A browser on the laptop | n/a |

`ssh <lab>` and `ssh <prod>` mean the operator's own SSH configuration entries. **No address appears in this
document**; take addresses from your local settings (`infra/terraform/scripts/adoption/adoption_checks.py get public_ip`
prints production's; the disposable state folder holds the lab's).

### Rules carried over from the existing runbooks

- Never `cat` an env file, never put a secret on a command line, never paste output that contains a value into a chat,
  PR or commit. The checks below print **names, booleans and counts only**.
- Docker needs `sudo` on both VMs.
- On a release host, **never run plain `docker compose ...` in `~/sandbox`**. `compose.yaml` there is the development
  file (`build: .`, project `sandbox`, which owns production's M1 container). Use `compose.data.yaml` (database),
  `compose.production.yaml` (through the release tool only), or `scripts/db/*.sh` with
  `COMPOSE_FILE=compose.data.yaml`, as `scripts/recovery/backup.sh` does.
- Do not push a tag matching `deploy-oci-*`: it starts the Milestone 1 workflow, which builds on the host.
- Do not run `terraform apply` for the disposable environment: its `user_data` embeds the Nginx config, and a changed
  config replaces the instance ([GATEWAY-AUTH section 6](HW3-M2-GATEWAY-AUTH.md#6-lab-deployment-checklist)).
- `alembic downgrade`, `docker compose down -v`, `docker volume rm` and `docker system prune` are never part of any step here.

### Variables

Set once per shell. Values are identifiers, not secrets.

```bash
# [Git Bash]
export GH_REPO=Dayana20/sandbox                 # gh reads GH_REPO
export IMAGE_REPO=ghcr.io/dayana20/sandbox      # lower-case, as publish-image.yml derives it
export LAB_DOMAIN=syncflow-m2-lab-61202.duckdns.org
export PROD_DOMAIN=syncflow.duckdns.org
export RELEASE_SHA=<full 40-character SHA, frozen in 8.1>
export PUBLISH_RUN_ID=<publish-image.yml run id, from 8.2>
```

### Owners

| Name | Area in this runbook |
| --- | --- |
| **Yashwanth** | Operator for both VMs, gateway, release tooling, publication dispatch, backups off-host |
| **Dayana** | Repository owner (environments, approvals, package visibility), sign-in and provider apps, callbacks |
| **Annie** | Agent service, D1/D2, model configuration, alerts and stop switches |
| **Shini** | Database, migrations, restore procedure |
| **Laya** | CLI, Slack bot (optional) |
| **Independent operator** | Someone who did not write the recovery runbook: Laya, Dayana or Shini ([readiness section 8](HW3-M2-OPERATIONAL-READINESS.md#8-independent-teammate-exercise-handoff)) |
| **Approver** | A teammate other than the dispatcher, for each protected environment (self-review is prevented) |

## 2. Integration audit at `721326a`

### 2.1 Repository state (read 2026-12-02)

| Item | State |
| --- | --- |
| `hw3-milestone2` tip | `721326a92da49cba140f00a3be4bdd5f8e58f5e5`, "Merge pull request #104" |
| CI on the tip | `CI` push run `46914587898` and PR run `46914603380`: **success** ("Test and Validate"; the real-Dropbox conformance job skipped on one, passed on the other) |
| Migration head | **`0010`** (`0010_app_role_delete_grants`, revises `0009`). Linear chain `0001` → `0010`; one head |
| Migrations `0005` to `0010` | Additive in `upgrade()` (create table, create index, one nullable column, one `GRANT`); every `drop` is in `downgrade()`. Checked by reading the files |
| Role grants | `0010` grants `docstore_app` `DELETE` on `provider_oauth_transactions`, the only table the API deletes from (`app/auth/database_connection_store.py`). No other `DELETE` by the API was found |
| Registered workflows | `ci.yml`, `deploy-image-oci.yml`, `deploy-oci.yml`, `publish-image.yml`, `terraform.yml`, all `active` |
| Environments | `ghcr-publishing` and `oci-m2-digest-deployment`: required reviewers and a custom branch policy. `production` (M1): no rules |
| GHCR package | **None yet** (`users/Dayana20/packages/container/sandbox` returns 404). The first publication creates it |
| Existing releases | `0.2.0` (HW2 M3, latest) and `v1.1.0`. No HW3 release |

### 2.2 Open pull requests

| PR | Head → base | State | Relevance |
| --- | --- | --- | --- |
| #108 | `yashwanth-hw3-m2-migration-evidence` → `hw3-milestone2` | **Merged** 2026-12-02 16:55 UTC (`37f493e`), docs only | Production image-store migration evidence ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)) |
| #105 | `laya/slack-bot` → `hw3-milestone2` | Open, CI green, **changes requested**, GitHub says mergeable | Optional Slack bot. **Not part of the core release.** Its migration is a blocker for itself only (B-6) |
| #107 | `hw3-milestone2` → `hw3-milestone1` | "DO NOT MERGE" | The milestone submission PR. Leave it |
| #54, #19, #14, #13 | Earlier milestone submissions into `hw3-milestone1-base`, `yashwanth`, `milestone-2-base`, `milestone-1-base` | Open | Leave them ([AGENTS.md](../AGENTS.md): never merge into `main`, `yashwanth` or the `milestone-*-base` branches) |

Branch `yashwanth-hw3-m2-slack-gateway` (`853629f`, optional Slack routes at the gateway) has no PR and is **not merged**
here. Annie has **no open PR and no unmerged commit** on `annie/hw3-observability` or `annie/hw3-agent`.

### 2.3 Component compatibility

| Pair | Status at `721326a` | Evidence |
| --- | --- | --- |
| CLI ↔ gateway ↔ API, PKCE | **Compatible in code.** The access token is `sfcli_` plus `token_urlsafe(32)` (43 characters), exactly the shape the gateway forwards and `app/auth/deps.py` accepts. `/v1/auth/cli/{authorize,consent,approve,token,revoke}` are exempt from the Basic login | `app/auth/cli_oauth_store.py`, `infra/nginx/document-storage.conf` lines 68-71, `tests/gateway_routes.py` |
| Browser ↔ gateway ↔ API | **Compatible in code**, tested in a real Nginx with a real production-mode API (`tests/test_gateway_end_to_end.py`). Not run against real Slack | [GATEWAY-AUTH section 8](HW3-M2-GATEWAY-AUTH.md#8-what-the-tests-prove-and-what-they-do-not) |
| Agent ↔ API, production mode | **Broken.** Finding A: the agent calls `http://api:8000`; the API's origin check refuses it (`403`). Two strict `xfail`s pin it | `tests/test_gateway_end_to_end.py:405,416` |
| Agent project discovery | **Wrong account.** Finding B: `HttpExecutionApi.list_projects` calls `GET /files?path=/projects` (shared Dropbox, gateway login) instead of `GET /v1/projects` | `services/agent/api_client.py:84` |
| Agent workflows, production mode | **Broken (newly found, B-1).** With `PRODUCTION_SLACK_SIGN_IN=1`, `POST /v1/workflows` requires `inputs.trello_list_id` and refuses without it (`400 Select a valid Trello list ID.`). The agent's tools never send it | `app/api/routes/v1_workflows.py:138-146`, `services/agent/tools.py:184,202-206` |
| API ↔ database | Head `0010`; the release tool refuses unless the database is exactly at the image's head; `/health/ready` serves `current` and `ahead`, so an older release stays ready on a newer schema | `scripts/deploy_release.py`, `app/db/schema.py` |
| API ↔ gateway, trusted proxy | `FORWARDED_ALLOW_IPS` must list the exact gateway address; the release tool refuses empty, wildcard, names, networks, and sign-in without it | `scripts/deploy_release.py:414-441` |
| Release tool ↔ lab state | `compose.production.yaml` is unchanged since the lab's `d932d82`; the compatibility record format is unchanged, so advancing the lab checkout does **not** by itself force a rebaseline | `git diff d932d82 721326a` |

### 2.4 Configuration the final application reads, against the staged files

The staged files were not read. This compares the **names** the code reads with what the staging description says.

| Setting | Code at `721326a` | Staged (as described) | Gap |
| --- | --- | --- | --- |
| `PRODUCTION_SLACK_SIGN_IN` | Needs PostgreSQL, Slack id/secret, session secret ≥ 32, workspace ids, callback on the origin, valid `TOKEN_ENCRYPTION_KEY` | `1` in both | None, if every value is set (checked by the API at start) |
| `PRODUCTION_USER_{DROPBOX,TRELLO,CALENDAR}_OAUTH` | Each needs its credentials and an exact callback; Calendar needs a host name | `0` in both | Intended; turned on one at a time ([11.5](#115-providers-one-at-a-time)) |
| `FORWARDED_ALLOW_IPS` | Required when sign-in is `1`; **an empty value is refused** | Lab: candidate `172.19.0.1`. Production: **present and empty** | Production cannot deploy as staged; see [B-5](#3-blockers-and-decisions) and [11.2](#112-first-deployment-dark) |
| `DATABASE_URL` (API / agent) | `postgresql+psycopg`, user `docstore_app` / `docstore_agent` | Lab: matches existing roles. Production: new credentials | Checked without printing ([10.4](#104-staged-configuration-checks-names-and-booleans-only)) |
| `DROPBOX_APP_KEY`, `TRELLO_API_KEY` | **One variable each**, read by both the legacy shared path (M1 shared Dropbox refresh token; Team 4 `TRELLO_TOKEN`) and per-user OAuth | Production staged values unknown | **[B-4](#3-blockers-and-decisions)**: production values must equal M1's, or the legacy routes and Team 4 break |
| `CALENDAR_IMPL`, `TEAM5_TOKEN_FILE`, `TRACKER_IMPL`, `TRELLO_TOKEN`, `TRELLO_LIST_ID`, `DROPBOX_REFRESH_TOKEN`, `DROPBOX_APP_SECRET` | Legacy shared path; `team5`/`team4` must stay in production | Unknown whether copied into the staged production file | Names-only diff ([10.4](#104-staged-configuration-checks-names-and-booleans-only)) |
| Agent `FORWARDED_ALLOW_IPS`, pinned agent address | Needed **only if** Annie implements option A of finding A | Not staged | **Blocked** on Annie's design |
| `AGENT_MODEL_PROVIDER`, `AGENT_MODEL_NAME`, `ANTHROPIC_API_KEY`/`OPENAI_API_KEY`, `AGENT_PRICE_INPUT_PER_MTOK`, `AGENT_PRICE_OUTPUT_PER_MTOK` | The release tool requires the name and key for a live provider | `fake` | Real model only after authorization ([11.6](#116-real-model-when-authorized)) |
| `RELEASE` | Set by `compose.production.yaml`; **the release tool refuses it in an env file** | n/a | `OBSERVABILITY.md` section 9 step 4 says to put `RELEASE` in `.env`; do not follow that line (B-10) |
| `AGENT_PAUSED`, `WRITES_PAUSED` | Stop switches | Unset | Leave unset ([OBSERVABILITY section 7](OBSERVABILITY.md#7-overload-and-stop-controls)) |

## 3. Blockers and decisions

**Mandatory** blocks the core release (CLI, API, agent, gateway, database). **Optional** blocks only the Slack bot.

| ID | Blocker | Kind | Impact | Owner | Mandatory? |
| --- | --- | --- | --- | --- | --- |
| **B-1** | **Agent workflows omit `trello_list_id`.** In production sign-in mode every agent-started workflow is refused before it runs (`400`). Found while writing this runbook; no test covers it | Implementation defect (agent ↔ API contract) | No agent workflow can run in production, even after B-2 and B-3 | **Annie** (agent tools), with Dayana (API contract) and Laya (how a user's list is chosen) | **Yes** |
| **B-2** | Finding A: the agent's call to the API fails the production origin check | Known implementation gap | Every agent run fails with `502 execution_api_error` | **Annie** | **Yes** |
| **B-3** | Finding B: agent project discovery uses the shared Dropbox account through a gateway-protected route | Known implementation gap | `find_projects` uses the wrong account and fails in production | **Annie** | **Yes** |
| **B-4** | One `DROPBOX_APP_KEY` and one `TRELLO_API_KEY` serve both the legacy shared path and per-user OAuth | Configuration constraint (newly made explicit) | If the staged production values differ from M1's, M1's shared Dropbox refresh token and Team 4 Trello break as soon as the new `.env` is used, before any M2 code runs | **Dayana** (provider apps), **Yashwanth** (check on the VM, [10.4](#104-staged-configuration-checks-names-and-booleans-only)) | **Yes** |
| **B-5** | Production's trusted proxy address cannot be found before the first M2 deployment (the network is created by it), and the tool refuses sign-in without it | Ordering constraint (not a defect) | The first production deployment must run with sign-in **off** ("dark"), then sign-in is turned on by `rebaseline` | **Yashwanth** | **Yes** (procedure, [11.2](#112-first-deployment-dark)) |
| **B-6** | PR #105's draft migration is revision **`0010`** revising `0009`, the same id as the merged `0010`. Its replay-table cleanup also `DELETE`s, which needs a grant | Implementation defect in an open PR | Merging it as is gives Alembic two revisions with one id. Needs renumbering to `0011` (revises `0010`) with its own `GRANT DELETE` | **Laya**, **Shini** | No (optional) |
| **B-7** | No supported procedure deploys an **official** manifest to the lab: `deploy-image-oci.yml` targets `OCI_HOST` (production) only | Process gap | "Test the published digest on the lab" has no existing command | **Yashwanth** decides; [9](#9-phase-6b-the-published-digest-on-the-lab) recommends the rehearsal path | **Yes** (decision) |
| **B-8** | Phase 4 independent recovery exercise not done | Evidence gap | Gates every lab change and a Level 5 requirement | **Independent operator**, Yashwanth enables | **Yes** |
| **B-9** | Non-author database restore from an off-host copy, with RPO/RTO; no off-host destination chosen | Evidence and decision gap | Restoration evidence | **Shini**, a non-author; **Yashwanth** chooses the destination | **Yes** |
| **B-10** | `OBSERVABILITY.md` section 9 step 4 says to put `RELEASE` in `.env`; the release tool refuses that | Documentation defect | An operator following it is refused | **Annie** | No (do not follow the line) |
| **B-11** | `HW3-M2-DATABASE.md` section 8 step 7 cron line has no `COMPOSE_FILE=compose.data.yaml`, `DOCSTORE_IMAGE` or `sudo`; on a release host it would use the development `compose.yaml` | Documentation defect | A scheduled backup would fail or address the wrong project | **Shini** | Yes for backups; [10.9](#109-backup-schedule-and-off-host-copy) gives the corrected line |
| **B-12** | ~~PR #108 not merged~~ **Resolved**: merged 16:55 UTC as `37f493e`. The ordering rule still applies to this PR and any later documentation PR | Review | A merge after `RELEASE_SHA` is chosen makes the publication undeployable (8.6) | Reviewer | **Yes** (ordering) |
| **B-13** | GHCR package does not exist; the read credential's access to it is unproven | Configuration | Deployment pull fails if the read identity cannot see the new package | **Dayana** | **Yes** |
| **B-14** | No staff onboarding document exists | Documentation gap | Submission | Team (suggest Laya with Dayana) | **Yes** for the rubric item, if the sheet asks for it |
| **B-15** | The deploy workflow's external checks use `https://$OCI_HOST`, the address, which depends on the short-lived address certificate renewing (last reported expiry 2026-12-08) | Operational dependency | A lapsed address certificate fails the external checks and triggers a rollback | **Yashwanth** | **Yes** (check on release day) |

Decisions needed before Phase 6 (owner in brackets): how B-1/B-2/B-3 are fixed (Annie); B-7 lab path (Yashwanth);
off-host backup destination (Yashwanth); whether the alert checker runs on the laptop through a tunnel or on the VM
([11.8](#118-observability-on-the-deployed-host)) (Annie, Yashwanth); the GitHub Release tag name (team).

## 4. Critical path

```text
 NOW ─┬─ Phase 4 independent exercise on the lab (baseline d932d82) ───────────────┐
      ├─ Annie: B-1, B-2, B-3 fixed, xfail marks removed, reviewed, merged ─┐      │
      ├─ Dayana: B-4 confirmed, callbacks registered, B-13 package plan     │      │
      ├─ Yashwanth: read-only production checks (10.1-10.4), backup key,    │      │
      │             off-host destination, boot-volume backup                │      │
      └─ Review and merge this PR (#108 already merged) ────────────────────┤      │
                                                                            ▼      ▼
                                          FINAL INTEGRATED COMMIT  ──►  Phase 5B lab deployment
                                                                            │
                                                                            ▼
                                                     Phase 5C lab validation (matrix "Lab" rows)
                                                                            │
                                     FREEZE hw3-milestone2 ◄────────────────┘
                                            │
                                            ▼
                     Phase 6A publish ─► 6B published digest on the lab ─► go/no-go signed
                                                                            │
                                                                            ▼
                     6C production preparation ─► 6D dark deploy ─► sign-in ─► providers ─► model ─► two users
                                                                            │
                                                                            ▼
                                       6E GitHub Release, evidence, launch decision
                     (B-9 non-author restore runs in parallel after 5B; production backup evidence after 6D)
```

**Can run now** (no dependency on Annie): Phase 4; read-only production checks 10.1 to 10.4; OCI boot-volume backup;
backup key creation; provider callback registration for both domains; gateway render and review ([10.8](#108-gateway-configuration),
installing it on production is safe with M1 but is a production change that needs approval); reviewing and merging this PR.

**Must wait for Annie:** the final integrated commit, therefore Phase 5B onwards.

**Freeze rule.** From the moment `RELEASE_SHA` is chosen (8.1) until production is finalized and the GitHub Release
exists, **nothing merges into `hw3-milestone2`**, including documentation. Both workflows refuse a SHA that is not the
live branch tip, and the deployment workflow rechecks it after approval and immediately before deploying (8.6).

## 5. Phase 4: independent recovery completion

**Authoritative procedure:** [OPERATIONAL-READINESS section 8](HW3-M2-OPERATIONAL-READINESS.md#8-independent-teammate-exercise-handoff)
and the [runbook checklist](HW3-M2-DISPOSABLE-RUNBOOK.md#checklist-for-a-teammate-who-runs-this-independently). This
section adds the gates and acceptance criteria only. **The author of the recovery runbook does not perform it**, and
nothing in this repository performs it.

| | |
| --- | --- |
| **Owner** | Independent operator (performs); Yashwanth (access only, observes) |
| **Dependencies** | Lab healthy on `d932d82`; operator's OCI passphrase for `verify`; teammate's own SSH key pair |
| **Preconditions** | No change has been made to the lab since the recovery baseline; the lab's rehearsal registry is stopped; production unaffected |

### 5.1 Temporary access (operator)

1. Append the teammate's **public** key to the lab's `~/.ssh/authorized_keys` (never a private key).
2. Add the teammate's source address to the disposable security list's three rules (22, 80, 443)
   ([runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#when-your-address-changes-manual-change-2026-12-01)).
3. The teammate reads the gateway password on the VM (`~/rehearsal/gateway-password`, mode 600); it is never copied.
4. The teammate gets the lab's host-published test certificate for `curl --cacert`; never `-k`.

```powershell
# [PowerShell] operator, before handing over: the host is the disposable one, 0 failures
$env:OCI_CLI_PASSPHRASE = Read-Host 'OCI key passphrase'
.\infra\terraform\scripts\disposable\disposable.ps1 -Action verify -State deployed
Remove-Item Env:OCI_CLI_PASSPHRASE
```

### 5.2 Identity and baseline checks (teammate; stop if any fails)

```bash
# [lab SSH]
hostname                                   # starts with dsam2lab
cd ~/recovery/baseline && sha256sum -c SHA256SUMS
df -h / ; free -m                          # >= 3 GiB free disk, >= 150 MiB available, swap in use < 1.2 GiB
sudo docker ps --format '{{.Names}} {{.Status}}'          # exactly three, all healthy
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['deployment_id'],k['git_commit_sha'],k['image_id'],k.get('image_reference'))"
```

Expected: known-good commit `d932d82f28fe…`, the image ID and digest recorded in
[HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md); three healthy containers.

### 5.3 The exercise

The approved scenario is the failing release `C_port` with automatic rollback (readiness section 8, steps 2 to 7).
Experiment 3 (interrupted deployment) only if time allows. No other fault is injected.

### 5.4 Acceptance criteria (all must hold)

| # | Criterion | Evidence |
| --- | --- | --- |
| 1 | Performed by someone who did not write the recovery runbook; observer named | Evidence file, performer field |
| 2 | Safety checks in 5.2 passed before the fault | Listed in the file |
| 3 | Deployment of `C_port` reached `rollback_host_verified_pending_external_checks` without operator action | Tool output line |
| 4 | External checks run by the teammate with certificate verification on: `/health` 200, `/health/provider` 401, HTTP 301, ports 8000/8001 closed | Command list and results |
| 5 | `finalize` gave `rollback_succeeded`; `last-outcome.json` says candidate `failed`; **known-good unchanged** | `last-outcome.json` fields (no addresses) |
| 6 | Running image ID and registry digest equal the "before" record | Before/after table |
| 7 | `snapshot.py compare before.json after.json` prints `IDENTICAL`; baseline and canary hashes match | Output line |
| 8 | Detection, rollback, total recovery and outside outage measured | Seconds, with the method |
| 9 | Registry stopped, no override active, `disposable.ps1 -Action verify` passes, production `/health` unchanged | Operator's confirmation |
| 10 | Every improvised step written down | "Not covered by the runbook" field |

**Go/no-go.** Go to Phase 5B only when criteria 1 to 9 hold and the evidence file
(`docs/evidence/recovery/independent-exercise-<date>.md`, template in readiness section 8) is in a PR. A failed
criterion is recorded as failed, not retried silently.

**Failure action.** If the rollback does not complete, the teammate stops and the operator follows the
[recovery procedures](HW3-M2-DISPOSABLE-RUNBOOK.md#recovery-procedures-phase-3-2026-12-01) (`recover`, never deleting
`reservation.json` by hand). The lab is not advanced until it is back on `d932d82` and verified.

### 5.5 Cleanup (operator, same day)

Remove the teammate's key line from `authorized_keys`; remove their address from the three rules; confirm
`rehearsal-registry` is stopped (`sudo docker ps -a --filter name=rehearsal-registry`); re-run `verify`.

### 5.6 Separate requirement: database restoration, off-host backup, RPO and RTO

The recovery exercise above **does not** cover the database. B-9 is a separate exercise:

| | |
| --- | --- |
| **Owner** | A non-author performs (not Shini); Shini supports; Yashwanth provides the off-host copy |
| **Where** | The lab, after Phase 5B (schema `0010`, synthetic data). Production data is never copied to the lab |
| **Procedure** | [DATABASE-RECOVERY.md section 3](runbooks/DATABASE-RECOVERY.md#3-restore-from-a-backup-only-if-the-data-is-gone-or-corrupt), steps 2 to 5 and 8, restoring into a scratch target only (no `promote_restore.sh`) |

1. Before the backup, record the expected state: `python -m app.db.recovery snapshot` in a one-off container of the
   release image (the source of `verify_restore.sh`'s `<expected.json>`; [HW3-M2-DATABASE section 5](HW3-M2-DATABASE.md#5-restore-phase-3e)).
2. Back up with the established invocation:

   ```bash
   # [lab SSH] in ~/sandbox; REF is the running release's registry reference
   REF=$(python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['image_reference'])")
   sudo env COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE="$REF" DB_BACKUP_ENVIRONMENT=disposable \
     APP_COMMIT="$(git rev-parse --short HEAD)" scripts/db/backup.sh        # last line: backup_ok id=<id> ...
   ```

3. Copy `backups/<id>.dump.age` and `backups/<id>.manifest.json` to the chosen off-host location; **delete the local
   copies of those two files only after** the off-host checksum matches the manifest's.
4. The non-author copies them back into `backups/`, places the private key in a mode-600 temporary file, and runs
   `scripts/db/restore.sh <id> <key>` and `scripts/db/verify_restore.sh <target> <expected.json>` (same `sudo env ...` prefix),
   then `scripts/db/cleanup_restore.sh <target>` and `shred -u` on the key.
5. **RPO** = time of the declared failure point minus the manifest's `snapshot_started_at_utc` (for a drill: the
   schedule interval the policy promises, 24 h, is the claim; the measured gap is the evidence). **RTO** = declared failure
   to `verify_restore` passing, by wall clock.

Evidence: backup id, manifest checksum match after the off-host round trip, restore and verify output lines,
RPO and RTO with the method, performer and observer. Not claimed: promotion to live, or restoring production.

## 6. Phase 5B: integrated lab deployment

Moves the lab from rehearsal release `d932d82` to a rehearsal release of the **final integrated commit**, then turns on
the staged sign-in configuration. It follows [GATEWAY-AUTH section 6](HW3-M2-GATEWAY-AUTH.md#6-lab-deployment-checklist)
(stages A to D) and the [hand-deployment steps](HW3-M2-DISPOSABLE-RUNBOOK.md#deploying-the-application-by-hand), in this order.

| | |
| --- | --- |
| **Owner** | Yashwanth (operator); Dayana (sign-in checks); Annie (agent checks) |
| **Dependencies** | Phase 4 accepted (5.4); B-1, B-2, B-3 merged; final commit CI green |
| **Evidence** | 6.2 identity record; 6.3 backup id; 6.6 checksum, image ID, smoke receipt; 6.7 `release_data.sh` lines; 6.8 deploy and finalize lines; 6.10 rebaseline line and the 401/403/403 proof; 6.11 outputs. Sanitized, under `docs/evidence/release/` |
| **Never** | Replace or reinitialize the `docstore-pgdata` volume; run `terraform apply`; treat `rebaseline` as a rollback |

### 6.1 Gate: the final integrated commit

```bash
# [Git Bash]
git fetch origin --prune
export FINAL_SHA=$(git rev-parse origin/hw3-milestone2); echo "$FINAL_SHA"
gh run list --branch hw3-milestone2 --commit "$FINAL_SHA" --json workflowName,event,conclusion \
  --jq '.[]|"\(.workflowName) \(.event) \(.conclusion)"'            # CI push: success
git grep -n "xfail" "$FINAL_SHA" -- tests/test_gateway_end_to_end.py  # expected: no agent-run xfail left
git grep -n '"/files", params={"path": "/projects"}' "$FINAL_SHA" -- services/agent/api_client.py   # expected: nothing
git grep -n "trello_list_id" "$FINAL_SHA" -- services/agent/                                       # expected: present
git ls-tree --name-only "$FINAL_SHA" migrations/versions/ | sort | tail -3                          # head still 0010 unless a reviewed migration was added
```

Go: CI green on `FINAL_SHA`; B-1, B-2 and B-3 visibly fixed; if a new migration was added, it is additive and
`alembic heads` shows one head. **No-go** otherwise; do not build.

If Annie's fix for B-2 uses option A (pinned agent address), the lab and production `agent.env` need
`FORWARDED_ALLOW_IPS` and the API's list needs the agent's address. **That configuration is blocked until the design is
merged**; update [2.4](#24-configuration-the-final-application-reads-against-the-staged-files) and the staged files then.

### 6.2 Capture the lab's state and rollback identity (read-only)

```bash
# [lab SSH]
hostname
cd ~/sandbox && git rev-parse HEAD                              # d932d82f28fe...
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['deployment_id'],k['git_commit_sha'],k['image_id'],k['image_reference'],k['compatibility']['compatibility_id'])"
sudo docker inspect -f '{{.Name}} {{.Id}} {{.Image}} {{.RestartCount}}' document-storage-api document-storage-agent document-storage-db
sudo docker info -f '{{.Driver}}'                               # overlay2
ls ~/sandbox/.release-state/reservation.json 2>/dev/null && echo "UNRESOLVED RESERVATION: stop"
python3 ~/recovery/snapshot.py snapshot before-5b --t0 "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
```

Write down the compatibility id (rebaseline needs it) and the known-good identity. **No-go** on a reservation.

### 6.3 Back up the database contents

```bash
# [lab SSH] backup plus a scratch-restore content check, with the established lab script
bash ~/recovery/backup.sh                     # "backup id: ..." and "scratch restore exit 0"
```

The script uses `scripts/db/backup.sh` and `scripts/db/restore.sh` into a **new** scratch container; it never touches
`docstore-pgdata`. Keep the backup id. `release_data.sh` also takes a backup before migrating (6.7); this one is the
pre-change safety copy.

### 6.4 Back up environment files and the gateway

```bash
# [lab SSH]  (GATEWAY-AUTH stage A step 2)
d=$(date -u +%Y%m%d-%H%M); install -d -m 700 ~/pre-5b-$d
sudo cp -a /etc/nginx/sites-available /etc/nginx/sites-enabled ~/pre-5b-$d/
cp -p ~/sandbox/.env ~/sandbox/agent.env ~/sandbox/db.env ~/pre-5b-$d/
ls -l ~/pre-5b-$d          # env copies are -rw------- ubuntu
```

### 6.5 Install and validate the updated gateway (stage A)

Follow [GATEWAY-AUTH stage A](HW3-M2-GATEWAY-AUTH.md#stage-a-the-gateway-only-the-application-is-unchanged), steps 1 and 3 to 5,
rendering at `FINAL_SHA`. Safe with the old application: the new exemptions reach an application that refuses every
caller. Go, as GATEWAY-AUTH step 5 states: `nginx -t` successful, `lab_gateway_checks.sh` every line `PASS`, both
containers unchanged (same `Id` as 6.2). If a `/v1` row fails only because the old image answers `404` (a route it does
not have) rather than JSON `401`, record it, confirm nothing was served (`2xx`), and re-run the script after 6.10.
Failure: [GATEWAY-AUTH section 7 step 1](HW3-M2-GATEWAY-AUTH.md#7-rollback).

### 6.6 Build and register an immutable rehearsal image of `FINAL_SHA`

Requirements are the runbook's [step 4](HW3-M2-DISPOSABLE-RUNBOOK.md#deploying-the-application-by-hand). The build
flags below are `publish-image.yml`'s build step plus `--provenance=false` from that step.

```bash
# [Git Bash] laptop: a clean export of exactly FINAL_SHA, then one build
rm -rf "build-$FINAL_SHA" && mkdir "build-$FINAL_SHA"
git archive "$FINAL_SHA" | tar -x -C "build-$FINAL_SHA"
docker buildx build --platform linux/amd64 --provenance=false --load \
  --label org.opencontainers.image.source=https://github.com/Dayana20/sandbox \
  --label org.opencontainers.image.revision="$FINAL_SHA" \
  --label org.opencontainers.image.created="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  -t "document-storage-api:rehearsal-${FINAL_SHA:0:12}" "build-$FINAL_SHA"
docker save "document-storage-api:rehearsal-${FINAL_SHA:0:12}" | gzip > "rehearsal-${FINAL_SHA:0:12}.tar.gz"
sha256sum "rehearsal-${FINAL_SHA:0:12}.tar.gz"          # record it
scp "rehearsal-${FINAL_SHA:0:12}.tar.gz" <lab>:~/rehearsal/
```

The laptop's image ID is **not** the identity: Docker Desktop may use the containerd store. The identity is the ID
the lab reports after loading into its classic store.

Before the lab steps, compare the lab's `~/recovery/*.sh` with the repository's `scripts/recovery/` at `FINAL_SHA`
(`sha256sum`) and copy any that changed.

```bash
# [lab SSH]
cd ~/rehearsal && sha256sum "rehearsal-<sha12>.tar.gz"        # equals the laptop's
gunzip -c "rehearsal-<sha12>.tar.gz" | sudo docker load
TAG=localhost:5000/rehearsal/document-storage:final-<sha12>
sudo docker tag "document-storage-api:rehearsal-<sha12>" "$TAG"
ID=$(sudo docker image inspect "$TAG" --format '{{.Id}}'); echo "$ID"
# advance the checkout (deployment tooling and compose files; settings are untracked and untouched)
bash ~/recovery/checkout.sh https://github.com/Dayana20/sandbox.git hw3-milestone2 <FINAL_SHA>
# smoke test with a receipt, then registry push and rehearsal manifest
SMOKE_REPORT=~/rehearsal/smoke-final.json bash ~/recovery/smoke.sh "$TAG" "$ID" <FINAL_SHA>
SMOKE_REPORT=~/rehearsal/smoke-final.json bash ~/recovery/prepare_release.sh final-<sha12> "$TAG" "$ID" <FINAL_SHA> \
  hw3-milestone2 ~/rehearsal/rehearsal-<sha12>.tar.gz
cat ~/recovery/bundles/final-<sha12>/reference.txt          # localhost:5000/rehearsal/document-storage@sha256:...
```

Go: checksum equal; smoke receipt `"result": "passed"` for this `ID` and commit; manifest and origin written.
`checkout.sh` refuses a modified tracked file or a tip that moved: then stop and find out why.

### 6.7 Migrate the database (existing volume, forward only)

```bash
# [lab SSH]
cd ~/sandbox && REF=$(cat ~/recovery/bundles/final-<sha12>/reference.txt)
sudo scripts/release_data.sh "$REF"
```

Expected, in order: `db_ready ...`, `schema current=0006 expected=0010` (exit 3 path), a `backup_ok` line (current is
not `none`), `migrate_ok revision=0010`, five `ok` lines from `health.sh`, `release_data_ok`. The running `d932d82`
release keeps serving: `/health/ready` treats a newer schema as `ahead`, which is servable.

```bash
# [lab SSH] the DELETE grant from 0010 (GATEWAY-AUTH stage C step 12): prints t
sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' \
  <<< "SELECT has_table_privilege('docstore_app','provider_oauth_transactions','DELETE');"
```

No-go: any `FAIL` from `health.sh`, a migration error (each migration is one transaction, so the schema stays at the
last good revision), or `f` above. Failure action: leave the old release running (it serves `ahead`); do **not**
downgrade; investigate with Shini. If data is wrong, restore into a scratch target first (5.6) and decide with the team.

### 6.8 Deploy the integrated release with the existing settings

The lab's current `.env` and `agent.env` stay as they are for this step (sign-in off). The release is accepted only
if its configuration equals the known-good one, which it does: nothing changed but the checkout.

```bash
# [lab SSH]  (runbook step 8, with this bundle)
cd ~/sandbox && B=~/recovery/bundles/final-<sha12>
python3 -m scripts.deploy_release deploy --rehearsal \
  --manifest "$B/release-manifest.json" --trusted-origin "$B/trusted-origin.json" \
  --compose-file compose.production.yaml --runtime-env "$HOME/sandbox/.env" \
  --agent-env "$HOME/sandbox/agent.env" --secrets-dir "$HOME/sandbox/secrets" \
  --state-dir "$HOME/sandbox/.release-state" \
  --authorized-image-repository localhost:5000/rehearsal/document-storage \
  --deployment-id final-5b-$(date -u +%Y%m%d%H%M) --docker-sudo --readiness-timeout 180 --command-timeout 300
```

Expected: `deployment final-5b-...: host_verified_pending_external_checks`. Then the external checks from the laptop
(6.11 list), then the same command with `finalize` and `--external-checks-source operator_manual`: `... : succeeded`.

Failure: the tool rolls both containers back to `d932d82` by itself (`rollback_host_verified_pending_external_checks`);
run the external checks and `finalize` to settle it. An interrupted run: `recover` with the **same** deployment id.

### 6.9 Find and prove the trusted proxy address

[GATEWAY-AUTH stage B step 6](HW3-M2-GATEWAY-AUTH.md#stage-b-production-sign-in-with-slack-only-provider-flags-stay-0):

```bash
# [lab SSH]
sudo docker inspect -f '{{range $n, $net := .NetworkSettings.Networks}}{{$n}} gateway={{$net.Gateway}} ip={{$net.IPAddress}}{{"\n"}}{{end}}' document-storage-api
```

Go: one of the printed gateway addresses equals the staged candidate `172.19.0.1`. If not, the staged value is wrong:
put the printed gateway address(es) in the staged file before 6.10. The proof comes after activation (6.10).

### 6.10 Activate the staged runtime and agent configuration

```bash
# [lab SSH] names and booleans only (section 10.4 explains each check)
P=~/.docstore/m2-auth-preparation
stat -c '%a %U %n' $P/runtime.env $P/agent.env                    # 600 ubuntu
diff <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' ~/sandbox/.env | sort) \
     <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' $P/runtime.env | sort)     # names only
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=$/EMPTY: \1/p' $P/runtime.env $P/agent.env  # expect none
awk -F= '/^[A-Za-z_][A-Za-z0-9_]*=/{ if ($0 ~ /[[:space:]]#/ || $0 ~ /\$\{/) print FILENAME": line "NR": "$1 }' $P/runtime.env $P/agent.env  # expect none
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
print("runtime role:", u(rt).username, " agent role:", u(ag).username)
print("app password matches db.env:", urllib.parse.unquote(u(rt).password or "") == db.get("DOCSTORE_APP_PASSWORD"))
print("agent password matches db.env:", urllib.parse.unquote(u(ag).password or "") == db.get("DOCSTORE_AGENT_PASSWORD"))
print("sign-in:", rt.get("PRODUCTION_SLACK_SIGN_IN"), " origin host ok:", urllib.parse.urlsplit(rt.get("PRODUCTION_AUTH_ORIGIN","")).hostname == os.environ["ORIGIN_HOST"])
print("provider flags:", [rt.get(f"PRODUCTION_USER_{p}_OAUTH", "0") for p in ("DROPBOX", "TRELLO", "CALENDAR")])
print("calendar/tracker:", rt.get("CALENDAR_IMPL", "fake"), rt.get("TRACKER_IMPL", "fake"), " model:", ag.get("AGENT_MODEL_PROVIDER", "fake"))
print("FORWARDED_ALLOW_IPS entries:", len([x for x in rt.get("FORWARDED_ALLOW_IPS", "").split(",") if x.strip()]))
PY
```

Expected: `docstore_app` / `docstore_agent`; both `True`; sign-in `1`; origin `True`; flags `['0','0','0']`;
`fake fake`, model `fake`; at least one proxy entry. The names diff shows only additions on the staged side
(sign-in names). **No-go** on `False`, an `EMPTY:` line, an inline comment or interpolation (the legacy and rebaseline
checks compare plain values), or a name present in `.env` but missing from the staged file without a reason.

Activate and re-baseline (GATEWAY-AUTH stage B step 8, with the compatibility id from 6.8's finalize):

```bash
# [lab SSH]
NEWCID=$(python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['compatibility']['compatibility_id'])")
install -m 600 $P/runtime.env ~/sandbox/.env && install -m 600 $P/agent.env ~/sandbox/agent.env
cd ~/sandbox && python3 -m scripts.deploy_release rebaseline --rehearsal --compose-file compose.production.yaml \
  --runtime-env ~/sandbox/.env --agent-env ~/sandbox/agent.env --secrets-dir ~/sandbox/secrets \
  --state-dir ~/sandbox/.release-state --authorized-image-repository localhost:5000/rehearsal/document-storage \
  --deployment-id rebaseline-signin-$(date -u +%Y%m%d%H%M) --confirm "$NEWCID" --docker-sudo
```

Expected: `deployment rebaseline-signin-...: rebaselined`. **Rebaseline is not a rollback**: it recreates the known-good
release with the new files and records them only after it is ready. If it fails the service is down: put the 6.4 copies
back with `install -m 600` and run the same command with the same `--confirm` ([GATEWAY-AUTH section 7](HW3-M2-GATEWAY-AUTH.md#7-rollback)).

Then prove the trust (GATEWAY-AUTH stage B step 9): `401`, `403`, `403`. Narrow `FORWARDED_ALLOW_IPS` to the proven
address if more than one was listed, and re-baseline again (new `--confirm`).

### 6.11 Readiness and external verification

```bash
# [lab SSH]
for p in 8000 8001; do for u in /health /health/ready /; do printf '%s %s ' $p $u; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$p$u; done; done
curl -s http://127.0.0.1:8000/metrics | grep build_info          # revision = FINAL_SHA (short or full, as exported)
cd ~/sandbox && sudo env COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE="$REF" scripts/db/health.sh   # five ok
sudo docker ps --format '{{.Names}} {{.Status}}'
```

```bash
# [Git Bash] laptop; CACERT is the lab's host-published test certificate
CACERT=<lab certificate file> bash scripts/lab_gateway_checks.sh "$LAB_DOMAIN"   # every line PASS, ALL LAB GATEWAY CHECKS PASSED
```

Go: all `200`; `build_info` shows `FINAL_SHA`; `health.sh` five `ok`; three containers healthy; every gateway check
`PASS`. Then the browser sign-in checks of the matrix (`AUTH-01` onwards). Evidence: the outputs above, sanitized.

## 7. Phase 5C: live validation

| | |
| --- | --- |
| **Owner** | Per row in the matrix (Dayana: authentication and providers; Annie: agent and observability; Yashwanth: operations) |
| **Dependencies** | 6.11 go; two authorized test users; dedicated test resources in Dropbox, Trello and Google Calendar |
| **Evidence** | The matrix's result columns, filled in by the person who ran each row, with the date and the release identity |
| **Failure action** | Per row; a security row (cross-user read, unapproved write, credential accepted after revocation) stops the phase |

Run the [validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md) rows marked **Lab** in its order (authentication,
providers one at a time, two users, agent and recovery, observability). Providers follow
[GATEWAY-AUTH stage C](HW3-M2-GATEWAY-AUTH.md#stage-c-the-three-providers-one-at-a-time): register the callback, set
the one flag in `~/sandbox/.env`, re-baseline as in 6.10, test, then the next provider.

**Go/no-go for publication:** every **mandatory** Lab row passed or has an owner-accepted exception written in the
matrix; no cross-user read or unapproved write; agent runs work signed in (B-1 to B-3 proven live).

## 8. Phase 6A: official publication

**Authoritative procedure:** `.github/workflows/publish-image.yml` and
[RELEASE-ENGINEERING](HW3-M2-RELEASE-ENGINEERING.md). Nothing here builds on a VM.

| | |
| --- | --- |
| **Owner** | Yashwanth dispatches; **another teammate approves** `ghcr-publishing`; Dayana owns package visibility |
| **Dependencies** | 5C go; this PR merged; no PR waiting to merge |
| **Evidence** | `RELEASE_SHA`, CI run id, `PUBLISH_RUN_ID` and attempt, approver, the manifest file, 8.4 check output, 8.5 platform and digest |
| **Failure action** | A red `validate` or `build_and_test` job: nothing was pushed; fix through a PR (the freeze is lifted) and start again. A red `publish` after push: the image exists but no manifest; do not deploy it; dispatch again from the same tip |

### 8.1 Freeze and verify the revision

```bash
# [Git Bash]
git fetch origin --prune
export RELEASE_SHA=$(git rev-parse origin/hw3-milestone2)
[ "$(gh api repos/$GH_REPO/git/ref/heads/hw3-milestone2 --jq .object.sha)" = "$RELEASE_SHA" ] && echo "tip confirmed"
gh run list --branch hw3-milestone2 --commit "$RELEASE_SHA" --json workflowName,event,conclusion \
  --jq '.[]|"\(.workflowName) \(.event) \(.conclusion)"'          # CI push: success
git diff --stat "$FINAL_SHA" "$RELEASE_SHA"                        # only documentation, or empty
```

Go: tip confirmed; CI success; the diff from the lab-validated `FINAL_SHA` is documentation only (otherwise repeat 5B
for the code that changed). Announce the freeze in the team channel with `RELEASE_SHA`.

### 8.2 Dispatch

```bash
# [Git Bash]
gh workflow run publish-image.yml --ref hw3-milestone2 -f release_sha="$RELEASE_SHA"
sleep 5; gh run list --workflow publish-image.yml --branch hw3-milestone2 --limit 3 \
  --json databaseId,headSha,status,createdAt --jq '.[]|"\(.databaseId) \(.headSha) \(.status) \(.createdAt)"'
export PUBLISH_RUN_ID=<the run whose headSha is RELEASE_SHA>
gh run watch "$PUBLISH_RUN_ID"
```

`validate` (tests, ruff, mypy with Nginx installed) and `build_and_test` (one build, smoke test, exported archive) run
first; `publish` then **waits for approval**.

### 8.3 Approval

The approver opens the run in GitHub, **Review deployments**, `ghcr-publishing`, and approves only if: the run's head
SHA equals the announced `RELEASE_SHA`; both earlier jobs are green; the branch tip still equals it. Self-approval is
prevented by the environment.

### 8.4 Download and check the manifest

```bash
# [Git Bash]
ATTEMPT=$(gh run view "$PUBLISH_RUN_ID" --json attempt --jq .attempt)
gh run download "$PUBLISH_RUN_ID" --name "release-manifest-$RELEASE_SHA-$PUBLISH_RUN_ID-$ATTEMPT" --dir "release-$PUBLISH_RUN_ID"
python -m json.tool "release-$PUBLISH_RUN_ID/release-manifest.json" > /dev/null && echo "valid JSON"
python - "release-$PUBLISH_RUN_ID/release-manifest.json" "$RELEASE_SHA" <<'PY'
import json, sys
m = json.load(open(sys.argv[1])); sha = sys.argv[2]
checks = {
    "commit": m["git_commit_sha"] == sha,
    "reference is repository@digest": m["image_reference"] == f'{m["image_repository"]}@{m["image_digest"]}',
    "registry config == tested image id": m["registry_config_digest"] == m["image_id"],
    "platform": m["target_architecture"] == "linux/amd64",
    "smoke": m["smoke_test_result"] == "passed",
}
for k, v in checks.items(): print(f"{k}: {v}")
print("image_reference:", m["image_reference"]); print("image_id:", m["image_id"])
PY
gh api repos/$GH_REPO/actions/runs/$PUBLISH_RUN_ID --jq '{path,event,conclusion,head_branch,head_sha,run_attempt}'
```

Go: every check `True`; the run is `publish-image.yml`, `workflow_dispatch`, `success`, `hw3-milestone2`, `RELEASE_SHA`.
This is a local consistency check; the deployment's own authority is `deploy-image-oci.yml`, which repeats the
binding with `scripts/validate_release_manifest.py`.

### 8.5 Registry identity and read access

```bash
# [Git Bash] if the package is private, log in first with your own read-scoped token (typed at the prompt)
docker login ghcr.io -u <your GitHub user>
docker buildx imagetools inspect "$(python -c "import json;print(json.load(open('release-$PUBLISH_RUN_ID/release-manifest.json'))['image_reference'])")"
docker logout ghcr.io
```

Go: platform `linux/amd64`; the digest equals `image_digest`. Then **Dayana** confirms in the package settings that the
identity behind `GHCR_READ_USERNAME` can read the new package (B-13). A failing pull at deployment time stops before
anything is replaced, but it wastes the window.

Record: `RELEASE_SHA`, `PUBLISH_RUN_ID`, attempt, `image_reference`, `image_id`, `image_digest`, manifest artifact name.

### 8.6 If the branch tip moves after publication

Every stage rechecks the live tip of `hw3-milestone2`: `publish` before login and immediately before `docker push`;
`deploy-image-oci.yml` at authorization (after environment approval), after manifest validation, and immediately before
the host step. A merge after publication therefore makes the published image **undeployable** through the workflow.

Safe procedure: do not force-push or revert to "restore" the old tip. Publish again from the new tip (a new image ID,
because the revision label changes), repeat [9](#9-phase-6b-the-published-digest-on-the-lab) for the new digest, and
deploy that. The superseded package version stays in GHCR, unused. The same rule means a later redeploy of an older
digest through the workflow is impossible once the tip has moved; host-side automatic rollback is unaffected (it uses
the local known-good image).

## 9. Phase 6B: the published digest on the lab

**Decision B-7.** `deploy-image-oci.yml` can only deploy to production. The supported way to run an exact image on the
lab is the rehearsal path. Recommended: register the **pulled GHCR image** as a rehearsal release. Its Docker image ID
(the configuration digest) equals the manifest's `image_id`, so the same image is tested; the lab's registry digest will
be a `localhost:5000` digest and is **not** the GHCR digest. Not recommended: running `deploy_release` in official mode
by hand with a hand-made `trusted-origin.json`, which no reviewed procedure covers.

| | |
| --- | --- |
| **Owner** | Yashwanth; the team signs the go/no-go |
| **Dependencies** | 8.5 complete; lab on the 5B release; B-7 decision recorded |
| **Failure action** | Identity mismatch: stop, the published image is not the one in the manifest. A failed deploy: the tool rolls back to the 5B release; fix through a PR and publish again (8.6) |

```bash
# [lab SSH]
REF=<image_reference from the manifest>; WANT=<image_id from the manifest>
sudo docker login ghcr.io -u <read user>      # only if private; token typed at the prompt
sudo docker pull "$REF" && sudo docker logout ghcr.io
[ "$(sudo docker image inspect "$REF" --format '{{.Id}}')" = "$WANT" ] && echo "image id equals manifest"
TAG=localhost:5000/rehearsal/document-storage:published-<sha12>
sudo docker tag "$REF" "$TAG"
sudo docker save "$TAG" | gzip > ~/rehearsal/published-<sha12>.tar.gz
SMOKE_REPORT=~/rehearsal/smoke-published.json bash ~/recovery/smoke.sh "$TAG" "$WANT" <RELEASE_SHA>
SMOKE_REPORT=~/rehearsal/smoke-published.json bash ~/recovery/prepare_release.sh published-<sha12> "$TAG" "$WANT" \
  <RELEASE_SHA> hw3-milestone2 ~/rehearsal/published-<sha12>.tar.gz
```

Then deploy and finalize exactly as in 6.8 with bundle `published-<sha12>` and a new deployment id. No rebaseline is
needed: the configuration is the one 6.10 recorded.

Go: running API and agent image ID equals the manifest `image_id`; matrix rows marked **6B** pass (a short repeat:
`AUTH-01`, `AUTH-06`, `PROV-03`, `ISO-01`, `AGT-01`, `OBS-01`). Evidence: the identity line, the deploy and finalize lines,
the rows' results. Then the team signs the go/no-go line in [LAUNCH-READINESS.md](LAUNCH-READINESS.md) (section 5).

## 10. Phase 6C: production preparation

Production runs M1 (`483e58c`), classic overlay2 since 2026-12-02, original containerd store and rollback image retained
([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md), PR #108). **Order matters.** Steps 10.1 to 10.4 are read-only and can be
done now. 10.5 onwards change production and happen in the announced window, after 9.

| | |
| --- | --- |
| **Owner** | Yashwanth (operator); Dayana (B-4 values, callbacks); Shini (database checks) |
| **Dependencies** | 9 go, signed; window announced at least an hour before ([LAUNCH-READINESS rollout](LAUNCH-READINESS.md#4-rollout-plan-and-stop-action-rubric-105)) |
| **Evidence** | 10.1 identity and 20/20 checks; 10.2 capacity numbers; 10.3 expiry dates; 10.4 names/booleans output; 10.5 backup name and folder listing; 10.6 and 10.7 output lines; 10.8 checks |
| **Failure action** | Before 11.2: restore the M1 inputs (10.5). The database volume is kept |

### 10.1 M1 health and rollback identity (read-only)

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
ls ~/sandbox/.release-state 2>/dev/null                    # expected: absent (no M2 release yet)
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health
```

Expected: the container's image, the rollback tag and the compose image all equal
`sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77` ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)); user `10001` or `appuser`;
binding `127.0.0.1:8000` only; project `sandbox`; `200`. **No-go** if the compose image name does not resolve to that ID:
10.6 recreates M1 with `--no-build` from that name.

```bash
# [Git Bash] 20 of 20 on both names, certificate verification on
bash scripts/production_external_checks.sh
```

Plus the one authenticated check the script never does: `curl -i -u <gateway login> https://$PROD_DOMAIN/health/provider` is `200`.

### 10.2 Capacity (read-only)

```bash
# [prod SSH]
df -h / ; free -m ; swapon --show
sudo du -sh /var/lib/docker 2>/dev/null
```

Go: at least 3 GiB free on `/` (the M2 image, PostgreSQL, the database tools image and backups; the retained containerd
store occupies about 2.4 GiB and is **not** removed); available memory comfortably above the release tool's 128 MiB
floor with M1 running; swap present. The M2 stack's limits are API 512 MiB, agent 192 MiB, database 192 MiB
(`compose.production.yaml`, `compose.yaml`). No-go if disk is short: do not prune; decide with the owner.

### 10.3 Certificates (read-only; B-15)

```bash
# [prod SSH]
sudo /opt/certbot/bin/certbot certificates 2>/dev/null | grep -E 'Certificate Name|Expiry Date'
```

Go: the address certificate expires after the planned deployment day plus two days; the domain certificate is valid.

### 10.4 Staged configuration checks (names and booleans only)

```bash
# [prod SSH]
P=~/.docstore/m2-auth-preparation
stat -c '%a %U %n' $P/runtime.env $P/agent.env $P/db.env           # 600 ubuntu
grep -c 'change-me' $P/db.env                                      # 0
# 1. Every name M1 uses is in the staged runtime file (prints names only)
comm -23 <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' ~/sandbox/.env | sort -u) \
         <(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' $P/runtime.env | sort -u)   # expect no output
# 2. B-4: values shared by the legacy path and per-user OAuth are identical (prints names and same/DIFFERENT)
for k in DROPBOX_APP_KEY DROPBOX_APP_SECRET DROPBOX_REFRESH_TOKEN TRELLO_API_KEY TRELLO_TOKEN TRELLO_LIST_ID \
         CALENDAR_IMPL TEAM5_TOKEN_FILE TRACKER_IMPL; do
  a=$(grep -m1 "^$k=" ~/sandbox/.env | sha256sum); b=$(grep -m1 "^$k=" $P/runtime.env | sha256sum)
  [ "$a" = "$b" ] && echo "$k same" || echo "$k DIFFERENT"
done
# 3. Lint: empty values, inline comments, interpolation (names and line numbers only)
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=$/EMPTY: \1/p' $P/runtime.env $P/agent.env
awk -F= '/^[A-Za-z_][A-Za-z0-9_]*=/{ if ($0 ~ /[[:space:]]#/ || $0 ~ /\$\{/) print FILENAME": line "NR": "$1 }' $P/runtime.env $P/agent.env
```

Then the role and value check from 6.10 with `DB_ENV=$P/db.env ORIGIN_HOST=syncflow.duckdns.org` (the production
database does not exist yet; the staged `db.env` is the one that will create it).

Expected: no missing names; every line in check 2 `same` (or `same` because absent on both sides); exactly one `EMPTY:
FORWARDED_ALLOW_IPS` line, which is known (B-5); no lint lines; roles `docstore_app`/`docstore_agent`; both passwords `True`;
sign-in `1`; origin `True`; provider flags `['0','0','0']`; calendar/tracker the same as M1's (`team5 team4` when M1
runs the Team 5 and Team 4 implementations; check 2 already compares them); model `fake`; proxy entries `0`.
**No-go** on any `DIFFERENT` in check 2 until Dayana decides (B-4): the staged value must be M1's, or the legacy
routes, Team 4 and Team 5 need a separately reviewed change.

### 10.5 Preserve the M1 inputs and back up the host

```powershell
# [PowerShell] OCI boot-volume backup before the window (OCI passphrase typed, never stored).
# Use the console or the adoption tooling the operator used for the Docker migration; record its name, e.g.
# document-storage-api-pre-m2-<yyyymmdd>, and wait until it is AVAILABLE.
```

```bash
# [prod SSH]
d=$(date -u +%Y%m%d-%H%M); B=~/m2-release-backup-$d; install -d -m 700 "$B"
cp -p ~/sandbox/.env "$B/env.m1"
sudo sh -c "sha256sum /home/ubuntu/sandbox/secrets/* > $B/secrets.sha256; chown ubuntu $B/secrets.sha256; chmod 600 $B/secrets.sha256"
sudo cp -a /etc/nginx "$B/nginx"
git -C ~/sandbox rev-parse HEAD > "$B/m1-commit"
sudo docker inspect document-storage-api > "$B/m1-container.json"; chmod 600 "$B"/*
ls -l "$B"
```

`m1-container.json` contains the container's environment: it stays on the VM in the mode-700 folder and is never copied off.

**Restoring the M1 inputs** (any time before 11.2's deployment is finalized; also the failure action for 10.6 to 10.10):

```bash
# [prod SSH]
sudo docker stop document-storage-db 2>/dev/null || true          # data stack can stay stopped; its volume is kept
cd ~/sandbox && git checkout --detach "$(cat $B/m1-commit)"
install -m 600 "$B/env.m1" ~/sandbox/.env
sudo docker compose up -d --no-build --force-recreate api           # M1's compose.yaml at 483e58c
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health
```

then `production_external_checks.sh` (20 of 20) and the authenticated provider check.

### 10.6 Build the "dark" runtime file and run M1 with it

The first release requires the running M1 container's environment to equal the image defaults overlaid with `.env`
([RELEASE-ENGINEERING, first release](HW3-M2-RELEASE-ENGINEERING.md#first-release-moving-from-milestone-1)). B-5 requires
sign-in off for that first release. So M1 is recreated, **still at `483e58c`**, with the staged file minus sign-in:

```bash
# [prod SSH]
install -m 600 ~/.docstore/m2-auth-preparation/runtime.env ~/sandbox/.env.m2-dark
sed -i -e 's/^PRODUCTION_SLACK_SIGN_IN=.*/PRODUCTION_SLACK_SIGN_IN=0/' -e '/^FORWARDED_ALLOW_IPS=/d' ~/sandbox/.env.m2-dark
stat -c '%a %U' ~/sandbox/.env.m2-dark                                    # 600 ubuntu
grep -c '^PRODUCTION_SLACK_SIGN_IN=0$' ~/sandbox/.env.m2-dark             # 1
grep -c '^FORWARDED_ALLOW_IPS=' ~/sandbox/.env.m2-dark                    # 0
grep -c '^PRODUCTION_USER_[A-Z]*_OAUTH=1' ~/sandbox/.env.m2-dark          # 0
install -m 600 ~/sandbox/.env.m2-dark ~/sandbox/.env
cd ~/sandbox && git rev-parse HEAD                                         # still 483e58c
sudo docker compose up -d --no-build --force-recreate api
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health    # 200
```

M1 reads only its own names (`DROPBOX_*`, `TRELLO_*`, `TEAM5_TOKEN_FILE`, `CALENDAR_IMPL`, `TRACKER_IMPL`, `REDIS_URL`,
cache and idempotency TTLs) and ignores the rest; with `FORWARDED_ALLOW_IPS` absent Uvicorn keeps its default.

Go: `200`; `production_external_checks.sh` 20 of 20; authenticated `/health/provider` `200` (proves the shared Dropbox
credential still works with the staged values, B-4). There is no read-only Team 4 or Team 5 check:
`scripts/smoke_team4_issue_tracker.py` and `scripts/smoke_team5_calendar.py` **create and then delete** a card and an event
on the shared test accounts; run them only with Dayana's agreement. **Failure:** restore the M1 inputs (10.5).

### 10.7 Place the database and agent files, check out the release commit, initialize PostgreSQL

```bash
# [prod SSH]
install -m 600 ~/.docstore/m2-auth-preparation/db.env ~/sandbox/db.env
install -m 600 ~/.docstore/m2-auth-preparation/agent.env ~/sandbox/agent.env
cd ~/sandbox && git fetch origin hw3-milestone2
[ "$(git rev-parse FETCH_HEAD)" = "<RELEASE_SHA>" ] && git checkout --detach <RELEASE_SHA>
git status --porcelain --untracked-files=no                       # nothing
```

From here on, `~/sandbox/compose.yaml` is the **development** file: never `docker compose up` in `~/sandbox` without
`COMPOSE_FILE=compose.data.yaml` (section 1). The M1 container keeps running; its compose project still says `sandbox`.

Backup key ([HW3-M2-DATABASE section 8 step 2](HW3-M2-DATABASE.md#8-production-checklist-for-oci-yashwanth)): generate the
pair on the laptop (`age-keygen -o docstore-backup-key.txt`), keep the private key in the team's password manager, put
only the `# public key:` value into `~/sandbox/infra/db/backup-recipients.txt` on the VM (git-ignored), mode 600.

Pull the release image and prepare the database:

```bash
# [prod SSH]
REF=<image_reference from the manifest>; WANT=<image_id>
sudo docker login ghcr.io -u <read user>        # only if the package is private; token typed at the prompt
sudo docker pull "$REF"; sudo docker logout ghcr.io
[ "$(sudo docker image inspect "$REF" --format '{{.Id}}')" = "$WANT" ] && echo "image id equals manifest"
cd ~/sandbox && sudo scripts/release_data.sh "$REF"
```

Expected: `db_ready container=document-storage-db volume=docstore-pgdata`; `schema current=none expected=0010`;
`empty database: nothing to back up before the first migration`; `migrate_ok revision=0010`; five `ok`; `release_data_ok`.
The init scripts create the three roles from `db.env` **only on this first start of the new volume**.

```bash
# [prod SSH]
sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"' \
  <<< "SELECT has_table_privilege('docstore_app','provider_oauth_transactions','DELETE');"     # t
sudo ss -ltnp | grep 5432                                    # nothing: no published database port
sudo docker network inspect docstore-backend -f '{{.Internal}}'    # true
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health    # M1 still 200
```

**Failure:** stop at the failing line. A failed migration leaves the last good revision; nothing is downgraded. M1 is
unaffected (it does not use the database). To abandon the window: restore the M1 inputs (10.5); the new volume stays.

### 10.8 Gateway configuration

Render at `RELEASE_SHA` on the laptop, both names, then install as in GATEWAY-AUTH stage A step 4:

```bash
# [Git Bash]
python scripts/render_gateway_config.py --domain "$PROD_DOMAIN" --domain-cert-name docstore-domain \
  --address <production address> --address-cert-name docstore-ip --out prod-gateway
```

The rendered files hold the address: keep `prod-gateway/` out of the repository and delete it afterwards. Certificate
names are those found on the host ([HW3-M2-DOMAIN-HTTPS.md](HW3-M2-DOMAIN-HTTPS.md)); confirm with
`sudo nginx -T 2>/dev/null | grep ssl_certificate` first.

Go: `nginx -t` successful; `production_external_checks.sh` 20 of 20; authenticated `/health/provider` `200`; with M1
running, `curl -s -o /dev/null -w '%{http_code}' https://$PROD_DOMAIN/v1/projects` is `404` (M1 has no `/v1`; nothing
exposed). `lab_gateway_checks.sh` is **not** the check while M1 runs. Failure: copy `$B/nginx/sites-available` back,
`nginx -t`, reload.

### 10.9 Backup schedule and off-host copy

The documented cron line lacks the release-host settings (B-11). Corrected for this host, as root's crontab so Docker
needs no interactive `sudo`:

```cron
# [prod SSH] sudo crontab -e   (REF: the deployed image reference; update it with each release)
15 3 * * * cd /home/ubuntu/sandbox && COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE=<REF> DB_BACKUP_ENVIRONMENT=oci scripts/db/backup.sh >> /home/ubuntu/docstore-backup.log 2>&1
```

The first `backup.sh` builds the `document-storage-db-tools:17.12` image on the host (`compose.yaml`'s `db-tools`
build). Run it once by hand outside busy hours, after 11.2, and check the last log line is `backup_ok ...`. The off-host
copy (B-9) is manual until a destination is chosen; record each copy's checksum against the manifest. Owner of the alert
on a stale backup: Shini (rule not built; [OBSERVABILITY section 10](OBSERVABILITY.md#10-not-done-here-and-who-owns-it)).

## 11. Phase 6D: production deployment and staged activation

| | |
| --- | --- |
| **Owner** | Yashwanth dispatches and operates; a teammate approves `oci-m2-digest-deployment`; Dayana (sign-in, providers); Annie (agent, model, alerts) |
| **Dependencies** | All of 10; freeze holding; two test users ready |
| **Evidence** | 11.10 |
| **Failure action** | Per step; triggers in 11.9; mechanisms in section 12 |

### 11.1 Pre-deployment checklist (all yes)

| Check | Source |
| --- | --- |
| Branch tip still equals `RELEASE_SHA` | `gh api repos/$GH_REPO/git/ref/heads/hw3-milestone2 --jq .object.sha` |
| 6B passed for this digest; go/no-go signed | 9 |
| M1 running with the dark `.env`; data stack at `0010`, healthy | 10.6, 10.7 |
| Gateway installed and checked | 10.8 |
| Boot-volume backup `AVAILABLE`; M1 inputs saved | 10.5 |
| No `~/sandbox/.release-state/reservation.json` | `ls` |
| Address certificate valid | 10.3 |
| Stop switches understood by everyone on call | [LAUNCH-READINESS section 4](LAUNCH-READINESS.md#4-rollout-plan-and-stop-action-rubric-105) |

### 11.2 First deployment (dark)

```bash
# [Git Bash]
gh workflow run deploy-image-oci.yml --ref hw3-milestone2 \
  -f release_sha="$RELEASE_SHA" -f publication_run_id="$PUBLISH_RUN_ID"
sleep 5; gh run list --workflow deploy-image-oci.yml --limit 3 --json databaseId,headSha,status --jq '.[]|"\(.databaseId) \(.headSha) \(.status)"'
export DEPLOY_RUN_ID=<run id>; gh run watch "$DEPLOY_RUN_ID"
```

**Approval:** a teammate other than the dispatcher approves `oci-m2-digest-deployment` after checking the inputs equal the
recorded `RELEASE_SHA` and `PUBLISH_RUN_ID`.

What the workflow does (no host build): validates the publishing run and manifest, copies a non-secret bundle to
`~/.document-storage-m2/releases/<run>-<attempt>/`, runs `run_digest_deployment.sh deploy`. Because no known-good record
exists and the running container belongs to project `sandbox`, the tool verifies the M1 baseline (identity, user,
loopback binding, readiness, **environment equals `.env`**), tags the M1 image as
`document-storage-rollback:legacy-<deployment id>`, checks the database is exactly at the image's head, replaces the
API and starts the agent. Then the runner's external checks, then `finalize`.

Expected log lines: `deployment <id>: host_verified_pending_external_checks`, the external checks passing, and
`deployment <id>: succeeded`. Summary: candidate host phase `success`, external `success`, finalization `success`.
Evidence artifact: `digest-deployment-<run>-<attempt>`.

**Automatic rollback.** A failed readiness or replacement restores the **M1 baseline** (M1 image, dark `.env`, API only)
and the workflow verifies it externally (`rollback_succeeded`). The workflow ends red on purpose.

**Failure actions.** `rollback_succeeded`: M1 is serving; investigate; the window can end with 10.5's M1 restore if
wanted. `manual_recovery_required` or `unconfirmed`: SSH in, read `~/sandbox/.release-state/last-outcome.json` and the
reservation, and follow the [recovery procedures](HW3-M2-DISPOSABLE-RUNBOOK.md#recovery-procedures-phase-3-2026-12-01)
with the production paths of `run_digest_deployment.sh` (`recover` with the same deployment id). Never delete the reservation.

### 11.3 Verify the dark release

```bash
# [prod SSH]
for p in 8000 8001; do for u in /health /health/ready /; do printf '%s %s ' $p $u; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$p$u; done; done
curl -s http://127.0.0.1:8000/metrics | grep build_info
python3 -c "import json;k=json.load(open('$HOME/sandbox/.release-state/known-good.json'));print(k['git_commit_sha'],k['image_reference'],k['image_id'])"
sudo docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
sudo docker image ls document-storage-rollback
```

```bash
# [Git Bash]
bash scripts/production_external_checks.sh          # 20 of 20
```

Go: all `200`; `build_info` shows `RELEASE_SHA`; known-good equals the manifest's commit, reference and image ID; three
containers (`document-storage-api`, `document-storage-agent`, `document-storage-db`); both rollback tags present;
authenticated `/health/provider` `200` (shared Dropbox through M2). The legacy `/workflows/meeting` and `/files` routes
still answer only behind the gateway login.

### 11.4 Turn on sign-in: proxy discovery and rebaseline

```bash
# [prod SSH]
sudo docker inspect -f '{{range $n, $net := .NetworkSettings.Networks}}{{$n}} gateway={{$net.Gateway}} ip={{$net.IPAddress}}{{"\n"}}{{end}}' document-storage-api
```

Build the sign-in file from the staged one with **those exact gateway addresses**, without printing anything else:

```bash
# [prod SSH]  replace A.B.C.D (and ,E.F.G.H) with the printed gateway address(es); B is the 10.5 folder
B=~/m2-release-backup-<stamp from 10.5>
install -m 600 ~/.docstore/m2-auth-preparation/runtime.env ~/sandbox/.env.signin
sed -i 's/^FORWARDED_ALLOW_IPS=.*/FORWARDED_ALLOW_IPS=A.B.C.D/' ~/sandbox/.env.signin
grep -c '^PRODUCTION_SLACK_SIGN_IN=1$' ~/sandbox/.env.signin                  # 1
grep -c '^FORWARDED_ALLOW_IPS=[0-9.,]*$' ~/sandbox/.env.signin                # 1
CID=$(python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['compatibility']['compatibility_id'])")
cp -p ~/sandbox/.env "$B/env.m2-dark"
install -m 600 ~/sandbox/.env.signin ~/sandbox/.env
cd ~/sandbox && python3 -m scripts.deploy_release rebaseline --compose-file compose.production.yaml \
  --runtime-env "$HOME/sandbox/.env" --agent-env "$HOME/sandbox/agent.env" --secrets-dir "$HOME/sandbox/secrets" \
  --state-dir "$HOME/sandbox/.release-state" --authorized-image-repository ghcr.io/dayana20/sandbox \
  --deployment-id rebaseline-signin-$(date -u +%Y%m%d%H%M) --confirm "$CID" --docker-sudo
```

`~/sandbox` is at `RELEASE_SHA`, so its `compose.production.yaml` is the same file the release used. Expected:
`... : rebaselined`. Then the proof, with the production domain (GATEWAY-AUTH stage B step 9): `401`, `403`, `403`;
narrow and re-baseline again if two addresses were listed.

Failure: the service is down while a rebaseline fails. `install -m 600 "$B/env.m2-dark" ~/sandbox/.env` and run the
same command with the same `--confirm "$CID"`.

Then `lab_gateway_checks.sh "$PROD_DOMAIN"` (it is generic; every line `PASS`) and matrix rows `AUTH-01` to `AUTH-11` on
production with the two test users only.

### 11.5 Providers, one at a time

Order: Dropbox, Trello, Google Calendar. For each: Dayana confirms the exact callback
(`https://syncflow.duckdns.org/v1/auth/{dropbox,trello,calendar}/callback`) is registered; set the one
`PRODUCTION_USER_<P>_OAUTH=1` in `~/sandbox/.env` (`sed -i`, values already staged); save the previous file in `$B`;
re-baseline as in 11.4 with the new `--confirm`; run the matrix rows for that provider on production. One provider per
rebaseline; never all at once.

**Expected while not all three are connected:** with sign-in on, every workflow uses the caller's own Dropbox, Trello
list and Google Calendar (no shared fallback). Until a user has connected all three, workflows end
`partially_completed` with the missing provider's step failed; that is the design, not a fault.

### 11.6 Real model, when authorized

Blocked until Annie and the owner authorize a key and a spending limit. Then in `~/sandbox/agent.env`:
`AGENT_MODEL_PROVIDER=anthropic|openai`, `AGENT_MODEL_NAME=<model>`, the matching key, and
`AGENT_PRICE_INPUT_PER_MTOK`, `AGENT_PRICE_OUTPUT_PER_MTOK` (from the provider's price page, dated). Edit on the VM with
`set +o history` and an editor; re-baseline as in 11.4. The release tool refuses a live provider without the name and key.
Rollback: put the previous `agent.env` back and re-baseline; or pause new runs immediately with the agent stop switch.

### 11.7 Initial users and production smoke tests

1. Two test users from an allowed workspace (matrix `ISO-*` on production, reduced: `ISO-01`, `ISO-02`, `ISO-05`, `ISO-07`).
2. One readiness question and one review preparation through the agent, approved by the user, document verified in
   that user's Dropbox ([LAUNCH-READINESS stage 3](LAUNCH-READINESS.md#4-rollout-plan-and-stop-action-rubric-105)).
3. `X-Request-ID: smoke-<date>` correlation through API and agent logs (`OBS-01`).
4. 15 minutes with no 5xx, no agent failures, memory within limits; then open to the restricted audience (at most 10
   simultaneous users, test accounts, files of 10 MiB or less).

### 11.8 Observability on the deployed host

[OBSERVABILITY section 9](OBSERVABILITY.md#9-production-checklist-yashwanth) steps 6 to 8, except step 4's `RELEASE` line
(B-10). Running the alert checker inside the API container needs `ALERT_SLACK_WEBHOOK_URL` in the API's `.env`, which
changes the configuration fingerprint (a rebaseline) and gives the API process a secret it does not use. **Recommended:**
run it from the laptop through an SSH tunnel to `127.0.0.1:8000` and `:8001`, with the webhook in that shell only. Decision: Annie, Yashwanth.

### 11.9 Rollback triggers (from the readiness plan)

Roll back immediately (application rollback, section 12): any cross-user read or unapproved write; post-deployment
readiness failure (automatic); 5xx above 5 % over 5 minutes or above 1 % over a day; a failed external check after
replacement. **Pause first** (stop switches) for a missed target, an alert, swap above 1 GiB or available memory below
200 MiB for 5 minutes, a stuck run older than 5 minutes, or the model's spending limit
([readiness section 9](HW3-M2-OPERATIONAL-READINESS.md#9-staged-production-rollout)).

### 11.10 Post-deployment evidence

| Evidence | Where |
| --- | --- |
| Publication run, manifest artifact, digest, image ID | `docs/evidence/release/` (new, sanitized) |
| Deployment run summary and `digest-deployment-*` artifact (state files, no addresses) | same |
| Each rebaseline line and the compatibility ids before/after | same |
| `production_external_checks.sh` and `lab_gateway_checks.sh` outputs | same |
| Matrix results on production | the matrix's result columns |
| Operations view snapshot (`status --window 0 --markdown`) | `docs/evidence/observability/` |
| First backup id, off-host copy checksum | `docs/evidence/release/` |

Evidence PRs merge **after** 6E so the freeze holds through the release.

## 12. Rollback: three different things

| | Application rollback | Database recovery | Docker image-store rollback |
| --- | --- | --- | --- |
| **What it changes** | The API and agent containers, to the known-good image by local ID (no build, no tag trust) | The database contents, from an encrypted backup | Which Docker image store the daemon uses (`/etc/docker/daemon.json`) |
| **What it never changes** | The database; documents, events and cards already written | The live volume (restore goes to a new container; promotion repoints, keeps the old volume) | Data on disk |
| **Tool** | `deploy_release.py` (automatic on failure; `recover` after an interruption; `finalize` after external checks) | `scripts/db/restore.sh`, `verify_restore.sh`, `promote_restore.sh` ([DATABASE-RECOVERY](runbooks/DATABASE-RECOVERY.md)) | [Migration plan section 8](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md) and its guarded tools |
| **Target** | First deployment: the M1 legacy baseline. After `finalize`: the last finalized M2 release only | The chosen backup; loses every write after its snapshot | The retained containerd store |
| **When** | Readiness or external-check failure; triggers in 11.9 | Data lost or corrupt, by team decision | **Only while production still runs M1 and before 10.7.** After the first M2 deployment it would hide the M2 images and containers; it is not a release rollback |
| **Side effects** | Rolling back to M1 removes the agent; the schema stays at `0010` | `promote_restore.sh` writes `DB_VOLUME_NAME` into `.env`, which changes the configuration fingerprint: re-baseline before the next release. Reconcile approvals and provider effects ([section 4](runbooks/DATABASE-RECOVERY.md#4-after-a-restore-reconcile-before-allowing-writes)) | A Docker restart (minutes of outage; 277.79 s observed for the forward migration) |

**Migrations are not reversed.** `alembic downgrade` drops the tables `0005` to `0009` created, with their sessions,
connections and CLI tokens. Rollback relies on migrations being additive; restoring the data is the only way back to an
older schema, and it is a team decision.

**Returning to M1 after M2 is finalized** is not something the tool does: known-good is then the M2 release. It is a manual
emergency procedure (stop the M2 containers, check out `483e58c`, restore `env.m1`, `docker compose up -d --no-build api`,
then move `.release-state/` aside before any later release). Not rehearsed; owner's decision only.

## 13. Phase 6E: GitHub Release and evidence

| | |
| --- | --- |
| **Owner** | Yashwanth (creates), team (decision line and tag name) |
| **Dependencies** | 11.7 passed; launch decision signed in [LAUNCH-READINESS.md](LAUNCH-READINESS.md) section 5 |
| **Evidence** | The release URL; the attached manifest |
| **Failure action** | A wrong tag or notes: edit the release (`gh release edit`); never delete and re-create a tag someone may have fetched |

After 11.7 passes and the team signs the launch decision:

```bash
# [Git Bash] the tag must NOT start with deploy-oci- (that pattern starts the M1 workflow)
gh release create hw3-m2-<version> --target "$RELEASE_SHA" --title "HW3 Milestone 2: <version>" \
  --notes-file release-notes.md
```

`release-notes.md` (written by hand, sanitized): commit, image reference by digest, image ID, publication run and
attempt, deployment run and attempt, migration head `0010`, the matrix summary, known limitations (checklist), and the
rollback identity. Attach the release manifest (`gh release upload hw3-m2-<version> release-<run>/release-manifest.json`).

Then lift the freeze and merge the evidence PRs.
