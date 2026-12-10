"""逻辑删除（设计文档 24.3 节）：知识库、文档、切片、模型连接、模型加删除时间。

模型连接名称、连接内的模型名的唯一要求改为只对未删除的记录生效。

版本：kb0002
上一版本：kb0001
"""

import sqlalchemy as sa
from alembic import op

revision = "kb0002"
down_revision = "kb0001"
branch_labels = None
depends_on = None

DELETED_COMMENT = "删除时间；空表示未删除"
NOT_DELETED = sa.text("deleted_at IS NULL")
TABLES = ("knowledge_base", "document", "chunk", "model_provider", "provider_model")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True, comment=DELETED_COMMENT)
        )
    op.drop_constraint("uq_model_provider_name", "model_provider", type_="unique")
    op.create_index(
        "uq_model_provider_name_active", "model_provider", ["name"], unique=True, postgresql_where=NOT_DELETED
    )
    op.alter_column(
        "model_provider",
        "name",
        existing_type=sa.String(length=64),
        comment="连接名称，由管理员填写；只在未删除的连接中唯一",
        existing_comment="连接名称，由管理员填写",
    )
    op.drop_constraint("uq_provider_model_provider_id_name", "provider_model", type_="unique")
    op.create_index(
        "uq_provider_model_active",
        "provider_model",
        ["provider_id", "name"],
        unique=True,
        postgresql_where=NOT_DELETED,
    )


def downgrade() -> None:
    # 降级时已标记删除的记录直接移除，恢复原来的物理删除语义（被已删除知识库引用的模型保留）
    op.execute("DELETE FROM chunk WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM document WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM knowledge_base WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM provider_model WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM model_provider WHERE deleted_at IS NOT NULL")
    op.drop_index("uq_provider_model_active", table_name="provider_model")
    op.create_unique_constraint(
        "uq_provider_model_provider_id_name", "provider_model", ["provider_id", "name"]
    )
    op.drop_index("uq_model_provider_name_active", table_name="model_provider")
    op.create_unique_constraint("uq_model_provider_name", "model_provider", ["name"])
    op.alter_column(
        "model_provider",
        "name",
        existing_type=sa.String(length=64),
        comment="连接名称，由管理员填写",
        existing_comment="连接名称，由管理员填写；只在未删除的连接中唯一",
    )
    for table in TABLES:
        op.drop_column(table, "deleted_at")
