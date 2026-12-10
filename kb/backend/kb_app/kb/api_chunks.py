"""切片的手工维护：修改正文、停用启用、新增、删除。

父子分段的文档，父段和子段都可以维护（设计文档 22.7 节）：
- 父段不进 Milvus，改父段只影响它的子段：改正文时可以按新正文重新生成子段，停用启用时子段跟着变。
- 子段进 Milvus，和通用切片一样维护；父段的最后一个子段不能删。

可以维护两种切片：
- 已入库的（文档状态为「可用」）：修改立刻同步到 Milvus，下一次检索就生效。
- 待确认的（文档状态为「待确认」）：只改数据库，确认入库时按改过的内容处理。
文档在解析中、向量化中，或已入库但正在准备新版本时，不能维护切片。
"""

import logging
from typing import Any

from fastapi import APIRouter
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from kb_app.audit.service import log_operation
from kb_app.authclient import LEVEL_EDIT, Account, CurrentAccount, Db
from kb_app.common.db import deleted_values, new_id
from kb_app.common.errors import AppError
from kb_app.kb.api_documents import chunk_out, get_document
from kb_app.kb.ingest import vector_store
from kb_app.kb.ingest.chunking import PARENT_CHILD, ChunkConfig, clean_text, split_text
from kb_app.kb.ingest.tasks import child_chunks, index_metadata
from kb_app.kb.models import (
    DOC_PENDING_CONFIRM,
    DOC_READY,
    KIND_CHILD,
    KIND_CHUNK,
    KIND_PARENT,
    ORIGIN_MANUAL,
    SYNC_PENDING,
    SYNC_SYNCED,
    Chunk,
    Document,
    KnowledgeBase,
)
from kb_app.kb.schemas import ChunkCreateIn, ChunkOut, ChunkUpdateIn
from kb_app.modelhub.embedding import EmbeddingError, embed_texts
from kb_app.modelhub.service import spec_for

logger = logging.getLogger(__name__)
router = APIRouter(tags=["切片"])

ACTIVE = "active"
PENDING = "pending"
_LOG_TEXT_LIMIT = 500


def _scope(doc: Document, generation: int) -> str:
    """这个版本的切片现在能不能维护；能的话是已入库的还是待确认的。"""
    if doc.status == DOC_READY and generation == doc.generation:
        return ACTIVE
    if doc.status == DOC_PENDING_CONFIRM and generation == doc.generation + 1:
        return PENDING
    if doc.status == DOC_PENDING_CONFIRM:
        raise AppError(
            409,
            "INVALID_STATUS",
            "这份文档正在准备新版本，已入库的切片暂时不能修改；请先确认入库或取消新版本",
        )
    raise AppError(409, "INVALID_STATUS", "文档正在处理或处理失败，暂时不能修改切片", {"status": doc.status})


def _load(db: Session, account: Account, chunk_id: str) -> tuple[Chunk, Document, KnowledgeBase, str]:
    chunk = db.get(Chunk, chunk_id)
    if chunk is None:
        raise AppError(404, "NOT_FOUND", "切片不存在")
    try:
        doc, kb = get_document(db, account, chunk.doc_id, LEVEL_EDIT)
    except AppError as exc:
        if exc.status == 404:
            raise AppError(404, "NOT_FOUND", "切片不存在") from exc
        raise
    return chunk, doc, kb, _scope(doc, chunk.generation)


def _clean(content: str) -> str:
    content = clean_text(content).strip()
    if not vector_store.search_tokens(content):
        raise AppError(400, "INVALID_PARAM", "切片正文没有可检索的内容")
    return content


def _vectors(db: Session, kb: KnowledgeBase, doc: Document, chunks: list[Chunk]) -> list[list[float]]:
    if not chunks:
        return []
    try:
        spec = spec_for(db, kb.embedding_model_id)
        return embed_texts(
            [vector_store.embedding_text(doc.name, c.meta.get("heading_path"), c.content) for c in chunks],
            spec,
        )
    except EmbeddingError as exc:
        logger.warning("切片向量化失败：%s", exc)
        raise AppError(503, "EMBEDDING_UNAVAILABLE", f"向量模型暂时不能调用，修改未保存：{exc}") from exc


