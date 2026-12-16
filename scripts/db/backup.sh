#!/bin/sh
# Encrypted, checksummed backup into DB_BACKUP_DIR (default ./backups).
#   scripts/db/backup.sh
# Exit 0 only when the backup and its manifest are complete; otherwise the
# previous backups are untouched. Copy the new <id>.dump.age and
# <id>.manifest.json off the server afterwards (docs/HW3-M2-DATABASE.md).
. "$(dirname "$0")/lib.sh"
require_db_env
recipients=${DB_BACKUP_RECIPIENTS:-infra/db/backup-recipients.txt}
[ -s "$recipients" ] || die "$recipients is missing; run scripts/db/init_backup_keys.sh first"
backup_dir=${DB_BACKUP_DIR:-./backups}
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
APP_COMMIT=${APP_COMMIT:-$(git rev-parse --short HEAD 2>/dev/null || echo unknown)}
export APP_COMMIT
compose --profile tools run --rm --no-deps -T db-tools /usr/local/bin/docstore-db/backup.sh
