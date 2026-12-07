"""检索过程记录：retrieval_log 改为按月分区，新增 retrieval_log_detail、retrieval_log_hit（设计文档 17.3 节）

版本：9e4c1d7a2b38
上一版本：7b8e2f4a1c60
创建时间：2026-12-07 10:00:00

分区表用原生 SQL 建（模型里用 postgresql_partition_by 标注）。分区按北京时间的自然月划分，
建到现有数据最早的月份至当前月之后 3 个月，外加 DEFAULT 兜底分区。旧数据搬入后 detail_status = 'none'。
本迁移自带建分区的语句，不引用应用代码，以免以后应用代码变化影响迁移。
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision = "9e4c1d7a2b38"
down_revision = "7b8e2f4a1c60"
branch_labels = None
depends_on = None

TZ = ZoneInfo("Asia/Shanghai")
TITLES = {
    "retrieval_log": "检索记录",
    "retrieval_log_detail": "检索过程详情",
    "retrieval_log_hit": "检索涉及的切片快照",
}

LOG_COLUMNS = {
    "id": "主键，即对外的 retrieval_id，检索开始时生成",
    "created_at": "检索开始的时间，由应用赋值；同时是分区键，详情和切片摘要用同一个值",
    "account_id": "调用者账号",
    "api_key_id": "使用的密钥；在管理界面做召回测试时为空",
    "trace_id": "调用方自己的追踪号（如对话 ID），平台原样保存，可按它搜索",
    "kb_ids": "本次请求检索的知识库",
    "query": "查询文本",
    "mode": "检索方式：vector 向量，keyword 关键字，hybrid 融合",
    "top_k": "请求返回的条数",
    "result_count": "实际返回的条数",
    "took_ms": "耗时，毫秒",
    "status": "结果：ok 成功，forbidden 无权限被拒绝，error 出错",
    "error_code": "未成功时的错误码",
    "detail_status": "检索过程详情：saved 已保存，missing 写入失败，none 功能上线前的旧记录",
    "failed_stage": "失败时停在哪一步：resolve 权限与知识库判定，embedding 查询向量化，"
    "vector_store 向量库检索，internal 其他",
}
DETAIL_COLUMNS = {
    "retrieval_id": "对应的检索记录",
    "created_at": "与检索记录的 created_at 相同，分区键",
    "conditions": "当时的检索条件：请求、分词结果、过滤表达式、各集合的模型与召回数量、被跳过的库、各步骤耗时",
    "stages": "各步骤的结果：各集合两路召回、粗排、精排、最终结果；只有切片 ID、名次和分数",
    "error": "检索失败时的 stage、code、message；成功时为空",
}
HIT_COLUMNS = {
    "retrieval_id": "对应的检索记录",
    "chunk_id": "切片",
    "created_at": "与检索记录的 created_at 相同，分区键",
    "kb_id": "切片所属的知识库",
    "doc_id": "切片所属的文档",
    "seq": "当时切片在文档中的序号",
    "doc_name": "当时的文档名；彻底清除后为空",
    "snippet": "当时切片内容的前 200 字；彻底清除后为空",
    "final_rank": "在最终返回结果中的名次，从 1 开始；没有返回为空",
    "purged_at": "彻底清除摘要和文档名的时间；没有清除为空",
}
COLUMNS = {"retrieval_log": LOG_COLUMNS, "retrieval_log_detail": DETAIL_COLUMNS, "retrieval_log_hit": HIT_COLUMNS}

OLD_COMMENTS = {
    "id": "主键",
    "created_at": "检索时间",
    "account_id": "调用者账号",
    "api_key_id": "使用的密钥；在管理界面做召回测试时为空",
    "kb_ids": "本次请求检索的知识库",
    "query": "查询文本",
    "mode": "检索方式：vector 向量，keyword 关键字，hybrid 融合",
    "top_k": "请求返回的条数",
    "result_count": "实际返回的条数",
    "took_ms": "耗时，毫秒",
    "status": "结果：ok 成功，forbidden 无权限被拒绝，error 出错",
    "error_code": "未成功时的错误码",
}
SUMMARY_FIELDS = (
    "id, created_at, account_id, api_key_id, kb_ids, query, mode, top_k, result_count, took_ms, status, error_code"
)


def _comment(sql_target: str, comment: str) -> None:
    # COMMENT ON 不能用绑定参数，只能写字面量
    escaped = comment.replace("'", "''")
    op.execute(f"COMMENT ON {sql_target} IS '{escaped}'")


def _comment_columns(table: str, target: str | None = None) -> None:
    for column, comment in COLUMNS[table].items():
        _comment(f'COLUMN {target or table}."{column}"', comment)


def _add_months(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def _start(month: date) -> str:
    return f"'{datetime(month.year, month.month, 1, tzinfo=TZ).isoformat()}'"


def _month_of(moment: datetime) -> date:
    local = moment.astimezone(TZ)
    return date(local.year, local.month, 1)


def _create_partitions(first: date, last: date) -> None:
    for table, title in TITLES.items():
        month = first
        while month <= last:
            name = f"{table}_p{month:%Y%m}"
            op.execute(
                f"CREATE TABLE {name} PARTITION OF {table} "
                f"FOR VALUES FROM ({_start(month)}) TO ({_start(_add_months(month, 1))})"
            )
            _comment(f"TABLE {name}", f"{title}的 {month:%Y 年 %m 月}分区")
            _comment_columns(table, name)
            month = _add_months(month, 1)
        default = f"{table}_default"
        op.execute(f"CREATE TABLE {default} PARTITION OF {table} DEFAULT")
        _comment(f"TABLE {default}", f"{title}的兜底分区：没有对应月份分区的行落在这里，正常情况下应为空")
        _comment_columns(table, default)


def upgrade() -> None:
    op.execute("ALTER TABLE retrieval_log RENAME TO retrieval_log_old")
    op.execute("ALTER TABLE retrieval_log_old RENAME CONSTRAINT pk_retrieval_log TO pk_retrieval_log_old")
    op.execute("ALTER INDEX ix_retrieval_log_account_id RENAME TO ix_retrieval_log_old_account_id")
    op.execute("ALTER INDEX ix_retrieval_log_created_at RENAME TO ix_retrieval_log_old_created_at")

    op.execute(
        """
        CREATE TABLE retrieval_log (
            id varchar(32) NOT NULL,
            created_at timestamptz NOT NULL,
            account_id varchar(32) NOT NULL,
            api_key_id varchar(32),
            trace_id varchar(128),
            kb_ids jsonb NOT NULL,
            query text NOT NULL,
            mode varchar(16) NOT NULL,
            top_k integer NOT NULL,
            result_count integer NOT NULL,
            took_ms integer NOT NULL,
            status varchar(16) NOT NULL,
            error_code varchar(64),
            detail_status varchar(16) NOT NULL,
            failed_stage varchar(16),
            CONSTRAINT pk_retrieval_log PRIMARY KEY (id, created_at)
        ) PARTITION BY RANGE (created_at)
        """
    )
    op.execute("CREATE INDEX ix_retrieval_log_created_at ON retrieval_log (created_at)")
    op.execute("CREATE INDEX ix_retrieval_log_account_id_created_at ON retrieval_log (account_id, created_at)")
    op.execute("CREATE INDEX ix_retrieval_log_id ON retrieval_log (id)")
    op.execute(
        "CREATE INDEX ix_retrieval_log_trace_id_created_at ON retrieval_log (trace_id, created_at) "
        "WHERE trace_id IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_retrieval_log_kb_ids ON retrieval_log USING gin (kb_ids)")
    _comment("TABLE retrieval_log", "检索记录：每次调用召回接口或召回测试的汇总情况；按月分区，默认永久保存")
    _comment_columns("retrieval_log")

    op.execute(
        """
        CREATE TABLE retrieval_log_detail (
            retrieval_id varchar(32) NOT NULL,
            created_at timestamptz NOT NULL,
            conditions jsonb NOT NULL,
            stages jsonb NOT NULL,
            error jsonb,
            CONSTRAINT pk_retrieval_log_detail PRIMARY KEY (retrieval_id, created_at)
        ) PARTITION BY RANGE (created_at)
        """
    )
    _comment(
        "TABLE retrieval_log_detail",
        "检索过程详情：一次检索一行，保存当时的检索条件和各步骤的名次、分数；按月分区",
    )
    _comment_columns("retrieval_log_detail")

    op.execute(
        """
        CREATE TABLE retrieval_log_hit (
            retrieval_id varchar(32) NOT NULL,
            chunk_id varchar(32) NOT NULL,
            created_at timestamptz NOT NULL,
            kb_id varchar(32) NOT NULL,
            doc_id varchar(32) NOT NULL,
            seq integer NOT NULL,
            doc_name varchar(255),
            snippet text,
            final_rank integer,
            purged_at timestamptz,
            CONSTRAINT pk_retrieval_log_hit PRIMARY KEY (retrieval_id, chunk_id, created_at)
        ) PARTITION BY RANGE (created_at)
        """
    )
    op.execute("CREATE INDEX ix_retrieval_log_hit_doc_id_created_at ON retrieval_log_hit (doc_id, created_at)")
    op.execute(
        "CREATE INDEX ix_retrieval_log_hit_chunk_id_created_at ON retrieval_log_hit (chunk_id, created_at)"
    )
    op.execute("CREATE INDEX ix_retrieval_log_hit_kb_id_created_at ON retrieval_log_hit (kb_id, created_at)")
    _comment(
        "TABLE retrieval_log_hit",
        "检索涉及的切片快照：一次检索中出现在任何一步的每个不同切片一行；按月分区",
    )
    _comment_columns("retrieval_log_hit")

    current = _month_of(datetime.now(UTC))
    earliest = op.get_bind().scalar(sa.text("SELECT min(created_at) FROM retrieval_log_old"))
    first = min(_month_of(earliest), current) if earliest else current
    _create_partitions(first, _add_months(current, 3))

    op.execute(
        f"INSERT INTO retrieval_log ({SUMMARY_FIELDS}, trace_id, detail_status, failed_stage) "
        f"SELECT {SUMMARY_FIELDS}, NULL, 'none', NULL FROM retrieval_log_old"
    )
    op.execute("DROP TABLE retrieval_log_old")


def downgrade() -> None:
    op.execute("ALTER TABLE retrieval_log RENAME TO retrieval_log_new")
    op.execute("ALTER TABLE retrieval_log_new RENAME CONSTRAINT pk_retrieval_log TO pk_retrieval_log_new")
    for index in (
        "ix_retrieval_log_created_at",
        "ix_retrieval_log_account_id_created_at",
        "ix_retrieval_log_id",
        "ix_retrieval_log_trace_id_created_at",
        "ix_retrieval_log_kb_ids",
    ):
        op.execute(f"ALTER INDEX {index} RENAME TO {index.replace('retrieval_log', 'retrieval_log_new', 1)}")
    op.create_table(
        "retrieval_log",
        sa.Column("id", sa.String(length=32), nullable=False, comment=OLD_COMMENTS["id"]),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment=OLD_COMMENTS["created_at"],
        ),
        sa.Column("account_id", sa.String(length=32), nullable=False, comment=OLD_COMMENTS["account_id"]),
        sa.Column("api_key_id", sa.String(length=32), nullable=True, comment=OLD_COMMENTS["api_key_id"]),
        sa.Column("kb_ids", sa.dialects.postgresql.JSONB(), nullable=False, comment=OLD_COMMENTS["kb_ids"]),
        sa.Column("query", sa.Text(), nullable=False, comment=OLD_COMMENTS["query"]),
        sa.Column("mode", sa.String(length=16), nullable=False, comment=OLD_COMMENTS["mode"]),
        sa.Column("top_k", sa.Integer(), nullable=False, comment=OLD_COMMENTS["top_k"]),
        sa.Column("result_count", sa.Integer(), nullable=False, comment=OLD_COMMENTS["result_count"]),
        sa.Column("took_ms", sa.Integer(), nullable=False, comment=OLD_COMMENTS["took_ms"]),
        sa.Column("status", sa.String(length=16), nullable=False, comment=OLD_COMMENTS["status"]),
        sa.Column("error_code", sa.String(length=64), nullable=True, comment=OLD_COMMENTS["error_code"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_retrieval_log")),
        comment="检索记录：每次调用召回接口或召回测试的情况，按配置的天数保留",
    )
    op.create_index("ix_retrieval_log_account_id", "retrieval_log", ["account_id"], unique=False)
    op.create_index("ix_retrieval_log_created_at", "retrieval_log", ["created_at"], unique=False)
    # 汇总字段搬回；新增的字段和详情、切片快照丢弃
    op.execute(f"INSERT INTO retrieval_log ({SUMMARY_FIELDS}) SELECT {SUMMARY_FIELDS} FROM retrieval_log_new")
    op.execute("DROP TABLE retrieval_log_new")  # 分区随主表一起删除
    op.execute("DROP TABLE retrieval_log_detail")
    op.execute("DROP TABLE retrieval_log_hit")
