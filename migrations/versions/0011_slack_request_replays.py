"""Remember accepted Slack bot requests so a replay is refused.

For the Slack bot (app/auth/slack_bot.py). The API's role (docstore_app) may
DELETE from this table only, because expired rows are pruned on each request.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "slack_request_replays",
        sa.Column("signature_hash", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_slack_request_replays_expires_at", "slack_request_replays", ["expires_at"])
    # remember() deletes expired rows; docstore_app has no DELETE by default (see 0010).
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT DELETE ON slack_request_replays TO docstore_app")


def downgrade() -> None:
    op.drop_index("ix_slack_request_replays_expires_at", table_name="slack_request_replays")
    op.drop_table("slack_request_replays")
