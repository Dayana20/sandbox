"""Remember accepted Slack bot requests so a replay is refused.

DRAFT by Laya for the Slack bot (app/auth/slack_bot.py). Shini authors and
merges migrations: please review or replace.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "slack_request_replays",
        sa.Column("signature_hash", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_slack_request_replays_expires_at", "slack_request_replays", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_slack_request_replays_expires_at", table_name="slack_request_replays")
    op.drop_table("slack_request_replays")
