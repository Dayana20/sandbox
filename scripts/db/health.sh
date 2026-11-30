#!/bin/sh
# Database readiness, beyond "the server answers":
#   1. PostgreSQL accepts connections
#   2. the API's role can log in and run a query
#   3. the schema is at the revision this code expects
#   4. the API's role is not a superuser and cannot create tables
# Exit 0 only if all pass.
#   scripts/db/health.sh
. "$(dirname "$0")/lib.sh"
require_db_env
c=$(db_container)
status=0
check() { if [ "$2" = "ok" ]; then say "ok   $1"; else say "FAIL $1 ($2)"; status=1; fi; }

if docker exec "$c" pg_isready -q -U docstore_owner -d "$(db_env DOCSTORE_DB)"; then check server ok; else check server not_ready; fi

# Run as the app role inside the db container; the password stays in its env.
as_app() { docker exec "$c" sh -c 'PGPASSWORD="$DOCSTORE_APP_PASSWORD" psql -XAtq -h 127.0.0.1 -U docstore_app -d "$DOCSTORE_DB" -c "$0"' "$1"; }
if [ "$(as_app 'SELECT 1' 2>/dev/null)" = "1" ]; then check app_role_login ok; else check app_role_login failed; fi

expected=$(compose run --rm --no-deps -T api alembic heads 2>/dev/null | awk '{print $1}' | head -n1)
current=$(as_app 'SELECT version_num FROM alembic_version' 2>/dev/null || true)
if [ -n "$expected" ] && [ "$current" = "$expected" ]; then check "schema_revision $current" ok; else check schema_revision "current=${current:-none} expected=${expected:-unknown}"; fi

privs=$(as_app "SELECT rolsuper::text || has_schema_privilege('public','CREATE')::text FROM pg_roles WHERE rolname = current_user" 2>/dev/null || true)
if [ "$privs" = "falsefalse" ]; then check app_role_least_privilege ok; else check app_role_least_privilege "$privs"; fi

# The agent role reaches only agent_runs (migration 0003), never workflow data.
as_agent() { docker exec "$c" sh -c 'PGPASSWORD="$DOCSTORE_AGENT_PASSWORD" psql -XAtq -h 127.0.0.1 -U docstore_agent -d "$DOCSTORE_DB" -c "$0"' "$1"; }
if [ "$(as_agent "SELECT has_table_privilege('agent_runs','SELECT')::text || has_table_privilege('proposals','SELECT')::text" 2>/dev/null)" = "truefalse" ]; then
  check agent_role_only_agent_runs ok
else
  check agent_role_only_agent_runs "cannot read agent_runs, or can read proposals"
fi

exit $status
