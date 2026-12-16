# Runbook: database recovery

For whoever is on call. You do not need to know the code. Every command runs from `~/sandbox` on the server unless it says otherwise. Background: [HW3-M2-DATABASE.md](../HW3-M2-DATABASE.md).

**Never** run `docker compose down -v`, `docker volume rm` on a live volume, `alembic downgrade`, or a restore into `document-storage-db`. They delete data. No step below deletes a volume.

Tested independently on Dec 2 by Laya, who did not write it: [evidence](../evidence/recovery/independent-db-restore-laya-2026-12-02.md). Her findings are fixed below and in the scripts.

## Before you start

1. **Keep the connection alive.** An idle SSH session drops: connect with `ssh -o ServerAliveInterval=30 …`, and check that the prompt shows the server before each step.
2. **Tell the scripts which Compose project the database runs in.** On a release host (production and the lab) the database runs from `compose.data.yaml`, not `compose.yaml`, and one-off checks must use the running release's image instead of building one. From `~/sandbox`:
   ```bash
   export COMPOSE_FILE=compose.data.yaml
   export DOCSTORE_IMAGE="$(python3 -c "import json;print(json.load(open('.release-state/known-good.json'))['image_reference'])")"
   db() { sudo env COMPOSE_FILE="$COMPOSE_FILE" DOCSTORE_IMAGE="$DOCSTORE_IMAGE" "$@"; }
   ```
   The scripts need Docker access, which needs `sudo`, and plain `sudo` drops these two settings, so run every script and `docker compose` command below through `db`. A script that would address a different project from the running database refuses and says so; nothing is changed. On a developer machine (`compose.yaml`), skip this and drop the `db` prefix.
3. **Container names**: `sudo docker ps --format '{{.Names}}'` should show `document-storage-db`, `document-storage-api` and `document-storage-agent`.

## 1. Is the database the problem?

```bash
db scripts/db/health.sh
```

It takes up to about 30 seconds (the schema check starts the release image once). If it prints nothing for over a minute, press Ctrl+C and read the revision directly: `sudo docker exec document-storage-db psql -U docstore_owner -d docstore -Atc 'select version_num from alembic_version'`.

| Output | Meaning | Go to |
| --- | --- | --- |
| Five `ok` lines | Database is fine | Look at the API instead |
| `FAIL server` | PostgreSQL is not running or not answering | Step 2 |
| `FAIL app_role_login` | Running, but the API's role cannot log in (password changed?) | Check `DOCSTORE_APP_PASSWORD` in `db.env` matches `DATABASE_URL` in `.env` |
| `FAIL schema_revision` | Code and schema disagree | `scripts/db/migrate.sh --check`; run `scripts/db/migrate.sh` only if this release added a migration |

API symptom: requests return `503 database_unavailable`.

## 2. Try a restart first (no data loss)

```bash
db docker compose ps db
db docker compose logs --tail 50 db
db docker compose restart db
db scripts/db/health.sh
```

The data lives in the `docstore-pgdata` volume, so a restart or `sudo docker compose up -d --force-recreate db` keeps it (prefix it with `db` as above). If PostgreSQL starts and health is ok, stop here and write down what happened.

## 3. Restore from a backup (only if the data is gone or corrupt)

Decide this with the team: everything written after the backup will be lost.

1. **Stop new writes**, so nothing changes while you restore. On a release host the API and the agent run in another Compose project, so stop them by name:
   ```bash
   sudo docker stop document-storage-api document-storage-agent
   ```
2. **Pick the backup.** The newest is usually right:
   ```bash
   sudo sh -c 'ls -1t backups/*.manifest.json | head -3'   # the folder is root-only; sh -c lets root expand the *
   sudo cat backups/<id>.manifest.json                     # note snapshot_started_at_utc: everything after it is lost
   ```
   If the server's copy is gone, copy `<id>.dump.age` and `<id>.manifest.json` back from the off-host location into `backups/`.
3. **Get the private key** from the team's secrets (it is never stored on the server) and copy it to a temporary file, e.g. `/tmp/key.txt` (`chmod 600`).
4. **Restore into a new, separate database** (the live one is never touched):
   ```bash
   db scripts/db/restore.sh <id> /tmp/key.txt
   ```
   Success ends with `restore_ok …` and `restore_target=docstore-restore-<time>`. Any `restore_refused reason=…` means nothing was changed; read the reason (table in HW3-M2-DATABASE.md, section 5).
5. **Check it.** At least, connect and count rows:
   ```bash
   sudo docker exec docstore-restore-<time> psql -U docstore_owner -d docstore -c "select status, count(*) from workflows group by status"
   ```
   If you have an expected snapshot from before the incident, also run `db scripts/db/verify_restore.sh docstore-restore-<time> expected.json`.
