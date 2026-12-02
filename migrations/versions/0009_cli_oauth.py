"""Persist CLI authorization codes and refresh token families.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cli_consents",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("session_hash", sa.String(64), sa.ForeignKey("auth_sessions.token_hash"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_cli_consents_session_hash", "cli_consents", ["session_hash"])
    op.create_table(
        "cli_authorization_codes",
        sa.Column("code_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("slack_identity_id", sa.String(64), nullable=False),
        sa.Column("redirect_uri", sa.String(256), nullable=False),
        sa.Column("code_challenge", sa.String(43), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["slack_identity_id", "user_id"], ["slack_identities.id", "slack_identities.user_id"]
        ),
    )
    op.create_index("ix_cli_authorization_codes_user_id", "cli_authorization_codes", ["user_id"])
    op.create_table(
        "cli_token_families",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("slack_identity_id", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["slack_identity_id", "user_id"], ["slack_identities.id", "slack_identities.user_id"]
        ),
    )
    op.create_index("ix_cli_token_families_user_id", "cli_token_families", ["user_id"])
    op.create_table(
        "cli_refresh_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("family_id", sa.String(64), sa.ForeignKey("cli_token_families.id"), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_cli_refresh_tokens_family_id", "cli_refresh_tokens", ["family_id"])
    op.create_table(
        "cli_family_access_tokens",
        sa.Column("token_hash", sa.String(64), sa.ForeignKey("cli_credentials.token_hash"), primary_key=True),
        sa.Column("family_id", sa.String(64), sa.ForeignKey("cli_token_families.id"), nullable=False),
    )
    op.create_index("ix_cli_family_access_tokens_family_id", "cli_family_access_tokens", ["family_id"])


def downgrade() -> None:
    op.drop_index("ix_cli_family_access_tokens_family_id", table_name="cli_family_access_tokens")
    op.drop_table("cli_family_access_tokens")
    op.drop_index("ix_cli_refresh_tokens_family_id", table_name="cli_refresh_tokens")
    op.drop_table("cli_refresh_tokens")
    op.drop_index("ix_cli_token_families_user_id", table_name="cli_token_families")
    op.drop_table("cli_token_families")
    op.drop_index("ix_cli_authorization_codes_user_id", table_name="cli_authorization_codes")
    op.drop_table("cli_authorization_codes")
    op.drop_index("ix_cli_consents_session_hash", table_name="cli_consents")
    op.drop_table("cli_consents")
