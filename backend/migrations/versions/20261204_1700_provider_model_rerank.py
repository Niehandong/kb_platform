"""模型连接改造与重排序

- embedding_model -> provider_model：新增 model_type（embedding / rerank），dim 允许为空
- knowledge_base 新增 rerank_model_id：检索时用来重排序的模型

版本：7b8e2f4a1c60
上一版本：3c5e0a7d9b21
创建时间：2026-12-04 17:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "7b8e2f4a1c60"
down_revision = "3c5e0a7d9b21"
branch_labels = None
depends_on = None

TABLE_COMMENT = "连接下的模型：管理员从连接的模型列表中选择添加，分 embedding（向量）和 rerank（重排序）两类"
OLD_TABLE_COMMENT = "向量模型：检测模型连接时识别出的、能返回向量的模型"

# (列, 新注释, 旧注释)
COMMENTS = [
    ("dim", "向量维度，添加时试调得到；rerank 模型为空", "向量维度，检测时试调得到"),
    (
        "status",
        "available 可用；offline 最近一次获取模型列表时连接里已没有这个模型",
        "available 可用；offline 最近一次检测时连接里已没有这个模型",
    ),
    (
        "enabled",
        "是否允许知识库选用；停用不影响已在使用的知识库",
        "是否允许新建知识库选用；停用不影响已在使用的知识库",
    ),
    (
        "is_default",
        "是否为新建知识库默认选用的向量模型；只对 embedding 有效，全平台最多一个",
        "是否为新建知识库的默认选项；全平台最多一个",
    ),
    ("checked_at", "最近一次在连接的模型列表中看到它的时间", "最近一次检测到它的时间"),
]
COLUMN_TYPES = {"dim": sa.Integer(), "status": sa.String(16), "enabled": sa.Boolean(), "is_default": sa.Boolean()}


# model_provider 的注释：(列, 类型, 新注释, 旧注释)
PROVIDER_COMMENTS = [
    ("last_checked_at", sa.DateTime(timezone=True), "最近一次获取模型列表的时间", "最近一次检测模型列表的时间"),
    (
        "last_check_error",
        sa.Text(),
        "最近一次获取模型列表失败的原因；成功时为空",
        "最近一次检测失败的原因；成功时为空",
    ),
]
PROVIDER_TABLE_COMMENT = "模型连接：一个 OpenAI 兼容接口的地址和密钥，平台从这里读取模型列表、调用模型"
OLD_PROVIDER_TABLE_COMMENT = "模型连接：一个 OpenAI 兼容接口的地址和密钥，平台从这里读取模型列表、调用向量模型"


def _provider_comments(upgrade: bool) -> None:
    for column, type_, new, old in PROVIDER_COMMENTS:
        op.alter_column(
            "model_provider",
            column,
            existing_type=type_,
            comment=new if upgrade else old,
            existing_comment=old if upgrade else new,
        )
    op.create_table_comment(
        "model_provider",
        PROVIDER_TABLE_COMMENT if upgrade else OLD_PROVIDER_TABLE_COMMENT,
        existing_comment=OLD_PROVIDER_TABLE_COMMENT if upgrade else PROVIDER_TABLE_COMMENT,
    )


def _rename(old: str, new: str) -> None:
    """改表名，并把主键、唯一约束、外键、索引改成与新表名一致的名字。"""
    op.drop_constraint(f"fk_knowledge_base_embedding_model_id_{old}", "knowledge_base", type_="foreignkey")
    op.rename_table(old, new)
    op.execute(f"ALTER TABLE {new} RENAME CONSTRAINT pk_{old} TO pk_{new}")
    op.execute(f"ALTER TABLE {new} RENAME CONSTRAINT uq_{old}_provider_id_name TO uq_{new}_provider_id_name")
    op.execute(
        f"ALTER TABLE {new} RENAME CONSTRAINT fk_{old}_provider_id_model_provider TO fk_{new}_provider_id_model_provider"
    )
    op.execute(f"ALTER INDEX ix_{old}_provider_id RENAME TO ix_{new}_provider_id")
    op.create_foreign_key(
        f"fk_knowledge_base_embedding_model_id_{new}", "knowledge_base", new, ["embedding_model_id"], ["id"]
    )


def upgrade() -> None:
    _provider_comments(upgrade=True)
    _rename("embedding_model", "provider_model")
    op.add_column(
        "provider_model",
        sa.Column(
            "model_type",
            sa.String(length=16),
            nullable=False,
            server_default="embedding",
            comment="模型类型：embedding 向量模型，rerank 重排序模型",
        ),
    )
    op.alter_column("provider_model", "model_type", server_default=None)
    op.alter_column("provider_model", "dim", existing_type=sa.Integer(), nullable=True)
    for column, new, old in COMMENTS:
        op.alter_column(
            "provider_model",
            column,
            existing_type=COLUMN_TYPES.get(column, sa.DateTime(timezone=True)),
            comment=new,
            existing_comment=old,
        )
    op.create_table_comment("provider_model", TABLE_COMMENT, existing_comment=OLD_TABLE_COMMENT)

    op.add_column(
        "knowledge_base",
        sa.Column(
            "rerank_model_id",
            sa.String(length=32),
            nullable=True,
            comment="检索时用来重排序的 rerank 模型；为空表示不重排序。修改后立即生效，不需要重建索引",
        ),
    )
    op.create_index("ix_knowledge_base_rerank_model_id", "knowledge_base", ["rerank_model_id"])
    op.create_foreign_key(
        "fk_knowledge_base_rerank_model_id_provider_model",
        "knowledge_base",
        "provider_model",
        ["rerank_model_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_knowledge_base_rerank_model_id_provider_model", "knowledge_base", type_="foreignkey")
    op.drop_index("ix_knowledge_base_rerank_model_id", table_name="knowledge_base")
    op.drop_column("knowledge_base", "rerank_model_id")

    # 旧表只能存向量模型：rerank 模型无处安放，直接删除
    op.execute("DELETE FROM provider_model WHERE model_type <> 'embedding'")
    op.execute("UPDATE provider_model SET dim = 0 WHERE dim IS NULL")
    op.alter_column("provider_model", "dim", existing_type=sa.Integer(), nullable=False)
    op.drop_column("provider_model", "model_type")
    for column, new, old in COMMENTS:
        op.alter_column(
            "provider_model",
            column,
            existing_type=COLUMN_TYPES.get(column, sa.DateTime(timezone=True)),
            comment=old,
            existing_comment=new,
        )
    op.create_table_comment("provider_model", OLD_TABLE_COMMENT, existing_comment=TABLE_COMMENT)
    _rename("provider_model", "embedding_model")
    _provider_comments(upgrade=False)
