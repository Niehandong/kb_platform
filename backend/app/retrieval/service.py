"""基础召回：权限判定、查询文本向量化、在各知识库的集合里检索、跨库合并。

平台只提供取数的原料，不做重排序、问题改写和答案生成，这些由调用的应用决定。
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pymilvus import AnnSearchRequest, RRFRanker
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import RetrievalLog
from app.auth.models import Account
from app.auth.permissions import effective_levels
from app.common.clients import get_milvus
from app.common.db import SessionLocal
from app.common.errors import AppError
from app.ingest.embedding import EmbeddingError, embed_query
from app.modelhub.service import model_problem, spec_for
from app.ingest.vector_store import OUTPUT_FIELDS, tokenize_for_search
from app.kb.models import KB_DELETING, KB_REBUILDING, KnowledgeBase
from app.retrieval.schemas import MAX_KBS, SearchFilter, SearchHit, SearchIn, SearchOut, SkippedKb

logger = logging.getLogger(__name__)

RRF_K = 60
_pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="retrieval")


def search(
    db: Session, account: Account, body: SearchIn, api_key_id: str | None, scope: set[str] | None = None
) -> SearchOut:
    """执行一次检索并写检索记录。被拒绝和出错的请求也会记录。

    scope：密钥限定的知识库，None 表示不限定（等同账号本人的权限）。
    """
    started = time.perf_counter()
    status, error_code, count = "ok", None, 0
    searched: list[str] = list(body.kb_ids or [])
    try:
        result = _search(db, account, body, scope)
        searched = result.kb_ids
        result.took_ms = round((time.perf_counter() - started) * 1000)
        count = len(result.results)
        return result
    except AppError as exc:
        status, error_code = ("forbidden" if exc.status == 403 else "error"), exc.code
        raise
    except Exception:
        status, error_code = "error", "INTERNAL_ERROR"
        raise
    finally:
        _write_log(account.id, api_key_id, body, searched, status, error_code, count, started)


def _write_log(
    account_id: str,
    api_key_id: str | None,
    body: SearchIn,
    kb_ids: list[str],
    status: str,
    error_code: str | None,
    count: int,
    started: float,
) -> None:
    # 用独立的会话写记录：检索失败时也要写，且记录写失败不能影响检索结果
    try:
        with SessionLocal() as log_db:
            log_db.add(
                RetrievalLog(
                    account_id=account_id,
                    api_key_id=api_key_id,
                    kb_ids=kb_ids,
                    query=body.query,
                    mode=body.mode,
                    top_k=body.top_k,
                    result_count=count,
                    took_ms=round((time.perf_counter() - started) * 1000),
                    status=status,
                    error_code=error_code,
                )
            )
            log_db.commit()
    except Exception:
        logger.exception("写检索记录失败")


def _levels(db: Session, account: Account, scope: set[str] | None, kb_ids: list[str] | None = None) -> dict[str, str]:
    """账号的有效权限，再与密钥限定的范围取交集。"""
    levels = effective_levels(db, account, kb_ids)
    return levels if scope is None else {k: v for k, v in levels.items() if k in scope}


def _authorized_kbs(
    db: Session, account: Account, kb_ids: list[str], scope: set[str] | None
) -> list[KnowledgeBase]:
    """只要有一个知识库不存在或无权限，整个请求拒绝，不悄悄跳过。"""
    levels = _levels(db, account, scope, kb_ids)
    kbs = {
        kb.id: kb
        for kb in db.scalars(
            select(KnowledgeBase).where(KnowledgeBase.id.in_(levels), KnowledgeBase.status != KB_DELETING)
        )
    }
    denied = [kb_id for kb_id in kb_ids if kb_id not in kbs]
    if denied:
        # 不存在和无权限返回同样的错误，不泄露知识库是否存在
        raise AppError(403, "KB_FORBIDDEN", "以下知识库不存在或没有权限", {"kb_ids": denied})
    return [kbs[kb_id] for kb_id in kb_ids]


def _unavailable_reason(db: Session, kb: KnowledgeBase, use_vector: bool) -> tuple[str, str] | None:
    """知识库暂时不能按本次方式检索的原因：（错误码，说明）；可以检索时返回 None。"""
    if kb.status == KB_REBUILDING:
        return "KB_REBUILDING", "正在重建索引，暂时不能检索"
    if use_vector:
        problem = model_problem(db, kb.embedding_model_id)
        if problem:
            return "KB_MODEL_UNAVAILABLE", f"不能做向量检索（{problem}），可以改用关键字检索"
    return None


def _resolve_kbs(
    db: Session, account: Account, body: SearchIn, scope: set[str] | None
) -> tuple[list[KnowledgeBase], list[SkippedKb]]:
    """确定本次检索哪些知识库。

    指定了知识库：任何一个不能检索都整体报错，调用方明确要的库不能悄悄少查。
    没有指定：在能访问的全部库里检索，暂时不能检索的跳过并在结果里说明。
    """
    use_vector = body.mode in ("vector", "hybrid")
    if body.kb_ids is not None:
        kbs = _authorized_kbs(db, account, body.kb_ids, scope)
        problems: dict[str, tuple[str, list[str]]] = {}
        for kb in kbs:
            reason = _unavailable_reason(db, kb, use_vector)
            if reason:
                problems.setdefault(reason[0], (reason[1], []))[1].append(kb.id)
        for code, (message, ids) in problems.items():
            raise AppError(409, code, f"以下知识库{message}", {"kb_ids": ids})
        return kbs, []

    levels = _levels(db, account, scope)
    kbs = list(
        db.scalars(
            select(KnowledgeBase)
            .where(KnowledgeBase.id.in_(levels), KnowledgeBase.status != KB_DELETING)
            .order_by(KnowledgeBase.name, KnowledgeBase.id)
        )
    )
    if len(kbs) > MAX_KBS:
        raise AppError(
            400,
            "TOO_MANY_KBS",
            f"这把密钥能访问 {len(kbs)} 个知识库，一次最多检索 {MAX_KBS} 个。"
            "请在请求里用 kb_ids 指定，或给密钥限定知识库",
            {"accessible": len(kbs), "max": MAX_KBS},
        )
    usable, skipped = [], []
    for kb in kbs:
        reason = _unavailable_reason(db, kb, use_vector)
        if reason:
            skipped.append(SkippedKb(kb_id=kb.id, kb_name=kb.name, reason=reason[1]))
        else:
            usable.append(kb)
    return usable, skipped


def build_filter(search_filter: SearchFilter | None) -> str:
    """Milvus 过滤表达式。停用的切片始终排除。"""
    parts = ["enabled == true"]
    if search_filter and search_filter.doc_ids:
        parts.append(f"doc_id in {json.dumps(search_filter.doc_ids)}")
    if search_filter and search_filter.tags:
        for key, value in search_filter.tags.items():
            # 值用 JSON 编码，引号和反斜杠都会被转义；名称的字符范围已在请求校验时限制
            parts.append(f'metadata["tags"]["{key}"] == {json.dumps(value, ensure_ascii=False)}')
    return " and ".join(parts)


def _search(db: Session, account: Account, body: SearchIn, scope: set[str] | None) -> SearchOut:
    kbs, skipped = _resolve_kbs(db, account, body, scope)
    kb_ids = [kb.id for kb in kbs]
    use_vector = body.mode in ("vector", "hybrid")
    if not kbs:
        score_type = {"vector": "cosine", "keyword": "bm25"}.get(body.mode, "rrf")
        return SearchOut(
            mode=body.mode, score_type=score_type, took_ms=0, results=[], kb_ids=[], skipped=skipped  # type: ignore[arg-type]
        )

    # 每个向量模型把查询文本向量化一次；不同知识库可能用不同的模型
    vectors: dict[str, list[float]] = {}
    if use_vector:
        model_ids = list(dict.fromkeys(kb.embedding_model_id for kb in kbs))
        try:
            specs = [spec_for(db, model_id) for model_id in model_ids]
            for model_id, vector in zip(model_ids, _pool.map(lambda s: embed_query(body.query, s), specs), strict=True):
                vectors[model_id] = vector  # type: ignore[index]
        except EmbeddingError as exc:
            logger.warning("查询文本向量化失败：%s", exc)
            raise AppError(503, "EMBEDDING_UNAVAILABLE", "向量模型服务暂时不可用，可改用关键字检索") from exc

    expr = build_filter(body.filter)
    keyword = tokenize_for_search(body.query)
    try:
        per_kb = list(
            _pool.map(lambda kb: _search_one(kb, body, vectors.get(kb.embedding_model_id), keyword, expr), kbs)  # type: ignore[arg-type]
        )
    except Exception as exc:
        logger.exception("在向量库中检索失败")
        raise AppError(503, "VECTOR_STORE_UNAVAILABLE", "向量库暂时不可用") from exc

    if body.mode == "vector" and body.score_threshold is not None:
        # 各库的余弦分数来自各自的模型，阈值在各库内、合并之前生效
        per_kb = [[h for h in hits if h.score >= body.score_threshold] for hits in per_kb]
    same_model = len({kb.embedding_model_id for kb in kbs}) == 1
    hits, score_type = merge(per_kb, body.mode, body.top_k, same_model=same_model)
    return SearchOut(
        mode=body.mode, score_type=score_type, took_ms=0, results=hits, kb_ids=kb_ids, skipped=skipped  # type: ignore[arg-type]
    )


def _search_one(
    kb: KnowledgeBase, body: SearchIn, vector: list[float] | None, keyword: str, expr: str
) -> list[SearchHit]:
    client = get_milvus()
    name = kb.collection_name
    if body.mode == "vector":
        raw = client.search(
            name,
            data=[vector],
            anns_field="dense_vector",
            limit=body.top_k,
            filter=expr,
            output_fields=OUTPUT_FIELDS,
        )
    elif body.mode == "keyword":
        raw = client.search(
            name,
            data=[keyword],
            anns_field="sparse_vector",
            limit=body.top_k,
            filter=expr,
            output_fields=OUTPUT_FIELDS,
        )
    else:
        candidates = max(body.top_k * 2, 20)
        requests = [
            AnnSearchRequest(data=[vector], anns_field="dense_vector", param={}, limit=candidates, expr=expr),
            AnnSearchRequest(
                data=[keyword], anns_field="sparse_vector", param={}, limit=candidates, expr=expr
            ),
        ]
        raw = client.hybrid_search(
            name, requests, ranker=RRFRanker(RRF_K), limit=body.top_k, output_fields=OUTPUT_FIELDS
        )
    return [_to_hit(kb, hit) for hit in raw[0]]


def _to_hit(kb: KnowledgeBase, hit: dict[str, Any]) -> SearchHit:
    entity = hit["entity"]
    metadata = dict(entity.get("metadata") or {})
    doc_name = metadata.pop("doc_name", "")
    return SearchHit(
        chunk_id=entity["chunk_id"],
        kb_id=kb.id,
        kb_name=kb.name,
        doc_id=entity["doc_id"],
        doc_name=doc_name,
        seq=entity["seq"],
        content=entity["content"],
        score=float(hit["distance"]),
        metadata=metadata,
    )


def merge(
    per_kb: list[list[SearchHit]], mode: str, top_k: int, same_model: bool = True
) -> tuple[list[SearchHit], str]:
    """合并各知识库的结果，返回（结果，分数类型）。

    - 只检索一个库：保持 Milvus 给出的顺序和分数。
    - 向量检索且各库用同一个向量模型：余弦相似度可以直接比较，按分数合并。
    - 其余情况（关键字或融合检索；或向量检索但各库的向量模型不同）：分数不能直接比较，
      改为按各库内的名次合并——每个库的第 1 名同等重要，然后是各库的第 2 名，依此类推。
      同名次之间按知识库的先后顺序排列。
    """
    if mode == "vector" and (same_model or len(per_kb) == 1):
        hits = sorted((h for hits in per_kb for h in hits), key=lambda h: h.score, reverse=True)
        return hits[:top_k], "cosine"
    if len(per_kb) == 1:
        return per_kb[0][:top_k], "bm25" if mode == "keyword" else "rrf"

    merged: list[SearchHit] = []
    for rank in range(max((len(hits) for hits in per_kb), default=0)):
        for hits in per_kb:
            if rank < len(hits):
                merged.append(hits[rank].model_copy(update={"score": 1 / (RRF_K + rank + 1)}))
    return merged[:top_k], "rrf"
