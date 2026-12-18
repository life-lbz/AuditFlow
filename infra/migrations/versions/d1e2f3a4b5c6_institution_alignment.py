"""制度对齐：员工职级/城市档位、案件快照与审批时效字段。

Revision ID: d1e2f3a4b5c6
Revises: c8d9e0f1a2b3
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d1e2f3a4b5c6"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("users", "level"):
        op.add_column("users", sa.Column("level", sa.String(16), server_default="employee", nullable=False))
    if not _has_column("users", "city_tier"):
        op.add_column("users", sa.Column("city_tier", sa.String(16), server_default="other", nullable=False))
    if not _has_column("cases", "employee_level"):
        op.add_column("cases", sa.Column("employee_level", sa.String(16), nullable=True))
    if not _has_column("cases", "city_tier"):
        op.add_column("cases", sa.Column("city_tier", sa.String(16), nullable=True))
    if not _has_column("approval_steps", "due_at"):
        op.add_column("approval_steps", sa.Column("due_at", sa.DateTime(timezone=True), nullable=True))
    if not _has_column("approval_steps", "escalated_at"):
        op.add_column("approval_steps", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    if _has_column("approval_steps", "escalated_at"):
        op.drop_column("approval_steps", "escalated_at")
    if _has_column("approval_steps", "due_at"):
        op.drop_column("approval_steps", "due_at")
    if _has_column("cases", "city_tier"):
        op.drop_column("cases", "city_tier")
    if _has_column("cases", "employee_level"):
        op.drop_column("cases", "employee_level")
    if _has_column("users", "city_tier"):
        op.drop_column("users", "city_tier")
    if _has_column("users", "level"):
        op.drop_column("users", "level")
