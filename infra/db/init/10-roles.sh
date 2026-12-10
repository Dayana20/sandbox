#!/bin/sh
# Runs once, when the PostgreSQL volume is first initialised (and in every
# disposable restore target). Creates the three application roles:
#
#   docstore_owner  owns the schema; used by migrations and backups only
#   docstore_app    the running API; can read and write rows, nothing else
#   docstore_agent  the agent service; only its own agent_runs table
#                   (granted by migration 0004, once the table exists)
#
# None is a superuser or can create roles or databases. The bootstrap
# superuser (POSTGRES_USER) is used only here and for emergencies.
# Passwords come from the container environment (db.env), never from git.
set -eu

: "${DOCSTORE_DB:?DOCSTORE_DB is required}"
: "${DOCSTORE_OWNER_PASSWORD:?DOCSTORE_OWNER_PASSWORD is required}"
: "${DOCSTORE_APP_PASSWORD:?DOCSTORE_APP_PASSWORD is required}"
: "${DOCSTORE_AGENT_PASSWORD:?DOCSTORE_AGENT_PASSWORD is required}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v db="$DOCSTORE_DB" \
  -v owner_pw="$DOCSTORE_OWNER_PASSWORD" \
  -v app_pw="$DOCSTORE_APP_PASSWORD" \
  -v agent_pw="$DOCSTORE_AGENT_PASSWORD" <<'SQL'
CREATE ROLE docstore_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'owner_pw';
CREATE ROLE docstore_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'app_pw'
  CONNECTION LIMIT 15;
CREATE ROLE docstore_agent LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'agent_pw'
  CONNECTION LIMIT 8;
CREATE DATABASE :"db" OWNER docstore_owner;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO docstore_app, docstore_agent;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$DOCSTORE_DB" <<'SQL'
-- Only the owner may create objects; the app role only reads and writes rows.
ALTER SCHEMA public OWNER TO docstore_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO docstore_app, docstore_agent;
-- Tables the owner creates later (migrations) are usable by the app role.
-- No DELETE: the API never deletes rows, so the role cannot either.
ALTER DEFAULT PRIVILEGES FOR ROLE docstore_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE ON TABLES TO docstore_app;
ALTER DEFAULT PRIVILEGES FOR ROLE docstore_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO docstore_app;
SQL
