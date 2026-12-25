"""Language of each account

Revision ID: c52e8f1a7d30
Revises: b41d7c60e2a9
Create Date: 2026-12-25 05:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c52e8f1a7d30"
down_revision: Union[str, None] = "b41d7c60e2a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("language", sa.String(length=35), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "language")
