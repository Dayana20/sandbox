# Runbook: database recovery

For whoever is on call. You do not need to know the code. Every command runs from `~/sandbox` on the server unless it says otherwise. Background: [HW3-M2-DATABASE.md](../HW3-M2-DATABASE.md).

**Never** run `docker compose down -v`, `docker volume rm` on a live volume, `alembic downgrade`, or a restore into `document-storage-db`. They delete data. No step below deletes a volume.

## 1. Is the database the problem?

```bash
scripts/db/health.sh
```

| Output | Meaning | Go to |
| --- | --- | --- |
| Four `ok` lines | Database is fine | Look at the API instead |
| `FAIL server` | PostgreSQL is not running or not answering | Step 2 |
| `FAIL app_role_login` | Running, but the API's role cannot log in (password changed?) | Check `DOCSTORE_APP_PASSWORD` in `db.env` matches `DATABASE_URL` in `.env` |
| `FAIL schema_revision` | Code and schema disagree | `scripts/db/migrate.sh --check`; run `scripts/db/migrate.sh` only if this release added a migration |

API symptom: requests return `503 database_unavailable`.

## 2. Try a restart first (no data loss)

```bash
sudo docker compose ps db
sudo docker compose logs --tail 50 db
sudo docker compose restart db
scripts/db/health.sh
```

The data lives in the `docstore-pgdata` volume, so a restart or `sudo docker compose up -d --force-recreate db` keeps it. If PostgreSQL starts and health is ok, stop here and write down what happened.

## 3. Restore from a backup (only if the data is gone or corrupt)

Decide this with the team: everything written after the backup will be lost.

1. **Stop new writes**, so nothing changes while you restore:
   ```bash
   sudo docker compose stop api
   ```
2. **Pick the backup.** The newest is usually right:
   ```bash
   ls -1t backups/*.manifest.json | head -3
   cat backups/<id>.manifest.json      # note snapshot_started_at_utc: everything after it is lost
   ```
   If the server's copy is gone, copy `<id>.dump.age` and `<id>.manifest.json` back from the off-host location into `backups/`.
3. **Get the private key** from the team's secrets (it is never stored on the server) and copy it to a temporary file, e.g. `/tmp/key.txt` (`chmod 600`).
4. **Restore into a new, separate database** (the live one is never touched):
   ```bash
   scripts/db/restore.sh <id> /tmp/key.txt
   ```
   Success ends with `restore_ok …` and `restore_target=docstore-restore-<time>`. Any `restore_refused reason=…` means nothing was changed; read the reason (table in HW3-M2-DATABASE.md, section 5).
5. **Check it.** At least, connect and count rows:
   ```bash
   sudo docker exec docstore-restore-<time> psql -U docstore_owner -d docstore -c "select status, count(*) from workflows group by status"
   ```
   If you have an expected snapshot from before the incident, also run `scripts/db/verify_restore.sh docstore-restore-<time> expected.json`.
6. **Switch over** once the restore looks right. Nothing is deleted: the database is pointed at the restored volume, and the old volume stays as it was (for inspection, or to switch back).
   ```bash
   scripts/db/promote_restore.sh docstore-restore-<time>
   scripts/db/health.sh
   ```
   This writes `DB_VOLUME_NAME=docstore-restore-<time>-data` into `.env`, so later `docker compose` commands and deploys keep using the restored data. To switch back, edit that line and run `sudo docker compose up -d db`. Remove the old volume only later, by hand, once everyone agrees it is not needed.
7. **Before starting the API again**, do section 4.
8. **Clean up** the key: `shred -u /tmp/key.txt`. (If you did not promote a restore target, remove it with `scripts/db/cleanup_restore.sh docstore-restore-<time>`.)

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
3. **Sessions and provider connections** are not in this database yet (they are in memory and are lost on any restart). Once they are, revoke sessions issued after the snapshot and ask users to reconnect providers.
4. **Start the API** and check:
   ```bash
   sudo docker compose start api
   curl -fsS https://<host>/health
   ```
5. **Write down** the backup id, snapshot time, time of failure, time service was back, what was lost, and what you reconciled.

## 5. Escalate when

- `restore.sh` refuses with `artifact_checksum_mismatch` or `decryption_failed` for every recent backup.
- No backup is newer than 48 h.
- Health still fails after a restore.

Contact: Shini (database, scripts), Yashwanth (server, off-host backups, secrets).
