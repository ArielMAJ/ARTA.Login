"""What the login with the ARTA account in other apps needs

Revision ID: e81b4c5d2f60
Revises: d63f0a2b8e41
Create Date: 2026-12-25 14:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e81b4c5d2f60"
down_revision: Union[str, None] = "d63f0a2b8e41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _common() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    ]


def upgrade() -> None:
    # The database fills them in, as the version that is live doesn't know them
    op.add_column(
        "apps",
        sa.Column(
            "redirect_uris",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("apps", sa.Column("login_url", sa.String(length=255), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "public_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
    )
    op.create_index(op.f("ix_users_public_id"), "users", ["public_id"], unique=True)
    op.create_table(
        "signing_keys",
        sa.Column("kid", sa.String(length=32), nullable=False),
        sa.Column("private_key", sa.Text(), nullable=False),
        sa.Column("public_jwk", postgresql.JSONB(), nullable=False),
        *_common(),
        sa.UniqueConstraint("kid"),
    )
    op.create_index(op.f("ix_signing_keys_id"), "signing_keys", ["id"], unique=False)
    op.create_table(
        "consents",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        *_common(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["app_id"], ["apps.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "app_id", name="uq_consents_user_app"),
    )
    op.create_index(op.f("ix_consents_id"), "consents", ["id"], unique=False)
    op.create_index(op.f("ix_consents_app_id"), "consents", ["app_id"], unique=False)


def downgrade() -> None:
    op.drop_table("consents")
    op.drop_table("signing_keys")
    op.drop_index(op.f("ix_users_public_id"), table_name="users")
    op.drop_column("users", "public_id")
    op.drop_column("apps", "login_url")
    op.drop_column("apps", "redirect_uris")
