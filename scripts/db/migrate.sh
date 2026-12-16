#!/bin/sh
# Apply database migrations once, as the schema owner role. Run before
# starting an API release that needs them; the API never migrates itself.
#   scripts/db/migrate.sh            upgrade to the latest revision
#   scripts/db/migrate.sh --check    only report current vs expected revision
# Take a backup first for any release with a new migration (scripts/db/backup.sh).
. "$(dirname "$0")/lib.sh"
require_db_env
wait_healthy "$(db_container)" 60

# The owner's URL goes to the container through the environment, never a
# command-line argument (which `ps` would show).
MIGRATION_DATABASE_URL="postgresql+psycopg://docstore_owner:$(db_env DOCSTORE_OWNER_PASSWORD)@db:5432/$(db_env DOCSTORE_DB)"
export MIGRATION_DATABASE_URL

run_alembic() { compose run --rm --no-deps -T -e MIGRATION_DATABASE_URL api alembic "$@"; }

expected=$(run_alembic heads 2>/dev/null | awk '{print $1}' | head -n1)
current=$(run_alembic current 2>/dev/null | awk '{print $1}' | head -n1)
say "schema current=${current:-none} expected=$expected"
if [ "${1:-}" = "--check" ]; then
  [ "$current" = "$expected" ] || exit 3
  exit 0
fi
run_alembic upgrade head
current=$(run_alembic current 2>/dev/null | awk '{print $1}' | head -n1)
[ "$current" = "$expected" ] || die "migration finished at $current, expected $expected"
say "migrate_ok revision=$current"
