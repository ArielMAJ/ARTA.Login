"""Apps, and accounts that are only of one of them

Revision ID: d63f0a2b8e41
Revises: c52e8f1a7d30
Create Date: 2026-12-25 11:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d63f0a2b8e41"
down_revision: Union[str, None] = "c52e8f1a7d30"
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
    op.create_table(
        "apps",
        sa.Column("slug", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("app_url", sa.String(length=255), nullable=False),
        sa.Column("login_methods", postgresql.JSONB(), nullable=False),
        sa.Column("idle_minutes", sa.Integer(), nullable=False),
        sa.Column("max_minutes", sa.Integer(), nullable=False),
        sa.Column("one_login", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *_common(),
        sa.UniqueConstraint("slug"),
    )
    op.create_index(op.f("ix_apps_id"), "apps", ["id"], unique=False)
    op.create_table(
        "app_keys",
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        *_common(),
        sa.ForeignKeyConstraint(["app_id"], ["apps.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("key_hash"),
    )
    op.create_index(op.f("ix_app_keys_id"), "app_keys", ["id"], unique=False)
    op.create_index(op.f("ix_app_keys_app_id"), "app_keys", ["app_id"], unique=False)

    # The version that is live doesn't know it, and keeps creating accounts without an app
    op.add_column("users", sa.Column("app_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_users_app_id_apps", "users", "apps", ["app_id"], ["id"])
    op.create_index(op.f("ix_users_app_id"), "users", ["app_id"], unique=False)
    # The new one before removing the old one, so that there is always a guarantee
    op.create_index(
        "uq_users_email_app",
        "users",
        ["email", sa.text("coalesce(app_id, 0)")],
        unique=True,
    )
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=False)


def downgrade() -> None:
    # Fails when an email has accounts in two apps, instead of choosing one to delete
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.drop_index("uq_users_email_app", table_name="users")
    op.drop_index(op.f("ix_users_app_id"), table_name="users")
    op.drop_constraint("fk_users_app_id_apps", "users", type_="foreignkey")
    op.drop_column("users", "app_id")
    op.drop_table("app_keys")
    op.drop_table("apps")
