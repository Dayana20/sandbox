# HW3 Milestone 2: integration assessment and Stage 1F work

Assessed 2026-11-30. This is an assessment only: **no integration fix has been
made**, and nothing was merged, pushed, deployed or changed in OCI.

## Integration branch

**`hw3-milestone2` remains the team's shared integration and release branch**
(confirmed by the owner). Application CI and the Terraform workflow target it,
and the publish and digest deployment workflows run only from it. All Stage 1F
changes reach it through reviewed pull requests.

`AGENTS.md` and `docs/WORKFLOW.md` on that branch still describe an earlier
layout (`milestone-3`) and need updating.

## What was inspected

| Branch | Commit | State | Content |
| --- | --- | --- | --- |
| `yashwanth-hw3-m2-release` | `78a2c35` | Not on the remote | Release engineering and Terraform |
| `hw3-milestone2` | `cf35e09` | Inspected first | PR #59 local authentication; PR #61 workflow API, database models, migration `0001` |
| `hw3-milestone2` | `da834a0` | Current at assessment | Adds PR #62 agent service and PR #63 observability, migration `0002` |
| `shini/hw3-db-infra` | `918dd69` | Not merged | PostgreSQL service, roles, migrations, encrypted backup and restore |
| `annie/hw3-observability` | `85044ad` | One commit not merged | Agent run cancellation, migration `0003` (adds a column) |
| `shini/hw3-contract-inventory` | `c538344` | Not merged | One document |

Our branch was 6 commits ahead of and 14 behind `da834a0`. No CLI, Slack
integration, production sign-in or persistent provider connection was found.

Branches move. Re-check these commits before acting on this document.

## How to read the evidence

| Label | Meaning |
| --- | --- |
| **Reproduced** | Observed by running it, on a throwaway copy combining our branch with `hw3-milestone2` at `da834a0` |
| **Inspected** | Read from code or files. The behaviour was not run |
| **Documented** | Stated in GitHub's documentation; not tried on this repository |
| **Unverified** | An assumption, or not checked |

The combined copy resolved the two textual conflicts by keeping both sides. It
is not a merge commit and was not kept.

## Pending Stage 1F work: integration blockers

All are **pending**. "Merged" means the cause is already on `hw3-milestone2`;
"branch" means it arrives with an unmerged branch.

| ID | Blocker | Evidence | Source | Plan |
| --- | --- | --- | --- | --- |
| B1 | `ci.yml` and `requirements.txt` conflict with our branch | Reproduced | Merged | F1 |
| B2 | Release image does not build: the build allowlist excludes `alembic.ini`, `migrations/` and `services/` | Reproduced | Merged | F1 |
| B3 | App does not start: new runtime dependencies are not in `requirements-runtime.txt` | Reproduced | Merged | F1 |
| B4 | `alembic` is not on `PATH` in the release image, and the database scripts call it by name | Reproduced (path); Inspected (scripts) | Branch | F1 |
| B5 | Health checks pass when no usable database is configured | Reproduced | Merged | F3 |
| B6 | No production sign-in: workflow and agent routes return 401 | Reproduced (401); Inspected (no other method) | Merged | F0 |
| B7 | The gateway consumes and clears the `Authorization` header that callers need | Inspected | Merged | F0 |
| B8 | Development sign-in is not refused unless `ENV=production` is set | Reproduced | Merged | F3 |
| B9 | The released API could not reach the database: separate Compose projects | Inspected | Branch | F3 |
| B10 | Release tooling manages one service; the agent and database are not in release Compose | Inspected | Merged and branch | F3 |
| B11 | Once a release is recorded, any `.env` or Compose change blocks later ones: no re-baselining | Inspected | Existing | F3 |
| B12 | No schema version in the release manifest, and no backup or migrate step | Inspected | Existing | F3 |
| B13 | The release workflows cannot be run: not on the default branch; protected environments need the repository owner | Documented; Inspected | Existing | F4 |
| B14 | Teammate documents disagree on whether the agent may access the database | Inspected | Merged and branch | F0 |
| B15 | Container memory limits together exceed the VM's memory | Inspected | Merged and branch | F0 |

### Re-check, 2026-12-01

