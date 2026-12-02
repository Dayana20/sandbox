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
