#!/bin/sh
# Make a verified restore the live database WITHOUT deleting anything:
# the db service is pointed at the restored volume, and the old volume is
# kept untouched for inspection or rollback.
#   scripts/db/promote_restore.sh <restore-target>
# Afterwards `.env` contains DB_VOLUME_NAME=<target>-data, which every later
# `docker compose` command (including deploys) picks up. To roll back,
# change that line back and restart db.
. "$(dirname "$0")/lib.sh"
require_db_env
target=${1:?usage: promote_restore.sh <restore-target>}
case "$target" in docstore-restore-[0-9]*) ;; *) die "not a restore target: $target" ;; esac
[ "$(docker inspect --format '{{index .Config.Labels "docstore.restore"}}' "$target" 2>/dev/null)" = "true" ] \
  || die "$target is not a labelled restore target"
volume="$target-data"
docker volume inspect "$volume" > /dev/null || die "volume $volume not found"
env_file=${PROMOTE_ENV_FILE:-.env}

previous=${DB_VOLUME_NAME:-docstore-pgdata}
say "stopping api and db (previous volume $previous is kept)"
compose stop api db > /dev/null 2>&1 || true
docker rm -f "$target" > /dev/null
docker network rm "$target-net" > /dev/null 2>&1 || true

# Record the switch where Compose reads it, replacing an earlier line.
touch "$env_file"
grep -v '^DB_VOLUME_NAME=' "$env_file" > "$env_file.promote" || true
printf 'DB_VOLUME_NAME=%s\n' "$volume" >> "$env_file.promote"
chmod 600 "$env_file.promote"
mv "$env_file.promote" "$env_file"

DB_VOLUME_NAME=$volume compose up -d db > /dev/null 2>&1
wait_healthy "$(db_container)" 90
say "promote_ok live_volume=$volume previous_volume=$previous (api still stopped: reconcile, then start it)"
