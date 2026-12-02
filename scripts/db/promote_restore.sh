#!/bin/sh
# Make a verified restore the live database WITHOUT deleting anything:
# the db service is pointed at the restored volume, and the old volume is
# kept untouched for inspection or rollback.
#   scripts/db/promote_restore.sh <restore-target>
#
# Every step is checked, and nothing is recorded until the switch worked:
#   0. refuse, changing nothing, unless the configured DB_VOLUME_NAME is the
#      volume the database actually runs on;
#   1. stop the API and the agent (by container name: on a release host they
#      run in another Compose project than the database) and the database,
#      and confirm the database really stopped;
#   2. stop the restore target (its volume is about to become the live one);
#   3. start the database on the restored volume, wait until it is healthy,
#      and confirm that volume is the one mounted;
#   4. only then record DB_VOLUME_NAME=<target>-data in .env (owner and mode
#      kept), so later `docker compose` commands and deploys keep using it,
#      and remove the stopped restore target container (its volume stays).
# If steps 2 or 3 fail, the database is started again on the previous volume
# and checked; the message says whether that rollback worked. The API and
# agent always stay stopped: reconcile (runbook section 4), then start them.
# On a release host, the release owner must rebaseline before the next deploy
# (runbook section 3, step 6).
. "$(dirname "$0")/lib.sh"
require_db_env
target=${1:?usage: promote_restore.sh <restore-target>}
case "$target" in docstore-restore-[0-9]*) ;; *) die "not a restore target: $target" ;; esac
[ "$(docker inspect --format '{{index .Config.Labels "docstore.restore"}}' "$target" 2>/dev/null)" = "true" ] \
  || die "$target is not a labelled restore target"
volume="$target-data"
docker volume inspect "$volume" > /dev/null 2>&1 || die "volume $volume not found"
env_file=${PROMOTE_ENV_FILE:-.env}
health_timeout=${PROMOTE_HEALTH_TIMEOUT:-90}
db=$(db_container)
api=${API_CONTAINER_NAME:-document-storage-api}
agent=${AGENT_CONTAINER_NAME:-document-storage-agent}

mounted_volume() {
  docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' \
    "$1" 2>/dev/null || true
}
active=$(mounted_volume "$db")
[ -n "$active" ] || die "cannot tell which volume $db runs on (is it running?); nothing was changed"
configured=${DB_VOLUME_NAME:-$(sed -n 's/^DB_VOLUME_NAME=//p' "$env_file" 2>/dev/null | tail -n1)}
configured=${configured:-docstore-pgdata}
[ "$configured" = "$active" ] \
  || die "DB_VOLUME_NAME is $configured (shell or $env_file) but $db runs on $active; make them agree first (unset it in your shell, or fix $env_file). Nothing was changed"
[ "$active" != "$volume" ] || die "$db already runs on $volume"
log=$(mktemp)
trap 'rm -f "$log"' EXIT
services_note="The API and agent are stopped: start them with 'sudo docker start $api $agent' when it is safe"

# Start the database again on the volume it ran on, and report exactly what happened.
rollback() {
  say "switch failed ($1): starting the database again on $active" >&2
  if DB_VOLUME_NAME=$active compose up -d db > "$log" 2>&1 \
    && (wait_healthy "$db" "$health_timeout") > /dev/null 2>&1 \
    && [ "$(mounted_volume "$db")" = "$active" ]; then
    die "switch failed ($1). The database is back on $active and healthy. .env was not changed; $volume and the stopped $target are kept. $services_note"
  fi
  cat "$log" >&2
  die "ROLLBACK FAILED ($1): the database is NOT running on $active. Nothing was deleted: $active, $volume and $target are kept, and .env was not changed. Follow section 2 of docs/runbooks/DATABASE-RECOVERY.md and escalate (section 5)"
}

say "stopping the API and agent, then the database (previous volume $active is kept)"
for service in "$api" "$agent"; do
  if docker inspect "$service" > /dev/null 2>&1; then
    docker stop "$service" > /dev/null || die "could not stop $service; the database was not touched"
  fi
done
compose stop db > "$log" 2>&1 || { cat "$log" >&2; die "could not stop the database; it was not changed. $services_note"; }
[ "$(docker inspect --format '{{.State.Running}}' "$db" 2>/dev/null)" != "true" ] \
  || die "$db is still running after the stop (is COMPOSE_FILE the database's file?); it was not changed. $services_note"

say "starting the database on $volume"
docker stop "$target" > "$log" 2>&1 || { cat "$log" >&2; rollback "could not stop $target"; }
if ! DB_VOLUME_NAME=$volume compose up -d db > "$log" 2>&1; then
  cat "$log" >&2
  rollback "the database did not start on $volume"
fi
(wait_healthy "$db" "$health_timeout") > /dev/null 2>&1 || rollback "the database on $volume did not become healthy"
[ "$(mounted_volume "$db")" = "$volume" ] || rollback "the running database does not have $volume mounted"

# Record the switch where Compose reads it, replacing an earlier line. Write
# into the existing file so its owner and mode stay as they were; a new file
# belongs to the user who ran sudo, not root.
if [ ! -e "$env_file" ]; then
  : > "$env_file"
  chmod 600 "$env_file"
  if [ -n "${SUDO_UID:-}" ]; then chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$env_file"; fi
fi
grep -v '^DB_VOLUME_NAME=' "$env_file" > "$log" || true
printf 'DB_VOLUME_NAME=%s\n' "$volume" >> "$log"
cat "$log" > "$env_file"
docker rm "$target" > /dev/null 2>&1 || say "note: could not remove the stopped $target container (its volume is live now); remove it later"
docker network rm "$target-net" > /dev/null 2>&1 || true
say "promote_ok live_volume=$volume previous_volume=$active (API and agent still stopped: reconcile, then start them; on a release host, rebaseline before the next deploy)"
