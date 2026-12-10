"""文档处理的后台任务：解析与切分、向量化与入库、重建索引、删除知识库。

每个任务自己捕获异常并把失败原因写回文档，不依赖队列的失败记录。
"""

import logging

from sqlalchemy import delete, func, select, update

from kb_app import authclient as auth
from kb_app.audit.service import log_operation
from kb_app.common.clients import enqueue
from kb_app.common.db import SessionLocal, new_id
from kb_app.kb.ingest import storage, vector_store
from kb_app.kb.ingest.chunking import ChunkConfig, ChunkingError, Draft, chunk_text
from kb_app.kb.ingest.parsers import ParseError, parse_file
from kb_app.kb.models import (
    DOC_EMBEDDING,
    DOC_FAILED,
    DOC_PARSING,
    DOC_PENDING_CONFIRM,
    DOC_READY,
    KB_ACTIVE,
    KB_REBUILDING,
    KIND_CHILD,
    KIND_CHUNK,
    KIND_PARENT,
    STAGE_EMBED,
    STAGE_PARSE,
    SYNC_FAILED,
    SYNC_SYNCED,
    Chunk,
    Document,
    KnowledgeBase,
)
from kb_app.kb.permissions import RESOURCE_TYPE
from kb_app.kb.retrieval.detail import purge_snippets
from kb_app.modelhub.embedding import EmbeddingError, embed_texts
from kb_app.modelhub.service import spec_for

logger = logging.getLogger(__name__)


def _fail(doc_id: str, stage: str, message: str) -> None:
    with SessionLocal() as db:
        db.execute(
            update(Document)
            .where(Document.id == doc_id)
            .values(status=DOC_FAILED, failed_stage=stage, error_message=message[:2000])
        )
        db.commit()
    logger.warning("文档 %s 处理失败（%s）：%s", doc_id, stage, message)


def parse_document(doc_id: str) -> None:
    """解析文件并切分，切片写入数据库。之后等待人工确认，或直接进入向量化。"""
    try:
        _parse_document(doc_id)
    except (ParseError, ChunkingError) as exc:
        _fail(doc_id, STAGE_PARSE, str(exc))
    except Exception as exc:
        logger.exception("解析文档 %s 时出现未预料的错误", doc_id)
        _fail(doc_id, STAGE_PARSE, f"解析时出现内部错误：{type(exc).__name__}")


def _parse_document(doc_id: str) -> None:
    with SessionLocal() as db:
        doc = db.get(Document, doc_id)
        if doc is None or doc.status != DOC_PARSING:
            logger.info("文档 %s 不存在或不在解析状态，跳过", doc_id)
            return
        data = storage.get_file(doc.pending_storage_key or doc.storage_key)
        text = parse_file((doc.pending_info or {}).get("file_type", doc.file_type), data)
        config = ChunkConfig.model_validate(doc.chunk_config)
        drafts = chunk_text(text, config)

        target = doc.generation + 1
        db.execute(delete(Chunk).where(Chunk.doc_id == doc.id, Chunk.generation == target))
        db.add_all(build_chunks(doc, target, drafts))
        doc.chunk_config = config.stored()
        doc.chunk_count = len(drafts)
        doc.failed_stage = None
        doc.error_message = None
        doc.status = DOC_EMBEDDING if doc.auto_confirm else DOC_PENDING_CONFIRM
        auto = doc.auto_confirm
        db.commit()
        logger.info("文档 %s 解析完成，切片 %s 个，切分方式 %s", doc_id, len(drafts), config.mode)
    if auto:
        enqueue(embed_document, doc_id)


def build_chunks(doc: Document, generation: int, drafts: list[Draft], start: int = 0) -> list[Chunk]:
    """把切分结果变成切片行。父子分段时每个父段后面跟着它的子段。"""
    rows: list[Chunk] = []
    for seq, draft in enumerate(drafts, start=start):
        top = Chunk(
            id=new_id(),
            kb_id=doc.kb_id,
            doc_id=doc.id,
            generation=generation,
            kind=KIND_PARENT if draft.children else KIND_CHUNK,
            seq=seq,
            content=draft.content,
            char_count=len(draft.content),
            meta={"tags": doc.tags},
        )
        rows.append(top)
        rows.extend(child_chunks(top, draft.children))
    return rows


def child_chunks(parent: Chunk, texts: list[str]) -> list[Chunk]:
    return [
        Chunk(
            id=new_id(),
            kb_id=parent.kb_id,
            doc_id=parent.doc_id,
            generation=parent.generation,
            kind=KIND_CHILD,
            parent_id=parent.id,
            seq=seq,
            content=text,
            char_count=len(text),
            meta=dict(parent.meta),
        )
        for seq, text in enumerate(texts)
    ]


