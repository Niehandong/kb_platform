"""数据库连接与模型基类。"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, MetaData, create_engine, event, func, text
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    ORMExecuteState,
    Session,
    mapped_column,
    sessionmaker,
    with_loader_criteria,
)

from portal_app.config import get_settings

# 统一约束命名，迁移脚本里的名字才稳定
_NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """所有表的基类。每张表必须写 comment，每个字段必须写 comment。"""

    metadata = MetaData(naming_convention=_NAMING)


engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10, max_overflow=20)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """接口使用的数据库会话：请求结束时关闭，出错时回滚。"""
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def new_id() -> str:
    """生成主键：32 位十六进制字符串。"""
    return uuid4().hex


class TimestampMixin:
    """所有表共有的时间字段。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="最后修改时间"
    )


class SoftDeleteMixin:
    """逻辑删除（设计文档 24.3 节）：删除只填 deleted_at，记录保留在库里。

    通过 ORM 的查询自动排除已删除的记录（包括 db.get、join、计数）。确实要连已删除的一起查时，
    给语句加 execution_options(include_deleted=True)，或 db.get(..., execution_options={"include_deleted": True})。
    带名称唯一要求的表用部分唯一索引（只对未删除的记录唯一），已删除的记录不占用名称。
    """

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="删除时间；空表示未删除"
    )


# 部分唯一索引的条件：只对未删除的记录唯一
NOT_DELETED = text("deleted_at IS NULL")


def mark_deleted(*objects: Any) -> None:
    """把对象标记为已删除。不提交。"""
    now = datetime.now(UTC)
    for obj in objects:
        obj.deleted_at = now


def deleted_values() -> dict[str, Any]:
    """批量标记删除时 update(...).values(**deleted_values()) 用。"""
    return {"deleted_at": func.now()}


@event.listens_for(Session, "do_orm_execute")
def _exclude_deleted(state: ORMExecuteState) -> None:
    if (
        state.is_select
        and not state.is_column_load
        and not state.is_relationship_load
        and not state.execution_options.get("include_deleted", False)
    ):
        state.statement = state.statement.options(
            with_loader_criteria(SoftDeleteMixin, lambda cls: cls.deleted_at.is_(None), include_aliases=True)
        )
