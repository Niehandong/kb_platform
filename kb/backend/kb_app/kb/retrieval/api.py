"""召回接口（/open/v1，密钥鉴权）与管理界面的召回测试（/api/v1，登录凭证鉴权）。"""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kb_app.authclient import Caller, CurrentAccount, Db, KeyCaller
from kb_app.common.errors import AppError
from kb_app.kb.models import KB_DELETING, Chunk, Document, KnowledgeBase
from kb_app.kb.permissions import RESOURCE_TYPE
from kb_app.kb.retrieval import service
from kb_app.kb.retrieval.schemas import (
    NeighborsOut,
    OpenChunkOut,
    OpenKbOut,
    OpenSearchIn,
    SearchIn,
    SearchOut,
    UserSearchIn,
)

open_router = APIRouter(tags=["对外接口"])
console_router = APIRouter(tags=["召回测试"])

MAX_NEIGHBORS = 5


@open_router.post(
    "/retrieval/search",
    response_model=SearchOut,
    summary="检索",
    description="请求体只有 query。在这把密钥能访问的全部知识库中检索（即所属账号当前的权限，密钥限定了知识库时取交集，"
    "最多 20 个），暂时不能检索的跳过并在 skipped 中说明。检索方式为融合检索；知识库设置了重排序模型时会重排序；"
    "返回多少条由各知识库的「召回数量」「返回数量」决定。",
)
def search(body: OpenSearchIn, caller: Caller, db: Db) -> SearchOut:
    params = SearchIn(query=body.query)
    return service.search(db, caller.account, params, caller.key_id, caller.allowed(RESOURCE_TYPE))


@console_router.post(
    "/recall-test", response_model=SearchOut, summary="召回测试：可以指定知识库和检索方式，用于调试"
)
def recall_test(body: SearchIn, account: CurrentAccount, db: Db) -> SearchOut:
    return service.search(db, account, body, None)


@console_router.post(
    "/retrieval/search",
    response_model=SearchOut,
    summary="用用户本人的登录凭证在指定的知识库里检索（门户的助手使用，设计文档 25.5 节）",
    description="kb_ids 必填。没有只读权限或不存在的知识库从范围里剔除，不报错，在 skipped 里说明；"
    "一个可查的都没有时返回 403 KB_FORBIDDEN。检索方式为融合检索，召回数量、重排序按各知识库的设置。"
    "source、assistant_id、conversation_id 写入检索记录。",
)
def user_search(body: UserSearchIn, account: CurrentAccount, db: Db) -> SearchOut:
    params = SearchIn(query=body.query, kb_ids=body.kb_ids, trace_id=body.conversation_id)
    origin = {
        "source": body.source,
        "assistant_id": body.assistant_id,
        "conversation_id": body.conversation_id,
    }
    return service.search(db, account, params, None, lenient=True, origin=origin)


@open_router.get("/knowledge-bases", response_model=list[OpenKbOut], summary="这把密钥可以检索的知识库")
def list_kbs(caller: Caller, db: Db) -> list[OpenKbOut]:
    levels = caller.levels(db, RESOURCE_TYPE)
    if not levels:
        return []
    kbs = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.id.in_(levels), KnowledgeBase.status != KB_DELETING)
        .order_by(KnowledgeBase.name)
    ).all()
    counts = dict(
        db.execute(
            select(Document.kb_id, func.count()).where(Document.kb_id.in_(levels)).group_by(Document.kb_id)
        ).all()
    )
    return [
        OpenKbOut(
            id=kb.id,
            name=kb.name,
            description=kb.description,
            my_level=levels[kb.id],
            document_count=counts.get(kb.id, 0),
        )
        for kb in kbs
    ]


def _require_kb(db: Session, caller: KeyCaller, kb_id: str) -> None:
    kb = db.get(KnowledgeBase, kb_id) if kb_id in caller.levels(db, RESOURCE_TYPE, [kb_id]) else None
    if kb is None or kb.status == KB_DELETING:
        raise AppError(403, "KB_FORBIDDEN", "以下知识库不存在或没有权限", {"kb_ids": [kb_id]})


def _visible_chunks(kb_id: str):
    """可被调用方看到的切片：属于该知识库、所属文档启用、是已入库的版本、切片本身启用。"""
    return (
        select(Chunk, Document.name)
        .join(Document, Document.id == Chunk.doc_id)
        .where(
            Chunk.kb_id == kb_id,
            Chunk.generation == Document.generation,
            Chunk.enabled.is_(True),
            Document.enabled.is_(True),
        )
    )


def _chunk_out(chunk: Chunk, doc_name: str) -> OpenChunkOut:
    return OpenChunkOut(
        chunk_id=chunk.id,
        parent_id=chunk.parent_id,
        kb_id=chunk.kb_id,
        doc_id=chunk.doc_id,
        doc_name=doc_name,
        seq=chunk.seq,
        content=chunk.content,
        metadata=chunk.meta,
    )


def _get_chunk(db: Session, kb_id: str, chunk_id: str) -> tuple[Chunk, str]:
    row = db.execute(_visible_chunks(kb_id).where(Chunk.id == chunk_id)).first()
    # 子段还要所属父段启用
    if row is None or (
        row[0].parent_id and not db.scalar(select(Chunk.enabled).where(Chunk.id == row[0].parent_id))
    ):
        raise AppError(404, "NOT_FOUND", "切片不存在")
    return row[0], row[1]


@open_router.get(
    "/knowledge-bases/{kb_id}/chunks/{chunk_id}", response_model=OpenChunkOut, summary="按切片 ID 取原文"
)
def get_chunk(kb_id: str, chunk_id: str, caller: Caller, db: Db) -> OpenChunkOut:
    _require_kb(db, caller, kb_id)
    return _chunk_out(*_get_chunk(db, kb_id, chunk_id))


@open_router.get(
    "/knowledge-bases/{kb_id}/chunks/{chunk_id}/neighbors",
    response_model=NeighborsOut,
    summary="取同一文档中前后相邻的切片，用于补充上下文",
)
def get_neighbors(
    kb_id: str,
    chunk_id: str,
    caller: Caller,
    db: Db,
    before: Annotated[int, Query(ge=0, le=MAX_NEIGHBORS)] = 1,
    after: Annotated[int, Query(ge=0, le=MAX_NEIGHBORS)] = 1,
) -> NeighborsOut:
    _require_kb(db, caller, kb_id)
    chunk, doc_name = _get_chunk(db, kb_id, chunk_id)
    same_doc = _visible_chunks(kb_id).where(Chunk.doc_id == chunk.doc_id)
    # 父段、通用切片取相邻的同层切片；子段取同一父段内相邻的子段（设计文档 22.6 节）
    same_doc = (
        same_doc.where(Chunk.parent_id == chunk.parent_id)
        if chunk.parent_id
        else same_doc.where(Chunk.parent_id.is_(None))
    )
    # 按序号取紧邻的若干个；中间有停用的切片时跳过它们
    previous = db.execute(
        same_doc.where(Chunk.seq < chunk.seq).order_by(Chunk.seq.desc()).limit(before)
    ).all()
    following = db.execute(same_doc.where(Chunk.seq > chunk.seq).order_by(Chunk.seq).limit(after)).all()
    return NeighborsOut(
        before=[_chunk_out(c, name) for c, name in reversed(previous)],
        chunk=_chunk_out(chunk, doc_name),
        after=[_chunk_out(c, name) for c, name in following],
    )
