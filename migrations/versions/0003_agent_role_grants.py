"""agent role: access to agent_runs only

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 21:00:00.000000

The agent service connects as docstore_agent (infra/db/init/10-roles.sh),
which may read and write its own agent_runs table and nothing else: it
cannot read workflows, proposals or approvals directly, so it cannot bypass
the execution API's authorization. PostgreSQL only; SQLite has no roles.
Skipped when the role does not exist (a database set up before this role).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GRANT = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docstore_agent') THEN
    GRANT SELECT, INSERT, UPDATE ON agent_runs TO docstore_agent;
  END IF;
END $$;
"""

REVOKE = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docstore_agent') THEN
    REVOKE ALL ON agent_runs FROM docstore_agent;
  END IF;
END $$;
"""


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(GRANT)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(REVOKE)
