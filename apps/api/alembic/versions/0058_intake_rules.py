"""intake rules: organisations left out, and your own instructions

Revision ID: 0058_intake_rules
Revises: 0057_intake
Create Date: intake rules

`organisation_members.intake_ignored` leaves an organisation out of a
person's intake entirely; `users.intake_instructions` is free text handed to
the language model with every list they sort. Both personal; see
`services/intake.py`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0058_intake_rules"
down_revision: str | None = "0057_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organisation_members",
        sa.Column(
            "intake_ignored", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column("users", sa.Column("intake_instructions", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "intake_instructions")
    op.drop_column("organisation_members", "intake_ignored")
