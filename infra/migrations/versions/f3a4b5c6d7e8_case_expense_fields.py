"""报销申请字段：费用发生日期、费用明细、收款账户与开户行。

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f3a4b5c6d7e8"
down_revision = "e2f3a4b5c6d7"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("cases", "expense_date"):
        op.add_column("cases", sa.Column("expense_date", sa.Date(), nullable=True))
    if not _has_column("cases", "expense_items"):
        op.add_column("cases", sa.Column("expense_items", sa.JSON(), nullable=True))
    if not _has_column("cases", "payee_account"):
        op.add_column(
            "cases", sa.Column("payee_account", sa.String(64), server_default="", nullable=False)
        )
    if not _has_column("cases", "payee_bank"):
        op.add_column(
            "cases", sa.Column("payee_bank", sa.String(128), server_default="", nullable=False)
        )


def downgrade() -> None:
    for column in ("payee_bank", "payee_account", "expense_items", "expense_date"):
        if _has_column("cases", column):
            op.drop_column("cases", column)
