"""检索记录的查询。权限规则与操作日志相同：管理员看全部，其他账号只能看自己有「管理」权限的知识库。"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.audit.api import account_names, check_scope
from app.auth.public import CurrentAccount, Db
from app.kb.models import RetrievalLog

router = APIRouter(tags=["日志"])


class RetrievalLogOut(BaseModel):
    id: str
    created_at: datetime
    account_id: str
    account_name: str
    via_api_key: bool
    kb_ids: list[str]
    query: str
    mode: str
    top_k: int
    result_count: int
    took_ms: int
    status: str
    error_code: str | None


class RetrievalLogPage(BaseModel):
    total: int
    items: list[RetrievalLogOut]


@router.get("/logs/retrievals", response_model=RetrievalLogPage, summary="检索记录")
def list_retrievals(
    account: CurrentAccount,
    db: Db,
    kb_id: str | None = None,
    account_id: str | None = None,
    status: Literal["ok", "forbidden", "error"] | None = None,
    keyword: Annotated[str | None, Query(description="查询文本中包含的文字")] = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RetrievalLogPage:
    check_scope(db, account, kb_id)
    query = select(RetrievalLog)
    if kb_id:
        query = query.where(RetrievalLog.kb_ids.contains([kb_id]))
    if account_id:
        query = query.where(RetrievalLog.account_id == account_id)
    if status:
        query = query.where(RetrievalLog.status == status)
    if keyword and keyword.strip():
        escaped = keyword.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(RetrievalLog.query.ilike(f"%{escaped}%"))
    if start:
        query = query.where(RetrievalLog.created_at >= start)
    if end:
        query = query.where(RetrievalLog.created_at < end)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    logs = list(
        db.scalars(
            query.order_by(RetrievalLog.created_at.desc(), RetrievalLog.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    names = account_names(db, {log.account_id for log in logs})
    items = [
        RetrievalLogOut(
            id=log.id,
            created_at=log.created_at,
            account_id=log.account_id,
            account_name=names.get(log.account_id, "（已不存在）"),
            via_api_key=log.api_key_id is not None,
            kb_ids=log.kb_ids,
            query=log.query,
            mode=log.mode,
            top_k=log.top_k,
            result_count=log.result_count,
            took_ms=log.took_ms,
            status=log.status,
            error_code=log.error_code,
        )
        for log in logs
    ]
    return RetrievalLogPage(total=total, items=items)
