"""检索记录三张表的月分区：建立、补建、按保留期删除（设计文档 17.3.4 节）。

- 每月一个分区，按北京时间的自然月划分，分区名 <表名>_pYYYYMM；另有 <表名>_default 兜底，
  保证任何时间的记录都能写入。
- 每日维护确保当前月和之后 2 个月的分区存在。
- 建某月分区时，DEFAULT 分区里如果已有这个月的行（预建分区没跟上），PostgreSQL 不允许直接建：
  在同一个事务里先把这些行移到临时表，建好分区，再插回去。
- 配置了保留天数时，整个月份都早于保留期限的分区卸下并删除，三张表同步处理；不逐行删除。
"""

import logging
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)

TABLES = ("retrieval_log", "retrieval_log_detail", "retrieval_log_hit")
TABLE_TITLES = {
    "retrieval_log": "检索记录",
    "retrieval_log_detail": "检索过程详情",
    "retrieval_log_hit": "检索涉及的切片快照",
}
TZ = ZoneInfo("Asia/Shanghai")
MONTHS_AHEAD = 2
_MONTH_NAME = re.compile(r"_p(\d{4})(\d{2})$")


def month_of(moment: datetime | None = None) -> date:
    """某个时刻所在月份（北京时间）的第一天。"""
    local = (moment or datetime.now(UTC)).astimezone(TZ)
    return date(local.year, local.month, 1)


def add_months(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def month_start(month: date) -> datetime:
    """这个月份开始的时刻（北京时间 0 点）。"""
    return datetime(month.year, month.month, 1, tzinfo=TZ)


def partition_name(table: str, month: date) -> str:
    return f"{table}_p{month:%Y%m}"


def default_name(table: str) -> str:
    return f"{table}_default"


def _literal(moment: datetime) -> str:
    return f"'{moment.isoformat()}'"


def _comment(conn: Connection, target: str, comment: str) -> None:
    # COMMENT ON 不能用绑定参数，只能写字面量
    escaped = comment.replace("'", "''")
    conn.execute(text(f"COMMENT ON {target} IS '{escaped}'"))


def _copy_column_comments(conn: Connection, parent: str, child: str) -> None:
    """分区不继承字段注释，从主表复制过来。"""
    rows = conn.execute(
        text(
            "SELECT a.attname, col_description(a.attrelid, a.attnum) FROM pg_attribute a "
            "WHERE a.attrelid = CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped"
        ),
        {"t": parent},
    ).all()
    for column, comment in rows:
        if comment:
            _comment(conn, f'COLUMN {child}."{column}"', comment)


def create_default(conn: Connection, table: str) -> None:
    name = default_name(table)
    conn.execute(text(f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF {table} DEFAULT"))
    _comment(
        conn,
        f"TABLE {name}",
        f"{TABLE_TITLES[table]}的兜底分区：没有对应月份分区的行落在这里，正常情况下应为空",
    )
    _copy_column_comments(conn, table, name)


def existing_months(conn: Connection, table: str) -> list[date]:
    """已有的月份分区。"""
    names = conn.scalars(
        text(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = CAST(:t AS regclass)"
        ),
        {"t": table},
    ).all()
    months = []
    for name in names:
        m = _MONTH_NAME.search(name)
        if m:
            months.append(date(int(m.group(1)), int(m.group(2)), 1))
    return sorted(months)


def create_month(conn: Connection, table: str, month: date) -> bool:
    """建某个月的分区，已存在时什么都不做。返回是否新建了。"""
    name = partition_name(table, month)
    if conn.scalar(text("SELECT to_regclass(:n)"), {"n": name}) is not None:
        return False
    lo, hi = _literal(month_start(month)), _literal(month_start(add_months(month, 1)))
    in_range = f"created_at >= {lo} AND created_at < {hi}"
    default = default_name(table)
    has_default = conn.scalar(text("SELECT to_regclass(:n)"), {"n": default}) is not None
    stray = has_default and conn.scalar(text(f"SELECT EXISTS (SELECT 1 FROM {default} WHERE {in_range})"))
    if stray:
        # DEFAULT 分区里已有这个月的行：移到临时表，建好分区再插回去（在调用方的同一个事务里）
        logger.warning("%s 的兜底分区里有 %s 月的数据，移入新建的分区", table, f"{month:%Y-%m}")
        conn.execute(text(f"CREATE TEMP TABLE _partition_move AS SELECT * FROM {default} WHERE {in_range}"))
        conn.execute(text(f"DELETE FROM {default} WHERE {in_range}"))
    conn.execute(text(f"CREATE TABLE {name} PARTITION OF {table} FOR VALUES FROM ({lo}) TO ({hi})"))
    _comment(conn, f"TABLE {name}", f"{TABLE_TITLES[table]}的 {month:%Y 年 %m 月}分区")
    _copy_column_comments(conn, table, name)
    if stray:
        conn.execute(text(f"INSERT INTO {table} SELECT * FROM _partition_move"))
        conn.execute(text("DROP TABLE _partition_move"))
    return True


def ensure_partitions(
    conn: Connection, since: date | None = None, months_ahead: int = MONTHS_AHEAD
) -> list[str]:
    """确保从 since（默认当前月）到之后 months_ahead 个月的分区都存在，三张表都建。返回新建的分区名。"""
    current = month_of()
    month = since or current
    created = []
    while month <= add_months(current, months_ahead):
        for table in TABLES:
            if create_month(conn, table, month):
                created.append(partition_name(table, month))
        month = add_months(month, 1)
    return created


def adopt_default_rows(conn: Connection) -> list[str]:
    """兜底分区里有数据时（例如时钟不准写入了没有分区的月份），为这些月份建分区并把数据移过去。返回新建的分区名。"""
    created = []
    for table in TABLES:
        moments = conn.scalars(
            text(
                f"SELECT DISTINCT date_trunc('month', created_at AT TIME ZONE '{TZ.key}') FROM {default_name(table)}"
            )
        ).all()
        for moment in moments:
            month = date(moment.year, moment.month, 1)
            for t in TABLES:
                if create_month(conn, t, month):
                    created.append(partition_name(t, month))
    return created


def drop_expired(conn: Connection, keep_days: int | None, now: datetime | None = None) -> list[str]:
    """删除整个月份都早于保留期限的分区，三张表同步处理。keep_days 为空表示永久保存，什么都不删。"""
    if not keep_days:
        return []
    cutoff = (now or datetime.now(UTC)) - timedelta(days=keep_days)
    dropped = []
    for table in TABLES:
        for month in existing_months(conn, table):
            if month_start(add_months(month, 1)) <= cutoff:
                name = partition_name(table, month)
                conn.execute(text(f"ALTER TABLE {table} DETACH PARTITION {name}"))
                conn.execute(text(f"DROP TABLE {name}"))
                dropped.append(name)
    return dropped


def health(conn: Connection, now: datetime | None = None) -> tuple[list[str], list[str]]:
    """巡检用（设计文档 17.9 节）：返回（缺少下月分区的表，DEFAULT 分区里有数据的表）。"""
    next_month = add_months(month_of(now), 1)
    missing = [t for t in TABLES if next_month not in existing_months(conn, t)]
    crowded = [t for t in TABLES if conn.scalar(text(f"SELECT EXISTS (SELECT 1 FROM {default_name(t)})"))]
    return missing, crowded
