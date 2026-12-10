"""检索记录的查询（设计文档 17.6.2、17.6.3 节）。

列表：管理员看全部；其他账号要指定一个自己有「管理」权限的知识库，或者用 mine=true 只看自己发起的，
或者按文档、切片反查（要求对其所在知识库有「管理」权限）。
详情：管理员、发起人、对其中任一知识库有「管理」权限的人可以打开，其他人一律 404；无权查看的知识库按当前权限隐藏。
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select

from kb_app.authclient import (
    LEVEL_MANAGE,
    Account,
    CurrentAccount,
    Db,
    account_names,
    key_names,
    require_level,
)
from kb_app.common.errors import AppError
from kb_app.kb.models import Chunk, Document, KnowledgeBase, RetrievalLog, RetrievalLogHit
from kb_app.kb.retrieval.detail import ChunkState, build_detail, can_open, readable_kbs

router = APIRouter(tags=["日志"])


class RetrievalLogOut(BaseModel):
    id: str
    created_at: datetime
    account_id: str
    account_name: str
    via_api_key: bool
    kb_ids: list[str]
    kb_names: list[str] = Field(
        description="与 kb_ids 一一对应的知识库当前名称；已删除为「（已删除）」，查看人无权读取为「（无权查看）」"
    )
    query: str
    mode: str
    top_k: int
    result_count: int
    took_ms: int
    status: str
    error_code: str | None
    trace_id: str | None
    api_key_name: str | None
    detail_status: str
    failed_stage: str | None
    source: str | None = None
    assistant_id: str | None = None
    conversation_id: str | None = None


class RetrievalChunkOut(BaseModel):
    kb_id: str
    kb_name: str
    doc_id: str
    doc_name: str | None
    seq: int
    snippet: str | None
    content: str | None = Field(default=None, description="切片仍然存在时的当前完整内容；不存在时为空")
    final_rank: int | None
    current: ChunkState


class RetrievalDetailOut(RetrievalLogOut):
    conditions: dict[str, Any] | None
    stages: dict[str, Any] | None
    error: dict[str, Any] | None
    chunks: dict[str, RetrievalChunkOut]
    hidden_kb_count: int


class RetrievalLogPage(BaseModel):
    total: int
    items: list[RetrievalLogOut]


def _hit_kb_ids(db: Db, doc_id: str | None, chunk_id: str | None) -> set[str]:
    """反查对象所在的知识库：先看现存的文档或切片，已删除的再从检索记录的切片摘要里找。"""
    if chunk_id:
        kb_id = db.scalar(select(Chunk.kb_id).where(Chunk.id == chunk_id))
        if kb_id:
            return {kb_id}
        return set(
            db.scalars(select(RetrievalLogHit.kb_id).where(RetrievalLogHit.chunk_id == chunk_id).distinct())
        )
    kb_id = db.scalar(select(Document.kb_id).where(Document.id == doc_id))
    if kb_id:
        return {kb_id}
    return set(db.scalars(select(RetrievalLogHit.kb_id).where(RetrievalLogHit.doc_id == doc_id).distinct()))


def _check_list_scope(
    db: Db, account: Account, kb_id: str | None, mine: bool, doc_id: str | None, chunk_id: str | None
) -> None:
    if mine:
        return
    if (doc_id or chunk_id) and not account.is_admin:
        kb_ids = _hit_kb_ids(db, doc_id, chunk_id)
        if not kb_ids:
            raise AppError(404, "NOT_FOUND", "文档或切片不存在")
        for hit_kb in kb_ids:
            require_level(db, account, "kb", hit_kb, LEVEL_MANAGE)
        return
    # 管理员看全部；其他账号必须指定一个自己有「管理」权限的知识库
    if account.is_admin:
        return
    if not kb_id:
        raise AppError(403, "FORBIDDEN", "请指定一个你有管理权限的知识库")
    require_level(db, account, "kb", kb_id, LEVEL_MANAGE)


def kb_names(db: Db, account: Account, logs: list[RetrievalLog]) -> dict[str, str]:
    """检索记录里出现的知识库编号到显示名称（19.2 节）。"""
    kb_ids = {kb_id for log in logs for kb_id in log.kb_ids or []}
    if not kb_ids:
        return {}
    current = dict(
        db.execute(select(KnowledgeBase.id, KnowledgeBase.name).where(KnowledgeBase.id.in_(kb_ids))).all()
    )
    readable = readable_kbs(db, account, kb_ids)
    names: dict[str, str] = {}
    for kb_id in kb_ids:
        if kb_id not in current:
            names[kb_id] = "（已删除）"
        else:
            names[kb_id] = current[kb_id] if kb_id in readable else "（无权查看）"
    return names


def _log_out(
    log: RetrievalLog, names: dict[str, str], keys: dict[str, str], kbs: dict[str, str]
) -> dict[str, Any]:
    return {
        "id": log.id,
        "created_at": log.created_at,
        "account_id": log.account_id,
        "account_name": names.get(log.account_id, "（已不存在）"),
        "via_api_key": log.api_key_id is not None,
        "kb_ids": log.kb_ids,
        "kb_names": [kbs.get(kb_id, "（已删除）") for kb_id in log.kb_ids or []],
        "query": log.query,
        "mode": log.mode,
        "top_k": log.top_k,
        "result_count": log.result_count,
        "took_ms": log.took_ms,
        "status": log.status,
        "error_code": log.error_code,
        "trace_id": log.trace_id,
        "api_key_name": (keys.get(log.api_key_id, "（已删除）") if log.api_key_id else None),
        "detail_status": log.detail_status,
        "failed_stage": log.failed_stage,
        "source": log.source,
        "assistant_id": log.assistant_id,
        "conversation_id": log.conversation_id,
    }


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
    retrieval_id: Annotated[str | None, Query(description="检索编号，精确查找")] = None,
    trace_id: Annotated[str | None, Query(description="调用方的追踪号，精确匹配")] = None,
    conversation_id: Annotated[str | None, Query(description="门户的会话编号，精确匹配")] = None,
    mine: Annotated[bool, Query(description="只看自己发起的；不要求指定知识库和管理权限")] = False,
    doc_id: Annotated[str | None, Query(description="反查：涉及这个文档的检索")] = None,
    chunk_id: Annotated[str | None, Query(description="反查：涉及这个切片的检索")] = None,
    hit_outcome: Annotated[
        Literal["returned", "not_returned"] | None,
        Query(
            description="与 doc_id / chunk_id 一起用：returned 出现在最终结果中，not_returned 进了某一步但没返回"
        ),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RetrievalLogPage:
    if hit_outcome and not (doc_id or chunk_id):
        raise AppError(400, "INVALID_PARAM", "hit_outcome 需要和 doc_id 或 chunk_id 一起使用")
    _check_list_scope(db, account, kb_id, mine, doc_id, chunk_id)
    query = select(RetrievalLog)
    if mine:
        query = query.where(RetrievalLog.account_id == account.id)
    if kb_id:
        query = query.where(RetrievalLog.kb_ids.contains([kb_id]))
    if account_id:
        query = query.where(RetrievalLog.account_id == account_id)
    if status:
        query = query.where(RetrievalLog.status == status)
    if retrieval_id:
        query = query.where(RetrievalLog.id == retrieval_id)
    if trace_id:
        query = query.where(RetrievalLog.trace_id == trace_id)
    if conversation_id:
        query = query.where(RetrievalLog.conversation_id == conversation_id)
    if doc_id or chunk_id:
        hit = select(RetrievalLogHit.retrieval_id).where(
            RetrievalLogHit.retrieval_id == RetrievalLog.id,
            RetrievalLogHit.created_at == RetrievalLog.created_at,
        )
        if doc_id:
            hit = hit.where(RetrievalLogHit.doc_id == doc_id)
        if chunk_id:
            hit = hit.where(RetrievalLogHit.chunk_id == chunk_id)
        if hit_outcome == "returned":
            hit = hit.where(RetrievalLogHit.final_rank.is_not(None))
        elif hit_outcome == "not_returned":
            hit = hit.where(RetrievalLogHit.final_rank.is_(None))
        query = query.where(exists(hit))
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
    names = account_names(log.account_id for log in logs)
    keys = key_names(log.api_key_id for log in logs)
    kbs = kb_names(db, account, logs)
    return RetrievalLogPage(
        total=total, items=[RetrievalLogOut(**_log_out(log, names, keys, kbs)) for log in logs]
    )


@router.get("/logs/retrievals/{retrieval_id}", response_model=RetrievalDetailOut, summary="检索记录详情")
def get_retrieval(retrieval_id: str, account: CurrentAccount, db: Db) -> RetrievalDetailOut:
    log = db.scalar(select(RetrievalLog).where(RetrievalLog.id == retrieval_id))
    if log is None or not can_open(db, account, log):
        raise AppError(404, "NOT_FOUND", "检索记录不存在")
    names = account_names([log.account_id])
    keys = key_names([log.api_key_id])
    kbs = kb_names(db, account, [log])
    out = {**_log_out(log, names, keys, kbs), **build_detail(db, account, log)}
    # 详情按查看人的权限隐藏了部分知识库，名称跟着隐藏后的 kb_ids 对齐
    out["kb_names"] = [kbs.get(kb_id, "（已删除）") for kb_id in out["kb_ids"]]
    return RetrievalDetailOut(**out)