def _milvus(action, db: Session) -> None:
    """执行一次对 Milvus 的写入。失败时回滚数据库里尚未提交的修改，两边保持一致。"""
    try:
        action()
    except Exception as exc:
        db.rollback()
        logger.exception("写入向量库失败")
        raise AppError(503, "VECTOR_STORE_UNAVAILABLE", "向量库暂时不可用，修改未保存") from exc


def _parent_enabled(db: Session, chunk: Chunk) -> bool:
    return (
        bool(db.scalar(select(Chunk.enabled).where(Chunk.id == chunk.parent_id))) if chunk.parent_id else True
    )


def _rows(
    db: Session, kb: KnowledgeBase, doc: Document, chunks: list[Chunk], parent_enabled: bool
) -> list[dict]:
    """要写进 Milvus 的整行（含向量）。chunks 是通用切片或同一父段下的子段。"""
    return [
        vector_store.build_row(
            chunk_id=c.id,
            doc_id=doc.id,
            seq=c.seq,
            content=c.content,
            doc_name=doc.name,
            metadata=index_metadata(c),
            enabled=c.enabled and parent_enabled and doc.enabled,
            vector=vector,
        )
        for c, vector in zip(chunks, _vectors(db, kb, doc, chunks), strict=True)
    ]


def _siblings(doc: Document, generation: int, parent_id: str | None):
    """同一层的切片：通用切片和父段是文档的顶层，子段是同一父段下的。"""
    level = Chunk.parent_id == parent_id if parent_id else Chunk.parent_id.is_(None)
    return select(Chunk).where(Chunk.doc_id == doc.id, Chunk.generation == generation, level)


def _shift(
    db: Session, doc: Document, generation: int, parent_id: str | None, from_seq: int, delta: int
) -> list[dict[str, Any]]:
    """把同一层里序号不小于 from_seq 的切片整体前移或后移，返回 Milvus 中需要更新序号的（父段不在 Milvus）。"""
    moved = list(db.scalars(_siblings(doc, generation, parent_id).where(Chunk.seq >= from_seq)))
    for chunk in moved:
        chunk.seq += delta
    return [{"chunk_id": c.id, "seq": c.seq} for c in moved if c.kind != KIND_PARENT]


def _children(db: Session, parent: Chunk) -> list[Chunk]:
    return list(db.scalars(select(Chunk).where(Chunk.parent_id == parent.id).order_by(Chunk.seq)))


def _split_children(doc: Document, content: str) -> list[str]:
    config = ChunkConfig.model_validate(doc.chunk_config)
    texts = split_text(content, config.child_separator, config.child_max_length)
    if not texts:
        raise AppError(400, "INVALID_PARAM", "按子段规则切不出有内容的子段")
    return texts


def _regenerate_children(
    db: Session, kb: KnowledgeBase, doc: Document, parent: Chunk, scope: str, discard_edits: bool
) -> list[str]:
    """按父段的新正文重新切出子段，旧子段整体替换。返回被替换掉的旧子段编号。"""
    old = _children(db, parent)
    edited = sum(c.is_edited or c.origin == ORIGIN_MANUAL for c in old)
    if edited and not discard_edits:
        raise AppError(
            409,
            "EDITS_WILL_BE_LOST",
            f"这个父段下有 {edited} 个手工修改或新增的子段，重新生成后它们将被覆盖。确认要继续请勾选「丢弃手工修改」",
            {"edited_chunks": edited},
        )
    new = child_chunks(parent, _split_children(doc, parent.content))
    old_ids = [c.id for c in old]
    db.execute(delete(Chunk).where(Chunk.id.in_(old_ids)))
    db.add_all(new)
    db.flush()
    if scope == ACTIVE:
        rows = _rows(db, kb, doc, new, parent.enabled)

        def write() -> None:
            vector_store.delete_chunks(kb.collection_name, old_ids)
            vector_store.insert_rows(kb.collection_name, rows)

        _milvus(write, db)
        for c in new:
            c.sync_status = SYNC_SYNCED
    return old_ids


