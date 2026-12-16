#!/bin/sh
# Backup failure behaviour on a disposable database (Phase 3 BK-02, BK-03):
#   - an overlapping run is refused and the lock is left for its owner
#   - retention keeps the newest N and never prunes on a failed run
#   - no encryption recipients: refused, nothing written
#   - database down: non-zero exit, no new or partial backup
# Prints one line per check; exit 0 only if all pass.
#   scripts/db/test_backup_failures.sh
. "$(dirname "$0")/lib.sh"

export COMPOSE_PROJECT_NAME=docstore-backup-test
export DB_CONTAINER_NAME=docstore-backup-test-db
export DB_VOLUME_NAME=docstore-backup-test-pgdata
docker volume inspect "$DB_VOLUME_NAME" > /dev/null 2>&1 && die "$DB_VOLUME_NAME exists; remove it first"
WORK=$(mktemp -d)
export DB_ENV_FILE=$WORK/db.env DB_BACKUP_DIR=$WORK/backups DB_BACKUP_RECIPIENTS=$WORK/recipients.txt
mkdir -p "$DB_BACKUP_DIR"
trap 'compose down --volumes --remove-orphans > /dev/null 2>&1; rm -rf "${WORK:?}"' EXIT INT TERM
pw() { head -c 18 /dev/urandom | base64 | tr -d '/+='; }
printf 'POSTGRES_USER=postgres\nPOSTGRES_PASSWORD=%s\nDOCSTORE_DB=docstore\nDOCSTORE_OWNER_PASSWORD=%s\nDOCSTORE_APP_PASSWORD=%s\nDOCSTORE_AGENT_PASSWORD=%s\n' "$(pw)" "$(pw)" "$(pw)" "$(pw)" > "$DB_ENV_FILE"

# The checks below expect failures, so a failing command must not end the script.
set +e
status=0
check() { if [ "$2" = true ]; then say "ok   $1"; else say "FAIL $1"; status=1; fi; }
count() { ls -1 "$DB_BACKUP_DIR" | grep -c '\.manifest\.json$' || true; }

scripts/db/start.sh > /dev/null
scripts/db/migrate.sh > /dev/null 2>&1
compose --profile tools build -q db-tools
docker run --rm --entrypoint age-keygen document-storage-db-tools:17.12 2>/dev/null | grep '^# public key:' | sed 's/^# public key: //' > "$DB_BACKUP_RECIPIENTS"

# Retention: four runs with RETENTION=2 leave the newest two.
for _ in 1 2 3 4; do DB_BACKUP_RETENTION_COUNT=2 scripts/db/backup.sh > /dev/null 2>&1; sleep 1; done
newest=$(ls -1 "$DB_BACKUP_DIR" | grep '\.manifest\.json$' | sort | tail -n1)
check "retention keeps the newest 2 of 4 ($(count) kept)" "$( [ "$(count)" = 2 ] && echo true || echo false)"
check "every kept manifest has its artifact" "$(for m in "$DB_BACKUP_DIR"/*.manifest.json; do [ -f "${m%.manifest.json}.dump.age" ] || echo missing; done | grep -q missing && echo false || echo true)"

# Overlap: a held lock refuses the run (exit 75) and keeps the lock.
mkdir "$DB_BACKUP_DIR/.lock"
DB_BACKUP_RETENTION_COUNT=1 scripts/db/backup.sh > /dev/null 2>&1; code=$?
check "overlapping run refused with exit 75 (got $code)" "$( [ "$code" = 75 ] && echo true || echo false)"
check "overlapping run left the other run's lock" "$( [ -d "$DB_BACKUP_DIR/.lock" ] && echo true || echo false)"
check "overlapping run pruned nothing" "$( [ "$(count)" = 2 ] && echo true || echo false)"
rmdir "$DB_BACKUP_DIR/.lock"

# No recipients: refused before any dump.
mv "$DB_BACKUP_RECIPIENTS" "$WORK/recipients.bak"; : > "$DB_BACKUP_RECIPIENTS"
scripts/db/backup.sh > /dev/null 2>&1; code=$?
check "no encryption recipients refused (exit $code)" "$( [ "$code" != 0 ] && [ "$(count)" = 2 ] && echo true || echo false)"
mv "$WORK/recipients.bak" "$DB_BACKUP_RECIPIENTS"

# Database down: non-zero, nothing new, no staging left behind.
compose stop db > /dev/null 2>&1
DB_BACKUP_RETENTION_COUNT=1 scripts/db/backup.sh > /dev/null 2>&1; code=$?
check "database down fails (exit $code)" "$( [ "$code" != 0 ] && echo true || echo false)"
check "database down kept both previous backups and the newest" "$( [ "$(count)" = 2 ] && [ -f "$DB_BACKUP_DIR/$newest" ] && echo true || echo false)"
check "no staging or plaintext dump left" "$( ls -a "$DB_BACKUP_DIR" | grep -q -E '^\.staging|\.dump$' && echo false || echo true)"
check "backup files are private (mode 600)" "$( stat -c %a "$DB_BACKUP_DIR"/*.age 2>/dev/null | sort -u | grep -qv '^600$' && echo false || echo true)"

exit $status
