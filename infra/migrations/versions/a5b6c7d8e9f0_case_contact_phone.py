"""报销单联系电话：默认取账号电话，申请页可修改。

Revision ID: a5b6c7d8e9f0
Revises: f3a4b5c6d7e8
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a5b6c7d8e9f0"
down_revision = "f3a4b5c6d7e8"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("cases", "contact_phone"):
        op.add_column(
            "cases", sa.Column("contact_phone", sa.String(32), server_default="", nullable=False)
        )


def downgrade() -> None:
    if _has_column("cases", "contact_phone"):
        op.drop_column("cases", "contact_phone")
