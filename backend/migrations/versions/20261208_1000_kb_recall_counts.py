"""按知识库设置召回数量（设计文档第 18 章）

- knowledge_base 新增 recall_top_k（召回数量，默认 30）和 rerank_top_n（返回数量，默认 10）
- retrieval_log.top_k 含义改为「本次检索的返回上限」，父表和各分区的字段注释同步修改

版本：b5d2e8c4a913
上一版本：9e4c1d7a2b38
创建时间：2026-12-08 10:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "b5d2e8c4a913"
down_revision = "9e4c1d7a2b38"
branch_labels = None
depends_on = None

RECALL_COMMENT = "召回数量：每次检索从这个知识库取出、送去排序的候选数，1~100"
TOP_N_COMMENT = "返回数量：这个知识库最多保留的结果数（有重排序时为重排序后保留数），1~50，不大于召回数量"
TOP_K_COMMENT = "本次检索的返回上限：参与检索的各知识库返回数量中的最大值（2026-12-08 前为请求的 top_k）"
OLD_TOP_K_COMMENT = "请求返回的条数"


def _set_top_k_comment(comment: str) -> None:
    conn = op.get_bind()
    tables = ["retrieval_log"] + [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'retrieval_log'"
            )
        )
    ]
    escaped = comment.replace("'", "''")
    for table in tables:
        conn.execute(sa.text(f"COMMENT ON COLUMN {table}.top_k IS '{escaped}'"))


def upgrade() -> None:
    op.add_column(
        "knowledge_base",
        sa.Column("recall_top_k", sa.Integer(), nullable=False, server_default="30", comment=RECALL_COMMENT),
    )
    op.add_column(
        "knowledge_base",
        sa.Column("rerank_top_n", sa.Integer(), nullable=False, server_default="10", comment=TOP_N_COMMENT),
    )
    op.create_check_constraint(
        op.f("ck_knowledge_base_recall_counts"),
        "knowledge_base",
        "recall_top_k BETWEEN 1 AND 100 AND rerank_top_n BETWEEN 1 AND 50 AND rerank_top_n <= recall_top_k",
    )
    _set_top_k_comment(TOP_K_COMMENT)


def downgrade() -> None:
    _set_top_k_comment(OLD_TOP_K_COMMENT)
    op.drop_constraint(op.f("ck_knowledge_base_recall_counts"), "knowledge_base", type_="check")
    op.drop_column("knowledge_base", "rerank_top_n")
    op.drop_column("knowledge_base", "recall_top_k")
