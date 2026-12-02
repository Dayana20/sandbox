#!/bin/sh
# Make a verified restore the live database WITHOUT deleting anything:
# the db service is pointed at the restored volume, and the old volume is
# kept untouched for inspection or rollback.
#   scripts/db/promote_restore.sh <restore-target>
#
# Every step is checked, and nothing is recorded until the switch worked:
#   1. stop the API and the agent (by container name: on a release host they
#      run in another Compose project than the database) and the database,
#      and confirm the database really stopped;
#   2. stop the restore target (its volume is about to become the live one);
#   3. start the database on the restored volume and wait until it is healthy;
#      if that fails, start it again on the previous volume and stop;
#   4. only then record DB_VOLUME_NAME=<target>-data in .env (owner and mode
#      kept), so later `docker compose` commands and deploys keep using it,
#      and remove the stopped restore target container (its volume stays).
# The API and agent stay stopped: reconcile (runbook section 4), then start them.
. "$(dirname "$0")/lib.sh"
require_db_env
target=${1:?usage: promote_restore.sh <restore-target>}
case "$target" in docstore-restore-[0-9]*) ;; *) die "not a restore target: $target" ;; esac
[ "$(docker inspect --format '{{index .Config.Labels "docstore.restore"}}' "$target" 2>/dev/null)" = "true" ] \
  || die "$target is not a labelled restore target"
volume="$target-data"
docker volume inspect "$volume" > /dev/null || die "volume $volume not found"
env_file=${PROMOTE_ENV_FILE:-.env}
db=$(db_container)
previous=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$db" 2>/dev/null || true)
previous=${previous:-${DB_VOLUME_NAME:-docstore-pgdata}}
[ "$previous" != "$volume" ] || die "$db already runs on $volume"
log=$(mktemp)
trap 'rm -f "$log"' EXIT

say "stopping the API and agent, then the database (previous volume $previous is kept)"
for service in "${API_CONTAINER_NAME:-document-storage-api}" "${AGENT_CONTAINER_NAME:-document-storage-agent}"; do
  if docker inspect "$service" > /dev/null 2>&1; then docker stop "$service" > /dev/null || die "could not stop $service"; fi
done
compose stop db > "$log" 2>&1 || { cat "$log" >&2; die "could not stop the database; nothing was changed"; }
[ "$(docker inspect --format '{{.State.Running}}' "$db" 2>/dev/null)" != "true" ] \
  || die "$db is still running after the stop; nothing was changed (is COMPOSE_FILE the database's file?)"

say "starting the database on $volume"
docker stop "$target" > /dev/null
if ! DB_VOLUME_NAME=$volume compose up -d db > "$log" 2>&1 \
  || ! (wait_healthy "$db" 90); then
  cat "$log" >&2
  say "switch failed: starting the database again on $previous" >&2
  DB_VOLUME_NAME=$previous compose up -d db > "$log" 2>&1 || cat "$log" >&2
  (wait_healthy "$db" 90) || true
  die "the database is back on $previous (check: scripts/db/health.sh); $volume and the stopped $target are kept; .env was not changed"
fi

# Record the switch where Compose reads it, replacing an earlier line. Write
# into the existing file so its owner and mode stay as they were.
touch "$env_file"
grep -v '^DB_VOLUME_NAME=' "$env_file" > "$log" || true
printf 'DB_VOLUME_NAME=%s\n' "$volume" >> "$log"
cat "$log" > "$env_file"
docker rm "$target" > /dev/null
docker network rm "$target-net" > /dev/null 2>&1 || true
say "promote_ok live_volume=$volume previous_volume=$previous (API and agent still stopped: reconcile, then start them)"
