"""基础召回：权限判定、查询文本向量化、在各知识库的集合里检索、跨库合并。

平台只提供取数的原料，不做重排序、问题改写和答案生成，这些由调用的应用决定。
"""

import hashlib
import json
import logging
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import public as auth
from app.auth.public import Account
from app.common.clients import get_milvus, get_redis
from app.common.db import SessionLocal
from app.common.errors import AppError
from app.kb.ingest.vector_store import OUTPUT_FIELDS, tokenize_for_search
from app.kb.models import KB_DELETING, KB_REBUILDING, KnowledgeBase, RetrievalLog
from app.kb.permissions import RESOURCE_TYPE
from app.kb.retrieval.schemas import MAX_KBS, SearchFilter, SearchHit, SearchIn, SearchOut, SkippedKb
from app.modelhub.embedding import EmbeddingError, ModelSpec, embed_query
from app.modelhub.models import TYPE_RERANK
from app.modelhub.rerank import rerank
from app.modelhub.service import model_problem, spec_for

logger = logging.getLogger(__name__)

RRF_K = 60
# 重排序前最多召回的候选数；重排序接口按候选数计费、耗时，过多意义不大
RERANK_MAX_CANDIDATES = 100
# 查询向量缓存：同一个模型、同一句查询在这段时间内不再调用向量接口。
# 网关对向量接口有频率限制，应用常会重复问相同的问题（或先后用不同方式检索同一句话）。
QUERY_CACHE_SECONDS = 24 * 3600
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


def _levels(
    db: Session, account: Account, scope: set[str] | None, kb_ids: list[str] | None = None
) -> dict[str, str]:
    """账号的有效权限，再与密钥限定的范围取交集。"""
    if scope is not None:
        kb_ids = list(scope) if kb_ids is None else [k for k in kb_ids if k in scope]
        if not kb_ids:
            return {}
    levels = auth.levels(db, account, RESOURCE_TYPE, kb_ids)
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
            mode=body.mode,
            score_type=score_type,
            took_ms=0,
            results=[],
            kb_ids=[],
            skipped=skipped,  # type: ignore[arg-type]
        )

    # 每个向量模型把查询文本向量化一次；不同知识库可能用不同的模型
    vectors: dict[str, list[float]] = {}
    if use_vector:
        model_ids = list(dict.fromkeys(kb.embedding_model_id for kb in kbs))
        try:
            specs = [spec_for(db, model_id) for model_id in model_ids]
            found = _pool.map(lambda s: query_vector(body.query, s), specs)
            for model_id, vector in zip(model_ids, found, strict=True):
                vectors[model_id] = vector  # type: ignore[index]
        except EmbeddingError as exc:
            logger.warning("查询文本向量化失败：%s", exc)
            raise AppError(503, "EMBEDDING_UNAVAILABLE", "向量模型服务暂时不可用，可改用关键字检索") from exc

    rerankers = {kb.id: kb.rerank_model_id for kb in kbs if kb.rerank_model_id} if body.rerank else {}
    # 要重排序时多召回一些候选，让重排序有挑选余地
    want = rerank_pool_size(body.top_k) if rerankers else body.top_k
    expr = build_filter(body.filter)
    keyword = tokenize_for_search(body.query)
    try:
        per_kb = list(
            _pool.map(
                lambda kb: _search_one(kb, body, vectors.get(kb.embedding_model_id), keyword, expr, want),  # type: ignore[arg-type]
                kbs,
            )
        )
    except Exception as exc:
        logger.exception("在向量库中检索失败")
        raise AppError(503, "VECTOR_STORE_UNAVAILABLE", "向量库暂时不可用") from exc

    if body.mode == "vector" and body.score_threshold is not None:
        # 各库的余弦分数来自各自的模型，阈值在各库内、合并之前生效
        per_kb = [r._replace(dense=[h for h in r.dense if h.score >= body.score_threshold]) for r in per_kb]
    hits, score_type = merge(per_kb, body.mode, want)
    warnings: list[str] = []
    reranked = False
    if rerankers and hits:
        try:
            hits, score_type = rerank_hits(db, body.query, hits, rerankers, body.top_k)
            reranked = True
        except EmbeddingError as exc:
            logger.warning("重排序失败，返回未重排序的结果：%s", exc)
            warnings.append(f"重排序模型暂时不可用，本次结果没有重排序（{exc}）")
    return SearchOut(
        mode=body.mode,
        score_type=score_type,
        reranked=reranked,
        took_ms=0,
        results=hits[: body.top_k],
        kb_ids=kb_ids,
        skipped=skipped,  # type: ignore[arg-type]
        warnings=warnings,
    )