@router.patch(
    "/chunks/{chunk_id}",
    response_model=ChunkOut,
    summary="修改切片正文，或停用、启用切片",
    description="父段：改正文时 regenerate_children 为真（默认）则按新正文重新生成子段，覆盖手工改过的子段前要求确认；"
    "停用、启用父段时子段跟着变，启用后各子段恢复自己的状态。",
)
def update_chunk(chunk_id: str, body: ChunkUpdateIn, account: CurrentAccount, db: Db) -> ChunkOut:
    chunk, doc, kb, scope = _load(db, account, chunk_id)
    detail: dict[str, Any] = {"document": doc.name, "seq": chunk.seq, "kind": chunk.kind}

    content_changed = body.content is not None and _clean(body.content) != chunk.content
    enabled_changed = body.enabled is not None and body.enabled != chunk.enabled
    if not (content_changed or enabled_changed):
        return _out(db, chunk)

    if content_changed:
        assert body.content is not None
        new_content = _clean(body.content)
        detail["before"] = chunk.content[:_LOG_TEXT_LIMIT]
        detail["after"] = new_content[:_LOG_TEXT_LIMIT]
        chunk.content = new_content
        chunk.char_count = len(new_content)
        chunk.is_edited = True
    if enabled_changed:
        assert body.enabled is not None
        detail["enabled"] = body.enabled
        chunk.enabled = body.enabled
    chunk.updated_by = account.id

    if chunk.kind == KIND_PARENT:
        regenerated = content_changed and body.regenerate_children
        if regenerated:
            detail["regenerated_children"] = len(
                _regenerate_children(db, kb, doc, chunk, scope, body.discard_edits)
            )
        if enabled_changed and scope == ACTIVE:
            # 子段在 Milvus 里的启用状态跟着父段；新生成的子段已按父段状态写入
            fields = [
                {"chunk_id": c.id, "enabled": c.enabled and chunk.enabled and doc.enabled}
                for c in _children(db, chunk)
            ]
            _milvus(lambda: vector_store.update_fields(kb.collection_name, fields), db)
    elif scope == ACTIVE:
        parent_enabled = _parent_enabled(db, chunk)
        if content_changed:
            # 正文变了要重新向量化，整行覆盖
            rows = _rows(db, kb, doc, [chunk], parent_enabled)
            _milvus(lambda: vector_store.upsert_rows(kb.collection_name, rows), db)
        else:
            fields = [{"chunk_id": chunk.id, "enabled": chunk.enabled and parent_enabled and doc.enabled}]
            _milvus(lambda: vector_store.update_fields(kb.collection_name, fields), db)
        chunk.sync_status = SYNC_SYNCED
    log_operation(db, account.id, "chunk.update", "chunk", chunk.id, kb_id=kb.id, detail=detail)
    db.commit()
    return _out(db, chunk)


def _out(db: Session, chunk: Chunk) -> ChunkOut:
    return chunk_out(chunk, _children(db, chunk) if chunk.kind == KIND_PARENT else None)