def indexed_chunks(chunks: list[Chunk]) -> list[tuple[Chunk, bool]]:
    """要写进 Milvus 的切片及其在 Milvus 里的启用状态（不含文档的启停）。

    父段不进 Milvus；子段要自己和父段都启用才能被检索到（设计文档 22.5 节）。
    """
    parent_enabled = {c.id: c.enabled for c in chunks if c.kind == KIND_PARENT}
    return [(c, c.enabled and parent_enabled.get(c.parent_id, True)) for c in chunks if c.kind != KIND_PARENT]


def index_metadata(chunk: Chunk) -> dict:
    """写进 Milvus 的元数据。子段带上父段编号，检索时据此合并成父段。"""
    return {**chunk.meta, "parent_id": chunk.parent_id} if chunk.parent_id else chunk.meta


def embed_document(doc_id: str) -> None:
    """把准备好的切片向量化并写入 Milvus，成功后新版本生效。"""
    try:
        _embed_document(doc_id)
    except EmbeddingError as exc:
        _fail(doc_id, STAGE_EMBED, str(exc))
    except Exception as exc:
        logger.exception("文档 %s 向量化入库时出现未预料的错误", doc_id)
        _fail(doc_id, STAGE_EMBED, f"向量化入库时出现内部错误：{type(exc).__name__}")


def _embed_document(doc_id: str) -> None:
    with SessionLocal() as db:
        doc = db.get(Document, doc_id)
        if doc is None or doc.status != DOC_EMBEDDING:
            logger.info("文档 %s 不存在或不在向量化状态，跳过", doc_id)
            return
        kb = db.get(KnowledgeBase, doc.kb_id)
        assert kb is not None
        target = doc.generation + 1
        # 替换文档时，新版本用新文件名作为上下文
        doc_name = (doc.pending_info or {}).get("name", doc.name)
        chunks = list(
            db.scalars(
                select(Chunk).where(Chunk.doc_id == doc.id, Chunk.generation == target).order_by(Chunk.seq)
            )
        )
        if not chunks:
            raise EmbeddingError("没有可入库的切片，请重新切分")

        indexed = indexed_chunks(chunks)
        spec = spec_for(db, kb.embedding_model_id)
        vectors = embed_texts(
            [
                vector_store.embedding_text(doc_name, c.meta.get("heading_path"), c.content)
                for c, _ in indexed
            ],
            spec,
        )
        rows = [
            vector_store.build_row(
                chunk_id=c.id,
                doc_id=doc.id,
                seq=c.seq,
                content=c.content,
                doc_name=doc_name,
                metadata=index_metadata(c),
                enabled=enabled and doc.enabled,
                vector=vector,
            )
            for (c, enabled), vector in zip(indexed, vectors, strict=True)
        ]
        new_ids = [c.id for c in chunks]
        old_ids = list(
            db.scalars(select(Chunk.id).where(Chunk.doc_id == doc.id, Chunk.generation == doc.generation))
        )
        try:
            # 重试时可能已经写入过一部分，先清掉再写，避免重复
            vector_store.delete_chunks(kb.collection_name, new_ids)
            vector_store.insert_rows(kb.collection_name, rows)
        except Exception:
            vector_store.delete_chunks(kb.collection_name, new_ids)
            raise

        # 新版本已可检索，再清理旧版本
        if old_ids:
            vector_store.delete_chunks(kb.collection_name, old_ids)
            db.execute(delete(Chunk).where(Chunk.id.in_(old_ids)))
        db.execute(update(Chunk).where(Chunk.id.in_(new_ids)).values(sync_status=SYNC_SYNCED))
        old_key = doc.storage_key if doc.pending_storage_key else None
        if doc.pending_storage_key:
            doc.storage_key, doc.pending_storage_key = doc.pending_storage_key, None
        if doc.pending_info:
            for field in ("name", "file_type", "file_size", "sha256"):
                setattr(doc, field, doc.pending_info[field])
            doc.pending_info = None
        doc.generation = target
        doc.active_chunk_config = None
        doc.chunk_count = sum(c.kind != KIND_CHILD for c in chunks)
        doc.status = DOC_READY
        doc.failed_stage = None
        doc.error_message = None
        db.commit()
        logger.info("文档 %s 入库完成，切片 %s 个（含子段）", doc_id, len(chunks))
    if old_key:
        try:
            storage.remove_file(old_key)
        except Exception as exc:
            logger.warning("删除旧文件 %s 失败，不影响使用：%s", old_key, exc)


