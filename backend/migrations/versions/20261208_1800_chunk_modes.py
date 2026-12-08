"""切分方式改为通用分段和父子分段（设计文档第 22 章）

- chunk 增加 kind（chunk / parent / child）和 parent_id（子段所属的父段）
- 知识库和文档的 chunk_config 换成新结构：旧的按分隔符、按长度、按标题层级一律转成通用分段，
  chunk_size 改名 max_length；按分隔符切的保留原分隔符，其他用 \\n\\n。
  旧的按分隔符切分不看 chunk_size，每段超过 4000 字才细切，所以转过来的最大长度取 4000，结果与以前一致

版本：d4e9a2b7c613
上一版本：c7a3f1e9d250
创建时间：2026-12-08 18:00:00
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "d4e9a2b7c613"
down_revision = "c7a3f1e9d250"
branch_labels = None
depends_on = None


def _general(old: dict | None) -> dict | None:
    if old is None:
        return None
    if old.get("mode") in ("general", "parent_child"):
        return old
    by_separator = old.get("mode") == "separator"
    separator = old.get("separator") if by_separator else "\n\n"
    max_length = 4000 if by_separator else int(old.get("chunk_size") or 500)
    overlap = min(int(old.get("overlap") or 0), max_length // 2)
    return {"mode": "general", "separator": separator or "\n\n", "max_length": max_length, "overlap": overlap}


def upgrade() -> None:
    op.add_column(
        "chunk",
        sa.Column(
            "kind",
            sa.String(16),
            nullable=False,
            server_default="chunk",
            comment="种类：chunk 通用分段的切片，parent 父段（只在 PG），child 子段（进 Milvus，用于匹配）",
        ),
    )
    op.add_column(
        "chunk",
        sa.Column(
            "parent_id",
            sa.String(32),
            sa.ForeignKey("chunk.id", ondelete="CASCADE"),
            nullable=True,
            comment="子段所属的父段；通用切片和父段为空",
        ),
    )
    op.create_index("ix_chunk_parent_id", "chunk", ["parent_id"])
    op.alter_column("chunk", "kind", server_default=None)
    op.alter_column(
        "chunk",
        "seq",
        comment="序号，从 0 开始：通用切片和父段是在文档中的顺序，子段是在所属父段内的顺序",
        existing_type=sa.Integer(),
    )
    op.alter_column(
        "chunk",
        "metadata",
        comment="元数据：自定义标签 tags；2026-12-08 前切分的切片还可能带章节标题路径 heading_path、页码 page",
        existing_type=sa.dialects.postgresql.JSONB(),
    )
    op.execute("COMMENT ON TABLE chunk IS '切片：文档切分后的一段文字，是检索的基本单位；父子分段时分父段和子段两层'")
    op.alter_column(
        "knowledge_base",
        "chunk_config",
        comment="默认切分设置：切分方式（general 通用分段 / parent_child 父子分段，建库后不能改）、"
        "分隔符、最大长度、重叠、子段分隔符、子段最大长度",
        existing_type=sa.dialects.postgresql.JSONB(),
    )
    op.alter_column(
        "document",
        "chunk_config",
        comment="本文档使用的切分设置，方式与所属知识库相同，参数可以不同",
        existing_type=sa.dialects.postgresql.JSONB(),
    )
    op.alter_column(
        "document",
        "chunk_count",
        comment="最近一次切分得到的切片数；父子分段时是父段数，不含子段",
        existing_type=sa.Integer(),
    )

    conn = op.get_bind()
    for table, columns in (("knowledge_base", ["chunk_config"]), ("document", ["chunk_config", "active_chunk_config"])):
        for column in columns:
            rows = conn.execute(sa.text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")).all()
            for row_id, old in rows:
                new = _general(old)
                if new != old:
                    conn.execute(
                        sa.text(f"UPDATE {table} SET {column} = CAST(:value AS jsonb) WHERE id = :id"),
                        {"value": json.dumps(new, ensure_ascii=False), "id": row_id},
                    )


def downgrade() -> None:
    op.drop_index("ix_chunk_parent_id", table_name="chunk")
    op.drop_column("chunk", "parent_id")
    op.drop_column("chunk", "kind")
