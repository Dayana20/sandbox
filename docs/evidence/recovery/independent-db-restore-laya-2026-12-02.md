# Independent database recovery exercise (Level 5)

Run on Dec 2, 2026 on the disposable lab VM by **Laya**, who did not write the runbook
([DATABASE-RECOVERY.md](../../runbooks/DATABASE-RECOVERY.md), by Shini), without help.
Her notes follow unchanged; the fixes they led to are at the end.

**Result in one line:** the restore works (5 s, schema 0006, the data is the snapshot's, and the
loss is exactly what the backup's age predicts), but the switch-over to the restored data did not
complete on the lab, and the service came back on the original data. The cause was in the
scripts and the runbook; it is fixed and tested below. The switch-over still has to be run again
on the lab.

---

# Database recovery exercise: notes (Laya, independent run)

Runbook followed: `docs/runbooks/DATABASE-RECOVERY.md` (written by Shini; run by Laya without help).
Server: disposable lab VM (`dsam2lab`), access set up by Yashwanth.

## Timeline (UTC)

| Step | What | Time / value |
|---|---|---|
| T0 | Exercise start = "time of failure" | 2026-12-02 20:42:29 |
| | Backup id | `docstore-20261201T231633Z-7e895d22` (the only backup on the lab; status `success`, schema `0006`, 14 tables, age X25519 encrypted, 240,586 bytes) |
| | Backup `snapshot_started_at_utc` | 2026-12-01 23:16:33 (completed 23:16:34) |
| | API stopped (`sudo docker stop document-storage-api`) | 2026-12-02 20:58:02 |
| T1 | Restore finished (`restore_ok`) | 2026-12-02 21:01:33 (`restore_ok … target=docstore-restore-210036 schema=0006 restore_seconds=1 … total_seconds=5`) |
| | `promote_restore.sh` ran and failed silently (see stuck point 5) | ~2026-12-02 21:05 (`.env` modified 21:05) |
| T2 | Service back (API `/health` → `{"status":"ok"}`), **on the original data** | 2026-12-02 21:10:56 |

## Data

| | running | completed | other |
|---|---|---|---|
| Workflows before (live DB, step 2) | 3 | 680 | – |
| Workflows in restored DB (step 6, `docstore-restore-210036`) | 3 | 675 | – |

## Results

- **RPO** (data that would be lost) = T0 − snapshot time = 20:42:29 Dec 2 − 23:16:33 Dec 1 = **21 h 25 min 56 s**. Driven by how often backups run: only one backup existed on the lab.
- **Restore time** (backup → verified separate database): **5 s** (`total_seconds=5`), T1 reached 19 min 4 s after T0, most of it spent on stuck points 1–4.
- **RTO, as run** = T2 − T0 = 21:10:56 − 20:42:29 = **28 min 27 s**, but the service came back on the **original** data, because the switch-over to the restored data failed (stuck point 5). API downtime: 20:58:02 → 21:10:56 = **12 min 54 s**.
- **RTO for a full recovery onto the restored data was not achieved** in this run. It needs the runbook fix in stuck point 5 and a re-run.
- **Integrity** = the restored copy opened with schema `0006` (same as the live DB and the manifest) and its data: 3 running and 675 completed workflows. The live DB had 680 completed: the **5 completed workflows created after the snapshot are missing**, which is exactly the loss the RPO predicts. No other differences in these counts.

## Where I got stuck / what was unclear in the runbook

1. **Section 1:** `scripts/db/health.sh` failed with `permission denied while trying to connect to the docker API at unix:///var/run/docker.sock` (all five checks FAIL). The `ubuntu` user isn't in the `docker` group; it works with `sudo scripts/db/health.sh`. Suggest: the runbook should say to run the scripts with `sudo`, or add the user to the `docker` group.
2. **Section 1:** `sudo scripts/db/health.sh` printed `ok server` and `ok app_role_login`, then hung on the `schema_revision` check for over a minute and had to be stopped with Ctrl+C. That check runs `docker compose run --rm --no-deps -T api alembic heads`, which on the lab VM tries to build or start the API image just to read the expected revision. Workaround: read the revision directly with `psql` (`select version_num from alembic_version`). Suggest: the health script should take the expected revision from the released image (`DOCSTORE_IMAGE`) or a timeout, and the runbook should say how long it may take.
3. **Connection:** the SSH session dropped ("Connection reset by peer") while idle, between the health check and stopping the API. Reconnected with `-o ServerAliveInterval=30`. Nothing had been changed on the server. Suggest: the access instructions should include a keep-alive option.
4. **Section 3, step 2 (pick the backup):** `ls -1t backups/*.manifest.json` failed with `Permission denied`: the `backups` folder is readable only by root. Plain `sudo ls backups/*.manifest.json` doesn't work either, because the `*` is expanded by the user's shell first. Works with `sudo sh -c 'ls -1t backups/*.manifest.json | head -3'` and `sudo cat backups/<id>.manifest.json`. Suggest: the runbook should show these exact commands.
5. **Section 3, step 6 (switch over), the main finding.** `sudo scripts/db/promote_restore.sh docstore-restore-210036` printed only `stopping api and db (previous volume docstore-pgdata is kept)` and exited without `promote_ok`. Afterwards `document-storage-db` still had the **old** data (680 completed workflows, not the restored 675), so the switch did not happen. Likely cause (not yet confirmed on the server): on the lab the database runs as the separate data stack (`compose.data.yaml`, project `docstore-data`), but the runbook runs the scripts without `COMPOSE_FILE=compose.data.yaml`, so the script's `docker compose stop api db` and `docker compose up -d db` addressed the default `compose.yaml` project. The stop missed the real database, and the `up` failed silently (its output goes to `/dev/null`, and `set -e` ends the script). Side effects: the restore target container was removed (its volume `docstore-restore-210036-data` remains), and the script had already written `DB_VOLUME_NAME=docstore-restore-210036-data` into `.env`. The live data was never touched. Suggest: the runbook should say to `export COMPOSE_FILE=compose.data.yaml` (and `DOCSTORE_IMAGE`) on a release host; `promote_restore.sh` should check that it stopped the running database, not hide `compose up` errors, and write `.env` only after the switch succeeds.

## Other observations

- Schema revision on the lab: `0006` (read with `psql`, since the health script's check hung).
- Running containers before the exercise: `document-storage-api`, `document-storage-agent`, `document-storage-db`, all healthy. The runbook says `sudo docker compose stop api`; I stopped the API by container name (`sudo docker stop document-storage-api`) to be sure which container was affected.

## State of the lab after the exercise (for Yashwanth and Shini)

- Live database: unchanged, original data (680 completed workflows), healthy.
- API: started again at 21:10:56 UTC with `sudo docker start document-storage-api`; `/health` ok. The agent was not touched.
- `.env`: `promote_restore.sh` rewrote it. The `DB_VOLUME_NAME=docstore-restore-210036-data` line it added was removed with `sudo sed` (confirmed: `sudo grep -c '^DB_VOLUME_NAME=' .env` → `0`). **The file is now owned by root with mode 600** (the script recreated it); its owner and mode before the exercise are unknown, so they were left as they are. Please check it matches what deploys expect.
- Restored copy kept for inspection: Docker volume `docstore-restore-210036-data` (its container was removed by the script). Safe to delete once no longer needed.
- Temporary key copy `/tmp/key.txt` shredded. Logged out at the end.

---

## What was fixed (Shini, Dec 2)

| Stuck point | Fix |
| --- | --- |
| 1. Scripts need `sudo` | The runbook's new "Before you start" defines `db() { sudo env COMPOSE_FILE=… DOCSTORE_IMAGE=… "$@"; }` and runs every script through it, so `sudo` keeps the two settings |
| 2. Health check hung | It hung because, without `COMPOSE_FILE`, it built the API image from `compose.yaml`. On a release host the scripts now require `COMPOSE_FILE` and `DOCSTORE_IMAGE` and use the released image; the runbook says it takes up to about 30 s, and how to read the revision directly if not |
| 3. SSH dropped | "Before you start" says to connect with `-o ServerAliveInterval=30` |
| 4. Backups folder is root-only | The runbook shows the exact `sudo sh -c 'ls …'` and `sudo cat` commands |
| 5. Switch-over failed silently | Confirmed from the code: every script used the default `compose.yaml` project. **All scripts now refuse** when the running database's Compose file (read from the labels Docker records on the container) differs from theirs, before changing anything. **`promote_restore.sh`** stops the API and agent by container name, checks the database really stopped, shows errors instead of hiding them, starts the database again on the previous volume if the switch fails, and writes `.env` only after success, keeping its owner and mode |
| Sign-ins after a restore | Section 4.3 was out of date (it said sessions are not in the database). It now revokes all sessions and CLI credentials after a restore |

**Tested locally on a throwaway copy of the lab's setup** (database in `compose.data.yaml`, its own names and passwords, removed afterwards): back up 5 rows, write 3 more, restore.

- **Laya's case**, the switch-over without `COMPOSE_FILE`: refused with "the database runs from compose.data.yaml, but these commands would use compose.yaml"; the live database, the restored copy and `.env` were unchanged.
- **Correct switch-over**: `promote_ok`; the live database ran on the restored volume with the 5 snapshot rows, the old volume was kept, and `.env` was updated with its mode unchanged.
- **A broken restored copy**: `switch failed`; the database came back healthy on the previous volume, `.env` was unchanged, and the broken copy was kept.

**Review by Yashwanth (Dec 2), and the second round of fixes.** Seven safety gaps in the failure paths, all fixed: the database is started again if the restore target cannot be stopped; a failed rollback says `ROLLBACK FAILED` instead of claiming success; the restored volume must be the one mounted before `.env` changes or `promote_ok` is printed; a `DB_VOLUME_NAME` that differs from the volume the database runs on is refused before anything changes; a release host (it has `.release-state/`) needs `compose.data.yaml` and `DOCSTORE_IMAGE` even when the database container is missing; the runbook explains the outcomes, the rebaseline the release owner runs before the next deploy, and `.env` ownership. **Regression tests** (`tests/test_promote_restore.py`) run the real script against a fake `docker` for nine cases: success, failed promotion, failed rollback, wrong mount, an unstoppable restore target, the wrong Compose project, a release host without a database container, a missing `DOCSTORE_IMAGE`, and a stale `DB_VOLUME_NAME`. Against the first round's script six of them fail; all nine pass now.

**Still to do:** run the switch-over again on the lab with the fixed runbook (a teammate other than Shini), and record the full RTO. The lab still has the volume `docstore-restore-210036-data` from this run and the `.env` ownership noted above for Yashwanth to check.
