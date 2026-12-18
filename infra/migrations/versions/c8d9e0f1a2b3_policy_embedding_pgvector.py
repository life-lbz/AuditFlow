"""制度切片启用 pgvector 向量索引

Revision ID: c8d9e0f1a2b3
Revises: b7c2d8e91011
Create Date: 2026-12-19

- 启用 vector 扩展（镜像已自带 pgvector）
- policy_chunks 增加 embedding_vec 列，并由已有 JSON 向量回填，避免重复调用模型
- 建立 HNSW 余弦索引，检索从「全量内存计算」升级为索引近邻查询

SQLite 等非 PostgreSQL 方言直接跳过：该场景下 embedding_vec 由模型层退化为 JSON 列。
"""

from __future__ import annotations

from alembic import op

revision = "c8d9e0f1a2b3"
down_revision = "b7c2d8e91011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("ALTER TABLE policy_chunks ADD COLUMN IF NOT EXISTS embedding_vec vector(1024)")
    # 只回填与目标维度一致的历史向量（早期 stub 生成的是 256 维，需重新索引后再写入）
    op.execute(
        "UPDATE policy_chunks SET embedding_vec = (embedding::text)::vector "
        "WHERE embedding IS NOT NULL AND embedding_vec IS NULL "
        "AND vector_dims((embedding::text)::vector) = 1024"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_policy_chunks_embedding_vec "
        "ON policy_chunks USING hnsw (embedding_vec vector_cosine_ops)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS ix_policy_chunks_embedding_vec")
    op.execute("ALTER TABLE policy_chunks DROP COLUMN IF EXISTS embedding_vec")