`hw3-milestone2` is now `06c0eda`, which adds the database service (PR #66) and
database-backed local authentication (PR #69, migration `0005`). This was a
reading of files and a trial three-way merge. **Nothing was built or run**, so the
evidence above still refers to `da834a0`.

| ID | On `06c0eda` |
| --- | --- |
| B1 | Still conflicts: `ci.yml`, `requirements.txt` |
| B2 | Still expected: the merged `Dockerfile` copies `services/`, `migrations/` and `alembic.ini`, which the build allowlist excludes |
| B3 | Still expected: the new dependencies are not in `requirements-runtime.txt` |
| B4 | Still expected: the scripts call `alembic` by name |
| B5 | `/health` still answers `ok` without looking at the database |
| B6 | Sign-in is still described as local-only, with localhost callbacks. No production sign-in |
| B7, B8, B9 to B12, B14 | Not re-assessed |
| B13 | `main` still has only `ci.yml` |
| B15 | Limits are 650 + 192 + 128 MiB before the agent, on 1 GB |

Provider connections can now be kept in the database, with a new
`TOKEN_ENCRYPTION_KEY` secret to protect.

The disposable host for F5 [exists](HW3-M2-DISPOSABLE-RUNBOOK.md) until
2026-12-08. Its SSH accepts one operator address, so GitHub-hosted runners cannot
reach it: run the release script directly.

## Findings

### Docker (B2, B3, B4)

- **Reproduced:** the combined tree fails to build on `alembic.ini`,
  `migrations` and `services`.
- **Reproduced:** with those allowed, importing the app fails with
  `ModuleNotFoundError: itsdangerous`. The release image installs only
  `requirements-runtime.txt`; the new dependencies were added to
  `requirements.txt`.
- **Reproduced:** with both fixed on the throwaway copy, the API and the agent
  start and answer their health routes.
- **Reproduced:** `alembic` is not on `PATH` in that image; `python -m alembic`
  runs.
- **Inspected:** `scripts/__init__.py` and `scripts/observability/` are also
  excluded by the allowlist and are needed in the image.

### What the existing checks catch

- **Reproduced:** on the combined tree, tests (1439 passed, 12 skipped), Ruff
  and `mypy .` all pass. The skips are the Docker context test and the Terraform
  rehearsals, which were not rerun on this tree. Migrations ran against SQLite
  there, not PostgreSQL.
- **Inspected:** CI runs `docker build`, so it would catch B2. It never starts
  the image, so it would not catch B3 or B4.
- **Inspected:** the publish workflow's smoke test starts the container and would
  catch B3. Nothing would catch B4.

### Compose and release tooling (B9, B10, B11, B12)

All **Inspected**; no database or multi-service release was run.

- The database branch adds `db` to `compose.yaml`. Digest releases use
  `compose.production.yaml` under a different project name, so the two would be
  on different default networks.
- No Compose file defines the agent. `compose.production.yaml` has only `api`,
  and `compose.yaml`'s `api` builds on the host.
- The database tools service uses `build:`, which the release validator rejects
  in release Compose.
- The migration and health scripts run through `compose.yaml`'s `api` service,
  not the released digest.
- The release script replaces, verifies and rolls back only `api`. Its
  compatibility record fixes the service list and null database versions.
- Runtime validation does not require `DATABASE_URL` or `ENV`.
- Rollback compatibility covers every non-comment line of `.env`. Once a release
  is recorded, these would block the next one: adding database or sign-in
  settings; putting `RELEASE=<sha>` in `.env`, as the observability checklist
  describes (this would block every release); promoting a database restore,
  which writes to `.env`; and any change to `compose.production.yaml`.
- Limits for the API, database, agent and backup job total about 1.2 GB, on a
  VM with 1 GB. The teammates' documents report much lower local usage; nothing
  was measured on the VM.

### Health (B5)

- **Reproduced:** with no `DATABASE_URL`, `/health`, `/`, `/metrics` and the
  agent's `/health` and `/health/ready` return 200. The default database file
  cannot be created in the image.

### Authentication (B6, B7, B8)

- **Reproduced:** in the default mode, workflow routes and agent runs return 401.
- **Inspected:** the only accepted credentials are development ones. Slack
  sign-in works only in a local development setup.
- **Reproduced:** the app refuses development sign-in when `ENV=production`, and
  accepts it when `ENV` is not set.
- **Inspected:** the gateway uses `Authorization` for its own login, then clears
  it.
- **Inspected:** provider connections are kept in memory and lost on restart; a
  token encryption key is a new secret to protect.

### Database configuration (B14)

- **Inspected:** a new database settings file with passwords, a `DATABASE_URL`, a
  backup recipient file, and a backup private key to keep off the server.
- **Inspected:** initialisation files are mounted from the repository and the
  database scripts expect a checkout. The release bundle carries neither.
- **Inspected:** the database document says the agent has no database access;
  the merged agent stores its runs in the database.
- **Unverified:** no off-host backup destination has been chosen.
- **Inspected:** migrations `0001`, `0002` and the pending `0003` form one chain.

### CI/CD

- **Reproduced:** the same two textual conflicts as B1; between the database
  branch and `hw3-milestone2`, `.env.example` also conflicts.
- **Inspected:** the Milestone 1 deploy workflow refuses any commit other than the
  tip of `hw3-milestone1`, so merging into `hw3-milestone2` does not change
  production.
- **Unverified:** after the first digest release, using the Milestone 1 deploy
  path again would likely collide with the released container.

### Terraform

All **Inspected**.

- No file overlaps, and production adoption needs no change. The new work
  publishes no new public port.
- A disposable host would also need the database settings and backup
  directories, the database files and scripts, an agent route in Nginx and a
  backup schedule.
- Container log rotation is already set by the bootstrap. Production's setting
  is unverified.

## Reuse teammate work

| Existing work | Use it for |
| --- | --- |
| Database and tools services, pinned PostgreSQL image, role setup | The database; do not define another |
| Migration, backup and health scripts | Release steps before replacing the application |
| Restore, verify and promote scripts, recovery runbook | The data half of Stage 1E recovery evidence |
| Additive migrations, no automatic downgrade | The release rollback rule |
| Database-unavailable response, bounded pool and timeouts | Failure behaviour |
| PostgreSQL service in CI (already merged) | Migration tests |
| Agent runs from the same image with another command | One digest and manifest for both services |
| Health, readiness and metrics routes; status and alert scripts | Post-deploy verification and monitoring |
| Write and agent pause switches | Quieting writes during migration or restore |
| Load test and service objectives | Release acceptance evidence |

## Registering the release workflows without merging application code

### Facts

| Fact | Evidence |
| --- | --- |
| A manually dispatched workflow must exist on the default branch ([GitHub](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)) | Documented |
| The default branch is `main`, whose only workflow is CI | Inspected |
| Running a workflow needs write access (same page) | Documented |
| A job naming a missing environment creates it **with no protection rules** ([GitHub](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)) | Documented |
| On a personal-account repository only the owner can configure environments (same page) | Documented |
| On GitHub Free, environments need a public repository; required reviewers on Free, Pro and Team need a public repository ([GitHub](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)) | Documented |
| Every job in both release workflows is limited to `hw3-milestone2`, and the only trigger is manual, so copies on `main` stay inert | Inspected |
| The repository's account type, visibility, plan and current settings | **Unverified** |
| Dispatching on a branch runs that branch's copy of the workflow | **Unverified**; confirm on the first run |

### Prerequisites, in order

1. The repository owner confirms that the plan and visibility allow environments
   with reviewers, or agrees another approval control.
2. The owner creates `ghcr-publishing` and `oci-m2-digest-deployment`, with
   required reviewers and deployments limited to `hw3-milestone2`. This comes
   **before** the workflows are registered.
3. The owner protects `hw3-milestone2` and confirms that Actions may use the
   pinned third-party actions and write packages.
4. The team grants an exception: `docs/WORKFLOW.md` marks `main` as frozen.
5. A pull request into `main` adds **only** `publish-image.yml` and
   `deploy-image-oci.yml`, identical to the integration branch's copies. No
   application code, scripts or tests.
6. The same workflows, the release tooling and the F1 fixes are on
   `hw3-milestone2`.
7. The owner adds the deployment secrets listed in
   [the release document](HW3-M2-RELEASE-ENGINEERING.md) to the deployment
   environment, with a read-only registry identity.

Making `hw3-milestone2` the default branch would avoid touching `main`, but
changes pull request defaults for everyone; it needs team agreement.

## Stage 1F plan

Nothing here has started.

| Step | Work | Closes |
| --- | --- | --- |
| **F0. Decide** | Approval control and registration route; production sign-in and how it passes the gateway; agent database access and role; memory on 1 GB or another host; off-host backups; whether launch includes workflows before sign-in exists | B6, B7, B14, B15 |
| **F1. Integrate release tooling** | Pull request into `hw3-milestone2`: resolve conflicts; move runtime pins to `requirements-runtime.txt`; extend the build allowlist; make migrations runnable in the image; have CI and the smoke test **start** the image | B1 to B4 |
| **F2. Merge the database work** | After F1; resolve `.env.example`; include the pending agent commit | |
| **F3. Extend releases** | A long-lived data stack apart from the release stack, on a shared network; release both API and agent; require `ENV=production` and `DATABASE_URL`; database readiness check; schema version, backup and migrate before replacement, never automatic downgrade; keep `RELEASE` out of `.env`; authorized re-baselining; ship database scripts | B5, B8 to B12 |
| **F4. Publish** | Registration prerequisites, then one approved publication. Completes Stage 1A | B13 |
| **F5. Disposable evidence** | With approval and a quota check: deploy, fail and roll back, back up, restore and verify, rebuild, tear down. Completes Stages 1D and 1E | |
| **F6. Production** | Certificate confirmed, backup approved; data stack and final `.env`; one approved digest release with public checks; retire the Milestone 1 deploy path | |

Two points to carry into the plan:

- **Before the first digest release**, recreate the running Milestone 1
  container with the final `.env`. The first release then records the final
  configuration as its baseline, so launch does not depend on re-baselining.
  Later changes still do. This is **Unverified**: rehearse it in F5.
- The protected deployment workflow targets production. For F5, either give a
  disposable host its own environment, or run the release script directly, which
  leaves the workflow untested.

Terraform production adoption (Phase 2C) does not depend on any of this.

## Not verified

- The unmerged branches were not built or tested together with ours.
- Compose networking and release behaviour with a database were not run.
- No GitHub setting was read.
- Nothing was measured or run on the production host.
