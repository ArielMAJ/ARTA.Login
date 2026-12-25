"""Accounts of somewhere else that open the ones of an app

Revision ID: a37d6e4f8b12
Revises: f29c5d6e3a71
Create Date: 2026-12-25 17:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a37d6e4f8b12"
down_revision: Union[str, None] = "f29c5d6e3a71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "identities",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["app_id"], ["apps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "app_id", "provider", "subject", name="uq_identities_app_subject"
        ),
        sa.UniqueConstraint("user_id", "provider", name="uq_identities_user_provider"),
    )
    op.create_index(op.f("ix_identities_id"), "identities", ["id"], unique=False)


def downgrade() -> None:
    op.drop_table("identities")
