"""审批版本、字段修订与入账执行待办

Revision ID: a1b2c3d4e5f6
Revises: 9a7c2f4b1d06
Create Date: 2026-12-10

本次迁移对应优化方案中的：
- 材料/字段版本与送审轮次（审批绑定版本，旧审批不得用于新版本）
- 关键字段人工修订记录（保留原始文本、规范化值与修订前后内容）
- 入账执行待办（批准与待执行记录同事务提交，支持崩溃恢复与下游核对）
- 制度适用范围（报销类型 / 部门）
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "9a7c2f4b1d06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cases") as batch:
        batch.add_column(sa.Column("content_version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("submission_round", sa.Integer(), nullable=False, server_default="1"))

    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("round_no", sa.Integer(), nullable=False, server_default="1"))

    with op.batch_alter_table("extracted_fields") as batch:
        batch.add_column(sa.Column("raw_text", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("normalized_value", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("source", sa.String(length=16), nullable=False, server_default="model"))
        batch.add_column(sa.Column("revision", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("policy_chunks") as batch:
        batch.add_column(sa.Column("category", sa.String(length=32), nullable=False, server_default=""))
        batch.add_column(sa.Column("department", sa.String(length=64), nullable=False, server_default=""))

    with op.batch_alter_table("checks") as batch:
        batch.add_column(sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("submission_round", sa.Integer(), nullable=False, server_default="1"))

    with op.batch_alter_table("decisions") as batch:
        batch.add_column(sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("submission_round", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("superseded", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("approvals") as batch:
        batch.add_column(sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("submission_round", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("material_digest", sa.String(length=80), nullable=False, server_default=""))
        batch.add_column(sa.Column("reason_code", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("effective", sa.Integer(), nullable=False, server_default="1"))

    op.create_table(
        "field_revisions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("document_id", sa.String(length=64), nullable=False),
        sa.Column("field_id", sa.String(length=64), nullable=False),
        sa.Column("field_name", sa.String(length=64), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=False),
        sa.Column("new_value", sa.Text(), nullable=False),
        sa.Column("old_confidence", sa.Float(), nullable=False),
        sa.Column("reason_code", sa.String(length=32), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("operator", sa.String(length=64), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"]),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(["field_id"], ["extracted_fields.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_field_revisions_case_id", "field_revisions", ["case_id"], unique=False)
    op.create_index("ix_field_revisions_document_id", "field_revisions", ["document_id"], unique=False)
    op.create_index("ix_field_revisions_field_id", "field_revisions", ["field_id"], unique=False)

    op.create_table(
        "execution_tasks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("approval_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=80), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_execution_tasks_case_id", "execution_tasks", ["case_id"], unique=False)
    op.create_index(
        "ix_execution_tasks_idempotency_key", "execution_tasks", ["idempotency_key"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_execution_tasks_idempotency_key", table_name="execution_tasks")
    op.drop_index("ix_execution_tasks_case_id", table_name="execution_tasks")
    op.drop_table("execution_tasks")

    op.drop_index("ix_field_revisions_field_id", table_name="field_revisions")
    op.drop_index("ix_field_revisions_document_id", table_name="field_revisions")
    op.drop_index("ix_field_revisions_case_id", table_name="field_revisions")
    op.drop_table("field_revisions")

    with op.batch_alter_table("approvals") as batch:
        batch.drop_column("effective")
        batch.drop_column("reason_code")
        batch.drop_column("material_digest")
        batch.drop_column("submission_round")
        batch.drop_column("case_version")

    with op.batch_alter_table("decisions") as batch:
        batch.drop_column("superseded")
        batch.drop_column("submission_round")
        batch.drop_column("case_version")

    with op.batch_alter_table("checks") as batch:
        batch.drop_column("submission_round")
        batch.drop_column("case_version")

    with op.batch_alter_table("policy_chunks") as batch:
        batch.drop_column("department")
        batch.drop_column("category")

    with op.batch_alter_table("extracted_fields") as batch:
        batch.drop_column("revision")
        batch.drop_column("source")
        batch.drop_column("normalized_value")
        batch.drop_column("raw_text")

    with op.batch_alter_table("documents") as batch:
        batch.drop_column("round_no")

    with op.batch_alter_table("cases") as batch:
        batch.drop_column("submission_round")
        batch.drop_column("content_version")
