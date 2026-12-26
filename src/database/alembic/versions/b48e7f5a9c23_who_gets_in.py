"""Who can have an account in an app, who can log in, and how many

Revision ID: b48e7f5a9c23
Revises: a37d6e4f8b12
Create Date: 2026-12-25 21:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b48e7f5a9c23"
down_revision: Union[str, None] = "a37d6e4f8b12"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # With defaults, as the version before this one goes on working meanwhile
    for name in ("who_registers", "who_enters"):
        op.add_column(
            "apps",
            sa.Column(
                name, sa.String(length=10), server_default="everyone", nullable=False
            ),
        )
    op.add_column(
        "apps",
        sa.Column(
            "allowed_emails",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("apps", sa.Column("max_accounts", sa.Integer(), nullable=True))
    op.add_column("apps", sa.Column("max_online", sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in (
        "max_online",
        "max_accounts",
        "allowed_emails",
        "who_enters",
        "who_registers",
    ):
        op.drop_column("apps", name)
