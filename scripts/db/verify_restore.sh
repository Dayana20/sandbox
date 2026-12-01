#!/bin/sh
# Check a restored database against the expected state recorded from the
# source (python -m app.db.recovery snapshot), through the real API code.
#   scripts/db/verify_restore.sh <restore-target> <expected.json>
. "$(dirname "$0")/lib.sh"
require_db_env
target=${1:?usage: verify_restore.sh <target> <expected.json>}
expected=${2:?usage: verify_restore.sh <target> <expected.json>}
case "$target" in docstore-restore-*) ;; *) die "not a restore target: $target" ;; esac
DATABASE_URL="postgresql+psycopg://docstore_app:$(db_env DOCSTORE_APP_PASSWORD)@$target:5432/$(db_env DOCSTORE_DB)"
export DATABASE_URL
compose build -q api
docker run --rm --network "$target-net" -e DATABASE_URL \
  -v "$(cd "$(dirname "$expected")" && pwd)/$(basename "$expected"):/tmp/expected.json:ro" \
  --entrypoint python "$(compose config --images | grep api | head -n1)" -m app.db.recovery verify --expect /tmp/expected.json
