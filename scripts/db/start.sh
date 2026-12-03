#!/bin/sh
# Start PostgreSQL (or leave it running) and wait until it is healthy.
#   scripts/db/start.sh
. "$(dirname "$0")/lib.sh"
require_db_env
require_configured_volume
compose up -d db
wait_healthy "$(db_container)" 120
say "db_ready container=$(db_container) volume=${DB_VOLUME_NAME:-docstore-pgdata}"
