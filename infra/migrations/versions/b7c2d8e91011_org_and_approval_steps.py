"""组织关系与多级审批步骤

Revision ID: b7c2d8e91011
Revises: a1b2c3d4e5f6
Create Date: 2026-12-17

本次迁移对应《角色与多级审批改造方案》：
- departments：部门与部门主管
- users：登录账号、口令哈希、角色、部门与直属主管
- approval_steps：一次送审的多级审批链（主管 → 财务 → 管理员）
- cases.department_id：提交时的部门快照
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c2d8e91011"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cases") as batch:
        batch.add_column(sa.Column("department_id", sa.String(length=64), nullable=True))

    op.create_table(
        "departments",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("parent_id", sa.String(length=64), nullable=True),
        sa.Column("manager_id", sa.String(length=64), nullable=True),
        sa.Column("active", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_departments_name", "departments", ["name"], unique=True)

    op.create_table(
        "users",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("email", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="employee"),
        sa.Column("department_id", sa.String(length=64), nullable=True),
        sa.Column("manager_id", sa.String(length=64), nullable=True),
        sa.Column("active", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.create_index("ix_users_role", "users", ["role"], unique=False)

    op.create_table(
        "approval_steps",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("case_id", sa.String(length=64), sa.ForeignKey("cases.id"), nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("required_role", sa.String(length=16), nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=True),
        sa.Column("assignee_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("action", sa.String(length=32), nullable=True),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("approver_id", sa.String(length=64), nullable=True),
        sa.Column("approver_name", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("submission_round", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approval_steps_case_id", "approval_steps", ["case_id"], unique=False)
    op.create_index("ix_approval_steps_status", "approval_steps", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_approval_steps_status", table_name="approval_steps")
    op.drop_index("ix_approval_steps_case_id", table_name="approval_steps")
    op.drop_table("approval_steps")
    op.drop_index("ix_users_role", table_name="users")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
    op.drop_index("ix_departments_name", table_name="departments")
    op.drop_table("departments")
    with op.batch_alter_table("cases") as batch:
        batch.drop_column("department_id")
