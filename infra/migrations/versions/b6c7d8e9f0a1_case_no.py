"""业务单号：前缀 + 日期 + 当日流水（如 BX20261219-0007）。

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b6c7d8e9f0a1"
down_revision = "a5b6c7d8e9f0"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("cases", "case_no"):
        op.add_column(
            "cases", sa.Column("case_no", sa.String(32), server_default="", nullable=False)
        )
        op.create_index("ix_cases_case_no", "cases", ["case_no"])
    # 存量数据按创建日期补号，保证历史单据也有单号可展示
    op.execute(
        """
        WITH numbered AS (
            SELECT id,
                   to_char(created_at, 'YYYYMMDD') AS day,
                   row_number() OVER (
                       PARTITION BY to_char(created_at, 'YYYYMMDD')
                       ORDER BY created_at, id
                   ) AS seq
            FROM cases
            WHERE case_no = ''
        )
        UPDATE cases AS c
        SET case_no = 'BX' || n.day || '-' || lpad(n.seq::text, 4, '0')
        FROM numbered AS n
        WHERE c.id = n.id
        """
    )


def downgrade() -> None:
    if _has_column("cases", "case_no"):
        op.drop_index("ix_cases_case_no", table_name="cases")
        op.drop_column("cases", "case_no")