def delete_knowledge_base(kb_id: str, purge_by: str | None = None) -> None:
    """删除知识库的全部数据：Milvus 集合、原始文件、切片、文档、授权、知识库本身。

    purge_by 是要求彻底清除检索记录摘要的账号；为空时检索记录不动，详情页显示「文档已删除」。
    """
    with SessionLocal() as db:
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None:
            return
        # 先让认证服务忘掉它（同时清掉授权和密钥范围）。认证服务不可用时任务失败，知识库停在「删除中」，
        # 由中断恢复重新执行
        auth.forget_resource(RESOURCE_TYPE, kb_id)
        vector_store.drop_collection(kb.collection_name)
        removed_files = storage.remove_prefix(f"kb/{kb_id}/")
        documents = db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id))
        db.execute(delete(Chunk).where(Chunk.kb_id == kb_id))
        db.execute(delete(Document).where(Document.kb_id == kb_id))
        if purge_by:
            purged = purge_snippets(db, kb_id=kb_id)
            log_operation(
                db,
                purge_by,
                "kb.purge_retrieval",
                "knowledge_base",
                kb_id,
                kb_id=kb_id,
                detail={"name": kb.name, "rows": purged},
            )
        db.delete(kb)
        db.commit()
        logger.info("知识库 %s 已删除：文档 %s 个，文件 %s 个", kb_id, documents, removed_files)


def rebuild_knowledge_base(kb_id: str) -> None:
    """重建索引：按数据库里的切片重新生成整个 Milvus 集合。

    用于更换向量模型、调整集合结构，或 Milvus 数据损坏之后的恢复。只处理已入库的版本，
    正在准备中的新版本不受影响。
    """
    with SessionLocal() as db:
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None or kb.status != KB_REBUILDING:
            logger.info("知识库 %s 不存在或不在重建状态，跳过", kb_id)
            return
        active = (
            select(Chunk, Document.name, Document.enabled)
            .join(Document, Document.id == Chunk.doc_id)
            .where(Chunk.kb_id == kb_id, Chunk.generation == Document.generation)
            .order_by(Chunk.doc_id, Chunk.seq)
        )
        rows = db.execute(active).all()
        chunk_ids = [chunk.id for chunk, _, _ in rows]
        # 父段不进 Milvus；子段的启用状态同时看父段
        parent_enabled = {c.id: c.enabled for c, _, _ in rows if c.kind == KIND_PARENT}
        rows = [
            (c, name, doc_enabled and c.enabled and parent_enabled.get(c.parent_id, True))
            for c, name, doc_enabled in rows
            if c.kind != KIND_PARENT
        ]
        try:
            # 先确认模型能用，再删旧集合：模型不可用时不要把现有数据先删掉
            spec = spec_for(db, kb.embedding_model_id)
            if rows:
                embed_texts([vector_store.embedding_text(rows[0][1], None, rows[0][0].content)], spec)
            vector_store.drop_collection(kb.collection_name)
            vector_store.create_collection(kb.collection_name, kb.embedding_dim)
            batch = 256
            for start in range(0, len(rows), batch):
                part = rows[start : start + batch]
                vectors = embed_texts(
                    [
                        vector_store.embedding_text(name, c.meta.get("heading_path"), c.content)
                        for c, name, _ in part
                    ],
                    spec,
                )
                vector_store.insert_rows(
                    kb.collection_name,
                    [
                        vector_store.build_row(
                            chunk_id=c.id,
                            doc_id=c.doc_id,
                            seq=c.seq,
                            content=c.content,
                            doc_name=name,
                            metadata=index_metadata(c),
                            enabled=enabled,
                            vector=vector,
                        )
                        for (c, name, enabled), vector in zip(part, vectors, strict=True)
                    ],
                )
        except Exception as exc:
            # 集合可能只写了一部分。保持「重建中」状态，检索会被拒绝，避免返回残缺的结果；
            # 重新发起重建即可。
            logger.exception("知识库 %s 重建索引失败", kb_id)
            if chunk_ids:
                db.execute(update(Chunk).where(Chunk.id.in_(chunk_ids)).values(sync_status=SYNC_FAILED))
            kb.rebuild_error = (
                str(exc)[:2000] if isinstance(exc, EmbeddingError) else f"内部错误：{type(exc).__name__}"
            )
            db.commit()
            return
        if chunk_ids:
            db.execute(update(Chunk).where(Chunk.id.in_(chunk_ids)).values(sync_status=SYNC_SYNCED))
        kb.rebuild_error = None
        kb.status = KB_ACTIVE
        db.commit()
        logger.info("知识库 %s 重建索引完成，切片 %s 个", kb_id, len(chunk_ids))