def rerank_pool_size(top_k: int) -> int:
    """重排序前召回的候选数：取多一些，让重排序有挑选余地，但不超过 RERANK_MAX_CANDIDATES。"""
    return min(max(top_k * 3, 30), RERANK_MAX_CANDIDATES)


def rerank_hits(
    db: Session, query: str, hits: list[SearchHit], rerankers: dict[str, str], top_k: int
) -> tuple[list[SearchHit], str]:
    """用各知识库的重排序模型给候选重新排序，返回（结果，分数类型）。

    候选按所属知识库的重排序模型分组（没设置的知识库单独一组，保持原顺序）。只有一组且设置了模型时，
    按重排序分数排序（rerank）；有多组时各组分数不能直接比较，各组排好后按名次融合（rrf）。
    任何一组调用失败都抛出 EmbeddingError，由调用方退回未重排序的结果。
    """
    groups: dict[str | None, list[SearchHit]] = {}
    for hit in hits:
        groups.setdefault(rerankers.get(hit.kb_id), []).append(hit)

    def run(model_id: str | None, group: list[SearchHit]) -> list[SearchHit]:
        if model_id is None:
            return group
        spec = spec_for(db, model_id, TYPE_RERANK)
        scores = rerank(query, [h.content for h in group], spec)
        ranked = sorted(zip(scores, group, strict=True), key=lambda pair: pair[0], reverse=True)
        return [h.model_copy(update={"score": score}) for score, h in ranked]

    ordered = [run(model_id, group) for model_id, group in groups.items()]
    if len(ordered) == 1 and next(iter(groups)) is not None:
        return ordered[0][:top_k], "rerank"
    return _rrf(ordered, top_k), "rrf"


def _cache_key(text: str, spec: ModelSpec) -> str:
    digest = hashlib.sha256(f"{spec.base_url}\n{spec.name}\n{spec.dim}\n{text}".encode()).hexdigest()
    return f"kb_platform:qvec:{spec.model_id}:{digest}"


def query_vector(text: str, spec: ModelSpec) -> list[float]:
    """查询文本的向量，优先取缓存。Redis 不可用时直接调用向量接口。"""
    key = _cache_key(text, spec)
    try:
        cached = get_redis().get(key)
    except Exception:  # noqa: BLE001 缓存不可用不影响检索
        cached = None
    if cached and len(cached) == 4 * spec.dim:
        return list(struct.unpack(f"<{spec.dim}f", cached))
    vector = embed_query(text, spec)
    try:
        get_redis().set(key, struct.pack(f"<{len(vector)}f", *vector), ex=QUERY_CACHE_SECONDS)
    except Exception:  # noqa: BLE001
        logger.warning("写入查询向量缓存失败", exc_info=True)
    return vector


class KbHits(NamedTuple):
    """一个知识库的检索结果：向量一路（余弦分数）和关键字一路（BM25 分数），按本次方式只填需要的。"""

    model_id: str | None
    dense: list[SearchHit]
    sparse: list[SearchHit]


