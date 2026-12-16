#!/bin/sh
# Encrypted logical backup of the docstore database. Runs inside the
# db-tools container (scripts/db/backup.sh starts it).
#
# Output in /backups, only after every check passed:
#   <id>.dump.age          pg_dump custom format, encrypted to the age recipients
#   <id>.manifest.json     non-secret facts about the backup, including checksums
#
# Exit status: 0 = verified backup stored; non-zero = no new backup (the
# previous backups are untouched). Nothing secret is printed.
set -eu
umask 077

BACKUP_DIR=/backups
RECIPIENTS=/run/backup/recipients
RETAIN=${DB_BACKUP_RETENTION_COUNT:-7}
MIN_FREE_MB=${DB_BACKUP_MIN_FREE_MB:-200}
ENVIRONMENT=${DB_BACKUP_ENVIRONMENT:-local}
APP_COMMIT=${APP_COMMIT:-unknown}

export PGHOST=${PGHOST:-db} PGPORT=${PGPORT:-5432} PGUSER=docstore_owner
export PGDATABASE=${DOCSTORE_DB:?DOCSTORE_DB is required}
export PGPASSWORD=${DOCSTORE_OWNER_PASSWORD:?DOCSTORE_OWNER_PASSWORD is required}
export PGCONNECT_TIMEOUT=10

fail() { echo "backup_failed reason=$1" >&2; exit "${2:-1}"; }

[ -d "$BACKUP_DIR" ] && [ -w "$BACKUP_DIR" ] || fail backup_dir_not_writable
[ -s "$RECIPIENTS" ] || fail no_encryption_recipients

# One backup at a time. mkdir is atomic; the lock records who holds it.
LOCK=$BACKUP_DIR/.lock
mkdir "$LOCK" 2>/dev/null || fail another_backup_running 75
STAGING=$BACKUP_DIR/.staging-$$
cleanup() { rm -rf "${STAGING:?}" "${LOCK:?}"; }
trap cleanup EXIT INT TERM
date -u +%Y-%m-%dT%H:%M:%SZ > "$LOCK/started"

pg_isready -q || fail database_not_ready
FREE_MB=$(df -Pm "$BACKUP_DIR" | awk 'NR==2 {print $4}')
[ "$FREE_MB" -ge "$MIN_FREE_MB" ] || fail insufficient_space_${FREE_MB}MB

SCHEMA=$(psql -XAtq -c "SELECT version_num FROM alembic_version" 2>/dev/null) || fail schema_revision_unreadable
SERVER=$(psql -XAtq -c "SHOW server_version")
TOOL=$(pg_dump --version | awk '{print $3}')

mkdir "$STAGING"
ID="docstore-$(date -u +%Y%m%dT%H%M%SZ)-$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')"
STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# The dump is one consistent snapshot taken at its start (STARTED).
pg_dump --format=custom --compress=6 --no-password --file="$STAGING/$ID.dump" \
  || fail pg_dump_error
pg_restore --list "$STAGING/$ID.dump" > /dev/null || fail archive_unreadable
TABLES=$(pg_restore --list "$STAGING/$ID.dump" | grep -c ' TABLE DATA ' || true)
[ "$TABLES" -gt 0 ] || fail archive_has_no_table_data

PLAIN_SHA=$(sha256sum "$STAGING/$ID.dump" | awk '{print $1}')
age --encrypt --recipients-file "$RECIPIENTS" --output "$STAGING/$ID.dump.age" "$STAGING/$ID.dump" \
  || fail encryption_error
rm -f "$STAGING/$ID.dump"
ARTIFACT_SHA=$(sha256sum "$STAGING/$ID.dump.age" | awk '{print $1}')
SIZE=$(stat -c %s "$STAGING/$ID.dump.age")
RECIPIENT_ID=$(grep -v '^#' "$RECIPIENTS" | head -n1 | cut -c1-16)
COMPLETED=$(date -u +%Y-%m-%dT%H:%M:%SZ)

cat > "$STAGING/$ID.manifest.json" <<EOF
{
  "backup_id": "$ID",
  "status": "success",
  "environment": "$ENVIRONMENT",
  "app_commit": "$APP_COMMIT",
  "schema_revision": "$SCHEMA",
  "postgres_server_version": "$SERVER",
  "pg_dump_version": "$TOOL",
  "format": "pg_dump custom, compress 6",
  "snapshot_started_at_utc": "$STARTED",
  "completed_at_utc": "$COMPLETED",
  "tables_with_data": $TABLES,
  "encryption": "age X25519",
  "recipient_prefix": "$RECIPIENT_ID",
  "plaintext_sha256": "$PLAIN_SHA",
  "artifact_sha256": "$ARTIFACT_SHA",
  "artifact_size_bytes": $SIZE
}
EOF

# Publish: the artifact first, the manifest last, so a manifest only ever
# exists next to a complete artifact.
mv "$STAGING/$ID.dump.age" "$BACKUP_DIR/$ID.dump.age"
mv "$STAGING/$ID.manifest.json" "$BACKUP_DIR/$ID.manifest.json"

# Retention: only this tool's verified backups, newest RETAIN kept, and
# never the backup just written.
ls -1 "$BACKUP_DIR" | grep -E '^docstore-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.manifest\.json$' | sort -r \
  | tail -n +"$((RETAIN + 1))" | while read -r old; do
    old_id=${old%.manifest.json}
    [ "$old_id" = "$ID" ] && continue
    rm -f "$BACKUP_DIR/$old_id.dump.age" "$BACKUP_DIR/$old"
    echo "backup_pruned id=$old_id"
  done

echo "backup_ok id=$ID schema=$SCHEMA size_bytes=$SIZE artifact_sha256=$ARTIFACT_SHA snapshot=$STARTED"
