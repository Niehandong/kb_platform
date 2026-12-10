"""操作日志的查询，在认证服务里（设计文档 20.3 节）。各服务都往 operation_log 写日志，查询统一在这里。
检索记录属于知识库服务，见 kb_app.kb.api_logs。

平台管理员可以查看全部；其他账号必须指定一个自己有「管理」权限的知识库，只能看这个库的。
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth_app.audit.models import OperationLog
from auth_app.auth.access import require_level
from auth_app.auth.deps import CurrentAccount, Db
from auth_app.auth.models import LEVEL_MANAGE, Account
from auth_app.common.errors import AppError

router = APIRouter(tags=["日志"])


class OperationLogOut(BaseModel):
    id: str
    created_at: datetime
    account_id: str | None
    account_name: str
    action: str
    kb_id: str | None
    target_type: str
    target_id: str
    detail: dict[str, Any]


class OperationLogPage(BaseModel):
    total: int
    items: list[OperationLogOut]


def check_scope(db: Session, account: Account, kb_id: str | None) -> None:
    """管理员看全部；其他账号必须指定一个自己有「管理」权限的知识库。"""
    if account.is_admin:
        return
    if not kb_id:
        raise AppError(403, "FORBIDDEN", "请指定一个你有管理权限的知识库")
    require_level(db, account, "kb", kb_id, LEVEL_MANAGE)


def account_names(db: Session, account_ids: set[str | None]) -> dict[str, str]:
    ids = [a for a in account_ids if a]
    if not ids:
        return {}
    return {
        a.id: f"{a.display_name}（{a.username}）"
        for a in db.scalars(select(Account).where(Account.id.in_(ids)))
    }


@router.get("/logs/operations", response_model=OperationLogPage, summary="操作日志")
def list_operations(
    account: CurrentAccount,
    db: Db,
    kb_id: str | None = None,
    account_id: str | None = None,
    action: Annotated[str | None, Query(description="操作类型或其前缀，如 doc 或 chunk.update")] = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> OperationLogPage:
    check_scope(db, account, kb_id)
    query = select(OperationLog)
    if kb_id:
        query = query.where(OperationLog.kb_id == kb_id)
    if account_id:
        query = query.where(OperationLog.account_id == account_id)
    if action:
        escaped = action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(OperationLog.action.like(f"{escaped}%"))
    if start:
        query = query.where(OperationLog.created_at >= start)
    if end:
        query = query.where(OperationLog.created_at < end)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    logs = list(
        db.scalars(
            query.order_by(OperationLog.created_at.desc(), OperationLog.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    names = account_names(db, {log.account_id for log in logs})
    items = [
        OperationLogOut(
            id=log.id,
            created_at=log.created_at,
            account_id=log.account_id,
            account_name=names.get(
                log.account_id or "", "系统" if log.account_id is None else "（已不存在）"
            ),
            action=log.action,
            kb_id=log.kb_id,
            target_type=log.target_type,
            target_id=log.target_id,
            detail=log.detail,
        )
        for log in logs
    ]
    return OperationLogPage(total=total, items=items)
