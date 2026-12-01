#!/bin/sh
# Prepare the database for one release, before deploying it. Run on the host
# from the application directory (a checkout of the release's commit that also
# holds .env and db.env):
#
#   scripts/release_data.sh <repository>@sha256:<digest>
#
# Starts PostgreSQL if needed, backs it up when the release brings a migration
# to a database that already has one, applies the migrations as the schema
# owner, and checks health. It uses the team's scripts/db/ tools unchanged.
# Nothing here ever downgrades or restores.
#
# Only additive migrations may be released this way: after a rollback the
# previous application runs against the newer schema.
set -eu
cd "$(cd "$(dirname "$0")/.." && pwd)"

image=${1:?usage: release_data.sh <repository>@sha256:<digest>}
case "$image" in
  *@sha256:*) ;;
  *) echo "error: give the image by digest" >&2; exit 2 ;;
esac

export COMPOSE_FILE=compose.data.yaml
export DOCSTORE_IMAGE="$image"
# On the VM, Docker needs sudo: run `sudo scripts/release_data.sh ...`.
if ! docker info > /dev/null 2>&1; then
  echo "error: this user cannot reach Docker; run the script with sudo" >&2
  exit 1
fi
docker image inspect "$image" > /dev/null 2>&1 || docker pull "$image"

scripts/db/start.sh

status=0
current=$(scripts/db/migrate.sh --check) || status=$?
echo "$current"
case "$status" in
  0) echo "schema is already current: no migration, no backup needed here" ;;
  3)
    case "$current" in
      *"current=none"*) echo "empty database: nothing to back up before the first migration" ;;
      *) scripts/db/backup.sh ;;
    esac
    scripts/db/migrate.sh
    ;;
  *) echo "error: could not read the schema revision" >&2; exit 1 ;;
esac

scripts/db/health.sh
echo "release_data_ok"