@router.post(
    "/documents/{doc_id}/chunks",
    response_model=ChunkOut,
    summary="手工新增一个切片",
    description="通用分段：新增切片。父子分段：不填 parent_id 时新增父段，并按子段规则自动切出子段；"
    "填 parent_id 时在该父段下新增子段。",
)
def create_chunk(doc_id: str, body: ChunkCreateIn, account: CurrentAccount, db: Db) -> ChunkOut:
    doc, kb = get_document(db, account, doc_id, LEVEL_EDIT)
    # 文档待确认时加到正在准备的版本里，否则加到已入库的版本里
    generation = doc.generation + 1 if doc.status == DOC_PENDING_CONFIRM else doc.generation
    scope = _scope(doc, generation)
    content = _clean(body.content)
    parent_child = doc.chunk_config.get("mode") == PARENT_CHILD

    parent: Chunk | None = None
    if body.parent_id:
        parent = db.get(Chunk, body.parent_id)
        if (
            parent is None
            or parent.doc_id != doc.id
            or parent.generation != generation
            or parent.kind != KIND_PARENT
        ):
            raise AppError(404, "NOT_FOUND", "父段不存在")
    kind = KIND_CHILD if parent else (KIND_PARENT if parent_child else KIND_CHUNK)
    parent_id = parent.id if parent else None

    count = db.scalar(select(func.count()).select_from(_siblings(doc, generation, parent_id).subquery())) or 0
    position = count if body.position is None else min(body.position, count)
    moved = _shift(db, doc, generation, parent_id, position, +1)
    chunk = Chunk(
        id=new_id(),
        kb_id=kb.id,
        doc_id=doc.id,
        generation=generation,
        kind=kind,
        parent_id=parent_id,
        seq=position,
        content=content,
        char_count=len(content),
        enabled=True,
        is_edited=False,
        origin=ORIGIN_MANUAL,
        meta={"tags": doc.tags},
        sync_status=SYNC_PENDING,
        updated_by=account.id,
    )
    db.add(chunk)
    db.flush()
    children = child_chunks(chunk, _split_children(doc, content)) if kind == KIND_PARENT else []
    db.add_all(children)
    db.flush()
    if kind != KIND_CHILD:
        doc.chunk_count = count + 1

    if scope == ACTIVE:
        indexed = children if kind == KIND_PARENT else [chunk]
        rows = _rows(db, kb, doc, indexed, parent.enabled if parent else True)

        def write() -> None:
            vector_store.insert_rows(kb.collection_name, rows)
            if moved:
                vector_store.update_fields(kb.collection_name, moved)

        _milvus(write, db)
        for c in [chunk, *children]:
            c.sync_status = SYNC_SYNCED
    log_operation(
        db,
        account.id,
        "chunk.create",
        "chunk",
        chunk.id,
        kb_id=kb.id,
        detail={"document": doc.name, "seq": position, "kind": kind, "content": content[:_LOG_TEXT_LIMIT]},
    )
    db.commit()
    return _out(db, chunk)


@router.delete(
    "/chunks/{chunk_id}",
    summary="删除切片：标记删除，向量库中的数据移除；界面上不能恢复",
    description="删除父段时连同子段一起删除。文档的最后一个切片（父段）、父段的最后一个子段不能删。",
)
def delete_chunk(chunk_id: str, account: CurrentAccount, db: Db) -> dict:
    chunk, doc, kb, scope = _load(db, account, chunk_id)
    others = _siblings(doc, chunk.generation, chunk.parent_id).where(Chunk.id != chunk.id)
    remaining = db.scalar(select(func.count()).select_from(others.subquery())) or 0
    if remaining == 0 and chunk.kind == KIND_CHILD:
        raise AppError(400, "LAST_CHILD", "这是父段的最后一个子段，不能删除；不需要这段内容请删除父段")
    if remaining == 0:
        raise AppError(400, "LAST_CHUNK", "这是文档的最后一个切片，不能删除；不需要这份文档请直接删除文档")

    detail = {
        "document": doc.name,
        "seq": chunk.seq,
        "kind": chunk.kind,
        "content": chunk.content[:_LOG_TEXT_LIMIT],
    }
    removed_ids = [c.id for c in _children(db, chunk)] if chunk.kind == KIND_PARENT else [chunk.id]
    removed_id, removed_seq, generation, parent_id, kind = (
        chunk.id,
        chunk.seq,
        chunk.generation,
        chunk.parent_id,
        chunk.kind,
    )
    db.execute(
        update(Chunk)
        .where(or_(Chunk.id == chunk.id, Chunk.parent_id == chunk.id), Chunk.deleted_at.is_(None))
        .values(**deleted_values())
    )
    db.flush()
    db.expire_all()
    moved = _shift(db, doc, generation, parent_id, removed_seq + 1, -1)
    if kind != KIND_CHILD:
        doc.chunk_count = remaining

    if scope == ACTIVE:

        def write() -> None:
            vector_store.delete_chunks(kb.collection_name, removed_ids)
            if moved:
                vector_store.update_fields(kb.collection_name, moved)

        _milvus(write, db)
    log_operation(db, account.id, "chunk.delete", "chunk", removed_id, kb_id=kb.id, detail=detail)
    db.commit()
    return {"removed": len(removed_ids) + (1 if kind == KIND_PARENT else 0)}
