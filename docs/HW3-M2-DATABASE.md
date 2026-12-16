# Database: PostgreSQL, migrations, backups (HW3 Milestone 2, Phase 3)

Owner: Shini (schema, migrations, backup and restore tooling). Production instance, secrets, off-host storage and scheduling: Yashwanth.

Status: implemented and tested **locally** on branch `shini/hw3-db-infra` (on top of PR #61). Not deployed. Evidence: [docs/evidence/phase3-db-recovery.json](evidence/phase3-db-recovery.json). Recovery procedure: [runbooks/DATABASE-RECOVERY.md](runbooks/DATABASE-RECOVERY.md).

## 1. What exists (audit, Phase 3A)

| Item | Value |
| --- | --- |
| Driver, ORM, migrations | psycopg 3.2.13, SQLAlchemy 2.0.44, Alembic 1.17.2 (`requirements.txt`) |
| Models | `app/db/models.py` |
| Migrations | `migrations/versions/`: `0001` workflows, proposals, approvals; `0002` agent runs (Annie, #62); `0003` agent run cancel (Annie, #64); `0004` agent role grants; `0005` auth persistence; `0006` connection revocation; `0007` CLI credentials; `0008` provider lifecycles; `0009` CLI OAuth; `0010` API role may DELETE from `provider_oauth_transactions`; `0011` Slack request replays, with the API role's DELETE on that table (Laya, #105). Head = `0011`. A table the API must delete from gets its own grant in its migration, checked as the real role by `tests/test_db_role_privileges.py` |
| Session and pool | `app/db/session.py`: one engine per process, bounded pool, connect and statement timeouts |
| Who uses the database | The execution API (role `docstore_app`), and the agent service for its own `agent_runs` only (role `docstore_agent`). The agent reads workflow data only through the API |

| State (Phase 3 checklist) | Where | Status |
| --- | --- | --- |
| Users | `users` (id) | ✅ Sign-in identities belong to Dayana's auth work and will reference `users.id` |
| Provider connections | `provider_connections` | Local database-backed authentication is opt-in; production integration and credential lifecycle handling remain unfinished |
| Workflows and action results | `workflows`, `workflow_steps`, `proposals.outcome` | ✅ Status, per-step results, partial and uncertain outcomes |
| Proposals and approvals | `proposals` (version, sha256 hash, expiry), `approvals` (unique per proposal) | ✅ Actor-bound, replay-protected |
| Idempotency | `workflows` unique `(user_id, idempotency_key)` plus `request_digest` | ✅ |
| Audit | `audit_events`: action, record id, outcome, request id; no content | ✅ |
| Calendar events we created | `tracked_events` | ✅ The calendar contract cannot list (docs/CONTRACT_INVENTORY.md) |
| Agent conversations and runs | `agent_runs` (Annie, migration 0002) | ✅ Per-user runs; included in backups and recovery checks. No foreign key to `users` by design (see the model) |
| Migration state | `alembic_version` | ✅ |

## 2. Runtime (Phase 3B)

| | |
| --- | --- |
| Compose service | `db` in `compose.yaml`, container `document-storage-db` |
| Image | `postgres:17.12-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73` |
| Data | named volume `docstore-pgdata` at `/var/lib/postgresql/data` |
| Network | Compose network only. **No published port.** The API reaches it as `db:5432` |
| Roles | `postgres` (bootstrap superuser, emergencies only); `docstore_owner` (owns the schema; migrations and backups); `docstore_app` (the API: SELECT/INSERT/UPDATE only, no DELETE, no CREATE, max 15 connections); `docstore_agent` (the agent service: `agent_runs` only, max 8 connections, granted by migration 0004). Created by `infra/db/init/10-roles.sh` on first start |
| Settings for 1 GB | `shared_buffers=32MB`, `effective_cache_size=96MB`, `work_mem=2MB`, `maintenance_work_mem=16MB`, `max_connections=25`, `jit=off`; `mem_limit: 192m` |
| API pool | `DB_POOL_SIZE=3` + `DB_MAX_OVERFLOW=2`, 5 s pool and connect timeout, 15 s statement timeout |
| Health | Docker health check logs in as `docstore_owner` and runs a query (not just `pg_isready`). `scripts/db/health.sh` also checks the app role, schema revision and least privilege |
| Database down | The API answers `503 database_unavailable` within the connect timeout; no provider is called (`tests/test_db_unavailable.py`) |

`docker compose down` keeps the data. **`docker compose down -v` deletes the volume and every record in it. Never run `-v` on the VM.**

### Measured resources (local Docker 28.5.1, Apple Silicon)

| | Memory | Notes |
| --- | --- | --- |
| PostgreSQL idle | 17 MiB | With the settings above |
| PostgreSQL after 200 workflows (100 approved) | 18 MiB | DB size 8.9 MB, 6 connections; 44 workflows/s |
| API container idle | 92 MiB | Grows with traffic; capped at 650 MiB |
| Backup of the 200-workflow DB | 66 KB | 28 KB for the synthetic demo data |
| `db-tools` image | 436 MB disk | Only runs during backups |

Not measured on the OCI VM. PostgreSQL plus the API fit in about 150 MiB today; the agent service and Nginx still have to fit in what is left of the 952 MiB. Measure there before launch, and lower `mem_limit` values rather than relying on swap.

## 3. Migrations (Phase 3C)

- Run once, explicitly, **as `docstore_owner`**, before starting an API release that needs them: `scripts/db/migrate.sh`. The API never migrates itself, so containers cannot race.
- `migrations/env.py` takes the URL from `-x url=…` (tests), then `MIGRATION_DATABASE_URL` (the owner, set by `migrate.sh`), then `DATABASE_URL`. The app role cannot create tables, so a migration with the API's URL fails instead of silently running with the wrong owner.
- On PostgreSQL every migration runs in one transaction: a failing migration leaves the previous schema in place and `migrate.sh` exits non-zero, so the release must not be started.
- Tested (`tests/test_migrations.py`, SQLite and PostgreSQL 17.12 locally; PostgreSQL 17 in CI): a fresh database reaches exactly the models' schema; a populated database keeps its rows; a second upgrade changes nothing; downgrade removes everything.
- **Compatibility:** schema `0001` works with this branch's API. Future migrations should only add (new tables, nullable columns) so the previous API image keeps working with the new schema.
- **Rollback:** rolling back the API image is safe as long as migrations were additive. **Never run `alembic downgrade` or a restore as part of an automatic rollback**: both can delete data written since. A downgrade or restore is a separate, authorised recovery step.

## 4. Backups (Phase 3D)

`scripts/db/backup.sh` runs `infra/db/tools/backup.sh` in the `db-tools` container (same PostgreSQL 17.12 build, so `pg_dump` matches the server, plus `age` 1.3.2):

1. Takes a lock (`backups/.lock`; a second run exits 75), checks the database, free space (≥ 200 MB) and schema revision.
2. `pg_dump --format=custom` of one consistent snapshot, then checks the archive can be listed and has table data.
3. Encrypts it with `age` to the **public** key in `infra/db/backup-recipients.txt`, removes the plaintext, and records sha256 checksums of both.
4. Publishes `<id>.dump.age`, then `<id>.manifest.json` (non-secret: id, times, schema revision, versions, checksums, size, key prefix).
5. Retention: keeps the newest `DB_BACKUP_RETENTION_COUNT` (default 7) of its own verified backups; never prunes on a failed run or deletes the backup it just made.

The server can encrypt but **cannot decrypt**: the private key lives off the server. Files are mode 600 in a mode 700 directory. Nothing secret is printed or put on a command line.

Tested by `scripts/db/test_backup_failures.sh` (all 10 checks pass): retention, overlap refused, no recipients refused, database down fails with no partial backup, no plaintext left, file modes.

**Proposed policy** (team targets, not measured in production): backup every 24 h and before any release with a migration; keep 7; **RPO 24 h** (only if off-host copies succeed); **RTO 15 min** for the launch dataset. Measured locally: restore under 1 s, failure to verified service 10 s for the 28 KB demo dataset.

## 5. Restore (Phase 3E)

`scripts/db/restore.sh <backup-id> <private-key>` always restores into a **new** container `docstore-restore-<time>`, on its own internal network, with its own volume. `infra/db/tools/restore.sh` refuses before touching anything when:

| Refused | Reason printed |
| --- | --- |
| The target is the live database | `target_is_the_source_database` |
| The target is not a `docstore-restore-*` container | `target_must_be_a_disposable_docstore-restore_host` |
| Wrong private key | `decryption_failed` |
| Artifact modified or corrupt | `artifact_checksum_mismatch` |
| Backup id not found / manifest not successful | `backup_not_found` / `manifest_not_successful` |
| Target already has tables | `target_not_empty_<n>_tables` |
| Target PostgreSQL older than the backup | `target_postgres_older_than_backup` |

The restore runs in one transaction (`--exit-on-error --single-transaction`), then checks the restored schema revision. `scripts/db/verify_restore.sh` then compares the restored data with a snapshot of the source (`python -m app.db.recovery snapshot`) and, through the real API code: two-user isolation, consumed approvals not replayed, stale approvals refused, zero writes.

Switching the live database to a verified restore is `scripts/db/promote_restore.sh`: it points the `db` service at the restored volume (`DB_VOLUME_NAME` in `.env`) and keeps the old volume untouched. Tested locally: health ok afterwards, data from the backup present, the post-backup row absent, the old volume intact.

What a restore cannot do: undo Dropbox files, calendar events or Trello cards created after the backup, or revoke sessions and approvals that existed at backup time. See the runbook for reconciliation.

## 6. Environment contract (names only; values are secrets)

| Variable | File | Used by | Secret | Meaning |
| --- | --- | --- | --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD` | `db.env` | `db` (first start only) | password | Bootstrap superuser |
| `DOCSTORE_DB` | `db.env` | `db`, `db-tools`, scripts | no | Database name (`docstore`) |
| `DOCSTORE_OWNER_PASSWORD` | `db.env` | `db` init, `db-tools`, `migrate.sh` | yes | Schema owner |
| `DOCSTORE_APP_PASSWORD` | `db.env` | `db` init, `health.sh` | yes | API role; must match the API's `DATABASE_URL` |
| `DOCSTORE_AGENT_PASSWORD` | `db.env` | `db` init, `health.sh` | yes | Agent role; must match the agent's `DATABASE_URL` |
| `DATABASE_URL` | `.env` | API | yes | `postgresql+psycopg://docstore_app:<app password>@db:5432/docstore` |
| `DATABASE_URL` (agent process) | agent's environment | agent service | yes | `postgresql+psycopg://docstore_agent:<agent password>@db:5432/docstore`. Set it for the agent process only, overriding the API's value |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_CONNECT_TIMEOUT_SECONDS`, `DB_STATEMENT_TIMEOUT_MS` | `.env` | API | no | Defaults 3, 2, 5, 5, 15000 |
| `PROPOSAL_TTL_SECONDS` | `.env` | API | no | Default 86400 |
| `DB_BACKUP_DIR` | shell env | `backup.sh`, `restore.sh` | no | Default `./backups` (not inside the volume) |
| `DB_BACKUP_RECIPIENTS` | shell env | `backup.sh` | no (public key) | Default `infra/db/backup-recipients.txt` |
| `DB_BACKUP_RETENTION_COUNT` | shell env | `backup.sh` | no | Default 7 |
| `DB_BACKUP_ENVIRONMENT`, `APP_COMMIT` | shell env | `backup.sh` | no | Labels in the manifest |
| Backup private key | **off the server** | `restore.sh` | yes | Created by `scripts/db/init_backup_keys.sh` |

Changing a password in `db.env` after the first start does **not** change it in the database. To rotate: `docker exec -it document-storage-db psql -U postgres -d docstore -c "ALTER ROLE docstore_app PASSWORD '…'"`, then update `db.env` and `.env` and restart the API.

## 7. Commands

| Task | Command |
| --- | --- |
| Start PostgreSQL | `scripts/db/start.sh` |
| Apply migrations | `scripts/db/migrate.sh` (`--check` only reports) |
| Health | `scripts/db/health.sh` |
| Create backup keys (once) | `scripts/db/init_backup_keys.sh ~/docstore-backup-key.txt` |
| Backup | `scripts/db/backup.sh` |
| Restore into a disposable DB | `scripts/db/restore.sh <backup-id> <private-key>` |
| Verify a restore | `scripts/db/verify_restore.sh <target> <expected.json>` |
| Make a verified restore live (deletes nothing) | `scripts/db/promote_restore.sh <target>` |
| Remove a restore target | `scripts/db/cleanup_restore.sh <target>` |
| Full local demo | `scripts/db/demo_recovery.sh` |
| Backup failure tests | `scripts/db/test_backup_failures.sh` |

## 8. Production checklist for OCI (Yashwanth)

Run from `~/sandbox` on the VM, at the commit that contains this branch.

1. **Secrets.**
   ```bash
   cp db.env.example db.env && chmod 600 db.env
   # Set POSTGRES_PASSWORD, DOCSTORE_OWNER_PASSWORD, DOCSTORE_APP_PASSWORD, DOCSTORE_AGENT_PASSWORD, e.g.: openssl rand -base64 24 | tr -d '/+='
   ```
   Add to `.env`: `DATABASE_URL=postgresql+psycopg://docstore_app:<DOCSTORE_APP_PASSWORD>@db:5432/docstore`. When the agent service is added to Compose, give it `DATABASE_URL=postgresql+psycopg://docstore_agent:<DOCSTORE_AGENT_PASSWORD>@db:5432/docstore` in its own `environment:` so it does not use the API's role.
2. **Backup key.** On your **own machine**, not the VM: install `age` and run `age-keygen -o docstore-backup-key.txt`; keep that file with the team's secrets. Put only its `# public key:` value into `~/sandbox/infra/db/backup-recipients.txt` on the VM. (Or run `scripts/db/init_backup_keys.sh` on the VM and move the private key off immediately.)
3. **Start and migrate.**
   ```bash
   scripts/db/start.sh
   scripts/db/backup.sh        # skip on the very first deploy (empty database)
   scripts/db/migrate.sh
   scripts/db/health.sh        # all five lines must say ok
   ```
4. **Start the API** with the new `.env`: `sudo docker compose up -d --build api`, then check `/health` and one authenticated `GET /v1/workflows/<unknown-id>` (expect 404, not 503).
5. **Confirm no public database port:** `sudo ss -ltnp | grep 5432` prints nothing.
6. **First backup and an off-host copy.**
   ```bash
   scripts/db/backup.sh
   # copy backups/<id>.dump.age and <id>.manifest.json to the approved off-VM location
   ```
7. **Schedule** (cron, as the deploy user), then copy off-host the same way:
   ```cron
   15 3 * * * cd ~/sandbox && DB_BACKUP_ENVIRONMENT=oci scripts/db/backup.sh >> ~/docstore-backup.log 2>&1
   ```
   Alert when the newest `backups/*.manifest.json` is older than 26 h, or the log's last line is not `backup_ok`.
8. **Restore drill** (disposable, safe on the VM; needs the private key temporarily, deleted afterwards):
   ```bash
   scripts/db/restore.sh <backup-id> /path/to/docstore-backup-key.txt
   scripts/db/cleanup_restore.sh <target printed above>
   ```
9. **Deploy workflow (Stage 1F):** add `scripts/db/migrate.sh` before `docker compose up -d --no-deps api`, preceded by `scripts/db/backup.sh` when the release adds a migration. Never add `down -v`, `alembic downgrade` or a restore to automatic rollback.

## 9. Known gaps

- Provider connections and sessions (Dayana) are not in the database yet; their persistence, encryption-after-restore and isolation checks are pending until those tables exist.
- The agent service is not in `compose.yaml` yet (Yashwanth). It must run with the `docstore_agent` URL, not the API's.
- No off-host destination chosen yet (Yashwanth). Until then a backup on the VM disk does not protect against losing the VM.
- Logical backups only: no point-in-time recovery between backups.
- No independent operator rehearsal yet: needs a teammate who did not write the runbook (Phase 4 game day).
- Not measured on the 1 GB VM.