6. **Switch over** once the restore looks right. Nothing is deleted: the database is pointed at the restored volume, and the old volume stays as it was (for inspection, or to switch back).
   ```bash
   db scripts/db/promote_restore.sh docstore-restore-<time>
   db scripts/db/health.sh
   ```
   Before changing anything it checks that `DB_VOLUME_NAME` (your shell, or `.env`) names the volume the database actually runs on; if not, it stops and says so. It then stops the API, the agent and the database, checks that the database really stopped, starts it on the restored volume, waits until it is healthy and checks that the restored volume is the one mounted. Only then does it write `DB_VOLUME_NAME=docstore-restore-<time>-data` into `.env`, keeping the file's owner and mode (a new `.env` belongs to the user who ran `sudo`), so later `docker compose` commands and deploys keep using the restored data. What it ends with:

   | Last line | Meaning | Do |
   | --- | --- | --- |
   | `promote_ok live_volume=… previous_volume=…` | Switched | Step 7 |
   | `switch failed (…). The database is back on <previous> and healthy` | Nothing changed: `.env` and the restored copy are as they were | Fix the cause it names, run it again |
   | `ROLLBACK FAILED (…)` | The database is down; nothing was deleted | Section 2, then escalate (section 5) |
   | Any other `error:` before "stopping" | Refused before changing anything | Do what it says (usually `COMPOSE_FILE`, `DOCSTORE_IMAGE` or `DB_VOLUME_NAME`) |

   **On a release host, the release owner must rebaseline before the next deploy.** `DB_VOLUME_NAME` in `.env` is part of the configuration fingerprint the release tool records, so the release tool's record no longer matches the host: before the next deploy, the known-good release is recreated with the new configuration (`python3 -m scripts.deploy_release rebaseline …`, Yashwanth; [HW3-M2-FINAL-EXECUTION-RUNBOOK.md](../HW3-M2-FINAL-EXECUTION-RUNBOOK.md), "Database recovery"). To switch back later, edit that line and run `db docker compose up -d db`. Remove the old volume only later, by hand, once everyone agrees it is not needed.
7. **Before starting the API again**, do section 4.
8. **Clean up** the key: `shred -u /tmp/key.txt`. (If you did not promote a restore target, remove it with `db scripts/db/cleanup_restore.sh docstore-restore-<time>`.)

## 4. After a restore: reconcile before allowing writes

The backup is a picture of the database at `snapshot_started_at_utc`. The outside world kept going.

1. **Find the gap.** Workflows and approvals after the snapshot are gone from the database, but their effects may exist: Dropbox review files under `/projects/<KEY>/reviews/`, calendar events, Trello cards.
2. **Check for "zombie" approvals.** Proposals restored as `awaiting_approval` may already have been approved and executed after the snapshot. Before re-enabling the API, list them:
   ```bash
   sudo docker exec document-storage-db psql -U docstore_owner -d docstore -c "select id, user_id, created_at from proposals where status = 'awaiting_approval' and created_at < '<snapshot time>'"
   ```
   For each, check whether its target file exists in Dropbox (path is in the proposal payload). If it exists, **cancel the proposal** rather than letting it run again:
   ```bash
   sudo docker exec document-storage-db psql -U docstore_owner -d docstore -c "update proposals set status = 'cancelled' where id = '<id>'"
   ```
   The API would not overwrite the file anyway (an existing different file is a conflict), but cancelling avoids a confusing failure for the user.
3. **Sign-ins.** The restored database brings back sessions and CLI credentials as they were at the snapshot, including ones a user signed out of, or revoked, after it. Revoke them all; everyone signs in again:
   ```bash
   sudo docker exec document-storage-db psql -U docstore_owner -d docstore -c "update auth_sessions set revoked_at = now() where revoked_at is null; update cli_credentials set revoked_at = now() where revoked_at is null; update cli_token_families set revoked_at = now() where revoked_at is null"
   ```
   A provider disconnected after the snapshot shows as connected again, but its tokens were revoked at the provider, so the user is asked to reconnect on first use.
4. **Start the API** and check:
   ```bash
   sudo docker start document-storage-api document-storage-agent
   curl -fsS https://<host>/health
   ```
5. **Write down** the backup id, snapshot time, time of failure, time service was back, what was lost, and what you reconciled.

## 5. Escalate when

- `restore.sh` refuses with `artifact_checksum_mismatch` or `decryption_failed` for every recent backup.
- No backup is newer than 48 h.
- Health still fails after a restore.

Contact: Shini (database, scripts), Yashwanth (server, off-host backups, secrets).
