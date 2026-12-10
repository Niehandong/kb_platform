"""检索记录加来源、助手、会话（设计文档 25.5 节）：门户的助手检索时写入，可从对话追到召回明细。

检索记录是分区表，在父表上加字段和索引，各分区自动跟随。

版本：kb0003
上一版本：kb0002
"""

import sqlalchemy as sa
from alembic import op

revision = "kb0003"
down_revision = "kb0002"
branch_labels = None
depends_on = None

TABLE_COMMENT_OLD = "检索记录：每次调用召回接口或召回测试的汇总情况；按月分区，默认永久保存"
TABLE_COMMENT_NEW = "检索记录：每次调用召回接口、召回测试或门户检索的汇总情况；按月分区，默认永久保存"


def upgrade() -> None:
    op.add_column(
        "retrieval_log",
        sa.Column("source", sa.String(length=32), nullable=True, comment="调用来源，如 portal（门户）；召回接口和召回测试为空"),
    )
    op.add_column(
        "retrieval_log",
        sa.Column("assistant_id", sa.String(length=32), nullable=True, comment="门户检索时的助手编号"),
    )
    op.add_column(
        "retrieval_log",
        sa.Column(
            "conversation_id",
            sa.String(length=32),
            nullable=True,
            comment="门户检索时的会话编号，可按它从对话追到召回明细",
        ),
    )
    op.create_index(
        "ix_retrieval_log_conversation_id_created_at",
        "retrieval_log",
        ["conversation_id", "created_at"],
        postgresql_where=sa.text("conversation_id IS NOT NULL"),
    )
    op.create_table_comment("retrieval_log", TABLE_COMMENT_NEW, existing_comment=TABLE_COMMENT_OLD)


def downgrade() -> None:
    op.create_table_comment("retrieval_log", TABLE_COMMENT_OLD, existing_comment=TABLE_COMMENT_NEW)
    op.drop_index("ix_retrieval_log_conversation_id_created_at", table_name="retrieval_log")
    op.drop_column("retrieval_log", "conversation_id")
    op.drop_column("retrieval_log", "assistant_id")
    op.drop_column("retrieval_log", "source")
