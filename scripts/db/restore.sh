#!/bin/sh
# Restore a backup into a NEW disposable PostgreSQL container, on its own
# network, never the live database.
#   scripts/db/restore.sh <backup-id> <path-to-age-private-key>
# Prints the target name; check it with scripts/db/verify_restore.sh and
# remove it with scripts/db/cleanup_restore.sh.
. "$(dirname "$0")/lib.sh"
require_db_env
id=${1:?usage: restore.sh <backup-id> <private-key>}
identity=${2:?usage: restore.sh <backup-id> <private-key>}
[ -s "$identity" ] || die "private key $identity not found"
backup_dir=$(cd "${DB_BACKUP_DIR:-./backups}" && pwd)
[ -f "$backup_dir/$id.manifest.json" ] || die "backup $id not found in $backup_dir"

suffix=$(date -u +%H%M%S)
target="docstore-restore-$suffix"
net="$target-net"
docker network create --internal "$net" > /dev/null
docker volume create "$target-data" > /dev/null
image=$(compose config --images 2>/dev/null | grep '^postgres:' | head -n1)

say "restore_target_starting name=$target"
docker run -d --name "$target" --network "$net" --env-file "$DB_ENV_FILE" \
  --label docstore.restore=true --memory 192m \
  -v "$target-data:/var/lib/postgresql/data" \
  -v "$REPO_ROOT/infra/db/init:/docker-entrypoint-initdb.d:ro" \
  --health-cmd 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB" -c "SELECT 1" > /dev/null' --health-interval 2s \
  "$image" > /dev/null
wait_healthy "$target" 90

compose --profile tools build -q db-tools
start=$(date +%s)
docker run --rm --network "$net" --env-file "$DB_ENV_FILE" \
  -e RESTORE_PGHOST="$target" -e SOURCE_PGHOST=db \
  -v "$backup_dir:/backups:ro" -v "$(cd "$(dirname "$identity")" && pwd)/$(basename "$identity"):/run/restore/identity:ro" \
  --entrypoint sh document-storage-db-tools:17.12 \
  -c 'RESTORE_OWNER_PASSWORD="$DOCSTORE_OWNER_PASSWORD" exec /usr/local/bin/docstore-db/restore.sh "$0"' "$id"
say "restore_target=$target total_seconds=$(( $(date +%s) - start ))"
