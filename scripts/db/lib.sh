# Shared helpers for scripts/db/*.sh. Sourced, not run.
# Every script runs from the repository root and uses the Compose file there.

set -eu
REPO_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$REPO_ROOT"

DB_ENV_FILE=${DB_ENV_FILE:-db.env}
export DB_ENV_FILE

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

compose() { docker compose "$@"; }

# The API image used for one-off checks. On a release host (compose.data.yaml)
# that is the released image, DOCSTORE_IMAGE: the api service there has no
# build and is hidden behind a profile, so it cannot be looked up by name.
# Locally (compose.yaml) it is built from this checkout.
api_image() {
  if [ -n "${DOCSTORE_IMAGE:-}" ]; then printf '%s' "$DOCSTORE_IMAGE"; return; fi
  compose build -q api
  compose config --images | grep api | head -n1
}

require_db_env() {
  # Compose reads the API's .env for every command, even database-only ones.
  [ -f .env ] || die ".env is missing (cp .env.example .env); compose needs it even for database jobs"
  [ -f "$DB_ENV_FILE" ] || die "$DB_ENV_FILE is missing (copy db.env.example and set the passwords)"
  if grep -q 'change-me' "$DB_ENV_FILE"; then die "$DB_ENV_FILE still has placeholder passwords"; fi
  require_same_compose_files
}

# The Compose file the running database was started from, as Docker recorded it
# on the container ("" when there is no such container yet, e.g. a first start).
running_compose_file() {
  files=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' \
    "$(db_container)" 2>/dev/null || true)
  [ -n "$files" ] && basename "${files%%,*}"
  return 0
}

# Refuse to run against a different Compose project than the live database's.
# On a release host the database runs from compose.data.yaml; without
# COMPOSE_FILE these scripts would address compose.yaml, miss the running
# containers, and (for a switch-over) fail on their names. Found in the
# independent recovery exercise on Dec 2.
require_same_compose_files() {
  running=$(running_compose_file)
  # A release host (the release tool keeps .release-state/ here) always runs the
  # database from compose.data.yaml, even when its container does not exist now.
  if [ -z "$running" ] && [ -d .release-state ]; then running=compose.data.yaml; fi
  [ -n "$running" ] || return 0
  ours=$(basename "${COMPOSE_FILE:-compose.yaml}")
  ours=${ours%%:*}
  [ "$running" = "$ours" ] \
    || die "the database runs from $running, but these commands would use $ours. Set COMPOSE_FILE=$running and run again (docs/runbooks/DATABASE-RECOVERY.md, 'Before you start')"
  if [ "$running" = compose.data.yaml ] && [ -z "${DOCSTORE_IMAGE:-}" ]; then
    die "on a release host, set DOCSTORE_IMAGE to the running release (image_reference in .release-state/known-good.json), so checks use that image instead of building one (docs/runbooks/DATABASE-RECOVERY.md, 'Before you start')"
  fi
}

# Read one value from db.env without printing it or putting it on a command line.
db_env() { sed -n "s/^$1=//p" "$DB_ENV_FILE" | tail -n1; }

wait_healthy() {
  container=$1
  timeout=${2:-90}
  elapsed=0
  while [ "$elapsed" -lt "$timeout" ]; do
    state=$(docker inspect --format '{{.State.Health.Status}}' "$container" 2>/dev/null || echo missing)
    [ "$state" = "healthy" ] && return 0
    sleep 2
    elapsed=$((elapsed + 2))
  done
  die "$container not healthy after ${timeout}s (last state: $state)"
}

db_container() { printf '%s' "${DB_CONTAINER_NAME:-document-storage-db}"; }

# The volume a container has mounted as PostgreSQL's data ("" if none or no container).
mounted_volume() {
  docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' \
    "$1" 2>/dev/null || true
}

# The volume Compose would use: DB_VOLUME_NAME from the shell, else from .env, else the default.
configured_volume() {
  configured=${DB_VOLUME_NAME:-$(sed -n 's/^DB_VOLUME_NAME=//p' "${PROMOTE_ENV_FILE:-.env}" 2>/dev/null | tail -n1)}
  printf '%s' "${configured:-docstore-pgdata}"
}

# Refuse when the configuration names another volume than the existing database
# container uses: `compose up` would silently switch the live data to it. Only a
# switch-over (promote_restore.sh) changes the volume, and it records the change.
require_configured_volume() {
  active=$(mounted_volume "$(db_container)")
  [ -n "$active" ] || return 0  # no database container yet: a first start
  configured=$(configured_volume)
  [ "$configured" = "$active" ] \
    || die "DB_VOLUME_NAME is $configured (shell or .env) but $(db_container) runs on $active; make them agree first (unset it in your shell, or fix .env). Nothing was changed"
}
