"""API role: DELETE on provider_oauth_transactions only

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-02 10:00:00.000000

docstore_app (the running API) gets SELECT, INSERT and UPDATE on every table
by default and no DELETE (infra/db/init/10-roles.sh). Reconnecting or
disconnecting a provider clears that user's pending OAuth transactions
(app/auth/database_connection_store.py), so the role needs DELETE on that one
table. Nothing else is deleted by the API, so no other table gets it.

A table that needs DELETE later gets its own grant in the migration that
creates it. tests/test_db_role_privileges.py checks each grant against the
code that needs it, as the real role. PostgreSQL only (SQLite has no roles);
skipped when the role does not exist.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("provider_oauth_transactions",)


def _for_app_role(statement: str) -> str:
    return f"""
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docstore_app') THEN
    {statement}
  END IF;
END $$;
"""


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TABLES:
            op.execute(_for_app_role(f"GRANT DELETE ON {table} TO docstore_app;"))


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TABLES:
            op.execute(_for_app_role(f"REVOKE DELETE ON {table} FROM docstore_app;"))
