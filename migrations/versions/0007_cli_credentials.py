"""Add independent CLI credentials.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cli_credentials",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("slack_identity_id", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["slack_identity_id", "user_id"], ["slack_identities.id", "slack_identities.user_id"]
        ),
    )
    op.create_index("ix_cli_credentials_user_id", "cli_credentials", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_cli_credentials_user_id", table_name="cli_credentials")
    op.drop_table("cli_credentials")