def _search_one(
    kb: KnowledgeBase, body: SearchIn, vector: list[float] | None, keyword: str, expr: str, want: int
) -> KbHits:
    client = get_milvus()
    # 融合检索时每一路多取一些候选，合并后再截取
    limit = want if body.mode != "hybrid" else min(max(want * 2, 20), RERANK_MAX_CANDIDATES * 2)

    def run(data: Any, field: str) -> list[SearchHit]:
        raw = client.search(
            kb.collection_name,
            data=[data],
            anns_field=field,
            limit=limit,
            filter=expr,
            output_fields=OUTPUT_FIELDS,
        )
        return [_to_hit(kb, hit) for hit in raw[0]]

    dense = run(vector, "dense_vector") if body.mode in ("vector", "hybrid") else []
    sparse = run(keyword, "sparse_vector") if body.mode in ("keyword", "hybrid") else []
    return KbHits(kb.embedding_model_id, dense, sparse)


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


def _rrf(lists: list[list[SearchHit]], top_k: int) -> list[SearchHit]:
    """倒数名次融合：每一路里排第 n 的得 1/(RRF_K+n) 分，同一切片在几路里的得分相加。"""
    scores: dict[str, float] = {}
    first: dict[str, SearchHit] = {}
    for hits in lists:
        for rank, hit in enumerate(hits, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1 / (RRF_K + rank)
            first.setdefault(hit.chunk_id, hit)
    ranked = sorted(scores, key=lambda cid: scores[cid], reverse=True)  # 同分时保持先出现的在前
    return [first[cid].model_copy(update={"score": scores[cid]}) for cid in ranked[:top_k]]


def _by_score(hits: list[SearchHit]) -> list[SearchHit]:
    return sorted(hits, key=lambda h: h.score, reverse=True)


def _dense_by_model(per_kb: list[KbHits]) -> list[list[SearchHit]]:
    """向量一路按模型分组：同一个模型的余弦分数可以直接比较，组内按分数合并。"""
    groups: dict[str | None, list[SearchHit]] = {}
    for r in per_kb:
        groups.setdefault(r.model_id, []).extend(r.dense)
    return [_by_score(hits) for hits in groups.values()]


def _sparse_normalized(per_kb: list[KbHits]) -> list[SearchHit]:
    """关键字一路跨库合并：各库的 BM25 分数除以本库最高分再比较。

    BM25 依赖各库自己的词频统计，小库里的词显得更稀有、分数偏高，直接比较会偏向小库。
    """
    hits: list[SearchHit] = []
    for r in per_kb:
        top = r.sparse[0].score if r.sparse and r.sparse[0].score > 0 else 1.0
        hits.extend(h.model_copy(update={"score": h.score / top}) for h in r.sparse)
    return _by_score(hits)


def merge(per_kb: list[KbHits], mode: str, top_k: int) -> tuple[list[SearchHit], str]:
    """合并各知识库的结果，返回（结果，分数类型）。合并结果与请求中知识库的先后顺序无关。

    - 向量检索：各库用同一个模型时按余弦分数合并（cosine）；用了不同模型时分数不能直接比较，
      每个模型的结果作为一路，按名次融合（rrf）。
    - 关键字检索：按 BM25 分数合并（bm25）。
    - 融合检索：全部库的向量结果（每个模型一路）和关键字结果（一路，分数按库归一）一起按名次融合（rrf）。
      不是先在各库内融合再拼接，否则各库的第 1 名不论相关与否都会排在最前。
    评测记录见 docs/design.md 第 14.5 节。
    """
    if mode == "keyword":
        return _by_score([h for r in per_kb for h in r.sparse])[:top_k], "bm25"
    dense = _dense_by_model(per_kb)
    if mode == "vector":
        if len(dense) <= 1:
            return (dense[0] if dense else [])[:top_k], "cosine"
        return _rrf(dense, top_k), "rrf"
    return _rrf([*dense, _sparse_normalized(per_kb)], top_k), "rrf"
