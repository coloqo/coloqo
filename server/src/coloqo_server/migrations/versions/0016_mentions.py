"""mentions: @people in a Message notify them, @all the whole Team

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-29 17:00:00.000000

Decision 0040: a Message carries resolved mentions beside its single addressee; unknown nicks
stay plain text and notify no one.
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "messages", sa.Column("mention_all", sa.Boolean(), nullable=False, server_default="false")
    )
    op.create_table(
        "message_mentions",
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("message_id", "user_id"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_table("message_mentions")
    op.drop_column("messages", "mention_all")
