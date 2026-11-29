"""intake: organisation descriptions, and how often a pasted line hit a task

Revision ID: 0057_intake
Revises: 0056_personal_books
Create Date: intake

See `models/intake.py` and `services/intake.py`. `organisations.description`
is free text an admin writes about what the organisation's work is, read by
intake when it decides where a pasted line belongs.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0057_intake"
down_revision: str | None = "0056_personal_books"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organisations", sa.Column("description", sa.Text(), nullable=True))
    op.create_table(
        "intake_mentions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuidv7()"),
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_intake_mentions_user_task", "intake_mentions", ["user_id", "task_id"])
    op.create_index("ix_intake_mentions_task_id", "intake_mentions", ["task_id"])


def downgrade() -> None:
    op.drop_table("intake_mentions")
    op.drop_column("organisations", "description")
