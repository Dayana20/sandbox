#!/bin/sh
# Restore one encrypted backup into an EMPTY, separate database. Runs inside
# the db-tools container (scripts/db/restore.sh starts it).
#
#   restore.sh <backup-id>
#
# Needs:
#   /backups/<id>.dump.age and <id>.manifest.json
#   /run/restore/identity        the age private key (kept off the server)
#   RESTORE_PGHOST               the disposable target, never the live db
#   SOURCE_PGHOST                the live database host, to refuse it
# The target database must already exist with the docstore roles
# (infra/db/init/10-roles.sh) and contain no tables.
set -eu
umask 077

ID=${1:?usage: restore.sh <backup-id>}
BACKUP_DIR=/backups
IDENTITY=/run/restore/identity
WORK=$(mktemp -d)
trap 'rm -rf "${WORK:?}"' EXIT INT TERM

fail() { echo "restore_refused reason=$1" >&2; exit "${2:-1}"; }

case "$ID" in
  docstore-[0-9]*) ;;
  *) fail invalid_backup_id ;;
esac
ARTIFACT=$BACKUP_DIR/$ID.dump.age
MANIFEST=$BACKUP_DIR/$ID.manifest.json
[ -f "$ARTIFACT" ] && [ -f "$MANIFEST" ] || fail backup_not_found
[ -s "$IDENTITY" ] || fail no_decryption_identity

field() { sed -n "s/.*\"$1\": \"\{0,1\}\([^\",]*\)\"\{0,1\},\{0,1\}$/\1/p" "$MANIFEST" | head -n1; }
[ "$(field status)" = "success" ] || fail manifest_not_successful

TARGET=${RESTORE_PGHOST:?RESTORE_PGHOST is required}
SOURCE=${SOURCE_PGHOST:-db}
[ "$TARGET" != "$SOURCE" ] || fail target_is_the_source_database
case "$TARGET" in
  docstore-restore-*) ;;
  *) fail target_must_be_a_disposable_docstore-restore_host ;;
esac

# Check the artifact before anything touches the target.
[ "$(sha256sum "$ARTIFACT" | awk '{print $1}')" = "$(field artifact_sha256)" ] || fail artifact_checksum_mismatch
age --decrypt --identity "$IDENTITY" --output "$WORK/backup.dump" "$ARTIFACT" 2>/dev/null || fail decryption_failed
[ "$(sha256sum "$WORK/backup.dump" | awk '{print $1}')" = "$(field plaintext_sha256)" ] || fail plaintext_checksum_mismatch
pg_restore --list "$WORK/backup.dump" > /dev/null || fail archive_unreadable

export PGHOST=$TARGET PGPORT=${RESTORE_PGPORT:-5432} PGUSER=docstore_owner
export PGDATABASE=${DOCSTORE_DB:?DOCSTORE_DB is required}
export PGPASSWORD=${RESTORE_OWNER_PASSWORD:?RESTORE_OWNER_PASSWORD is required}
export PGCONNECT_TIMEOUT=10
pg_isready -q || fail target_not_ready

EXISTING=$(psql -XAtq -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") || fail target_unreachable
[ "$EXISTING" = "0" ] || fail target_not_empty_${EXISTING}_tables

TARGET_MAJOR=$(psql -XAtq -c "SHOW server_version" | cut -d. -f1)
SOURCE_MAJOR=$(field postgres_server_version | cut -d. -f1)
[ "$TARGET_MAJOR" -ge "$SOURCE_MAJOR" ] || fail target_postgres_older_than_backup

STARTED=$(date +%s)
# One transaction: a restore error leaves the target as empty as before.
pg_restore --exit-on-error --single-transaction --no-password \
  --dbname "$PGDATABASE" "$WORK/backup.dump" || fail pg_restore_error
SECONDS_TAKEN=$(( $(date +%s) - STARTED ))

SCHEMA=$(psql -XAtq -c "SELECT version_num FROM alembic_version")
[ "$SCHEMA" = "$(field schema_revision)" ] || fail restored_schema_revision_mismatch

echo "restore_ok id=$ID target=$TARGET schema=$SCHEMA restore_seconds=$SECONDS_TAKEN snapshot=$(field snapshot_started_at_utc)"
