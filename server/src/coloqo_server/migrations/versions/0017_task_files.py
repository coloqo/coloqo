"""task files: a file can belong to the task itself

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-13 00:30:00.000000

Decision 0042: a file is bound to the task at creation or later, is readable while the task
has no Topic, and surfaces in its Topic once that opens. ``files.topic_id`` becomes nullable:
a task's own file and an upload not bound yet have no Topic.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.alter_column("files", "topic_id", existing_type=sa.Integer(), nullable=True)
    op.add_column(
        "files",
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE")),
    )
    op.create_index("ix_files_task_id", "files", ["task_id"])


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index("ix_files_task_id", table_name="files")
    op.drop_column("files", "task_id")
    op.alter_column("files", "topic_id", existing_type=sa.Integer(), nullable=False)
