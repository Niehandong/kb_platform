"""召回：权限判定、查询文本向量化、在各知识库的集合里检索、跨库合并（粗排）、重排序（精排）。

召回多少条、保留多少条由各知识库自己设置（设计文档第 18 章）：每个库取 recall_top_k 条候选，
全部候选统一按分数排序，再按各库的 rerank_top_n 截取，最后取前 max(rerank_top_n) 条。

每次检索都记录过程（设计文档第 17 章）：各步骤把结果交给 RetrievalTrace，检索结束后与汇总一起同步写入。
"""

import hashlib
import json
import logging
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.orm import Session

from kb_app import authclient as auth
from kb_app.authclient import Account
from kb_app.common.clients import get_milvus, get_redis
from kb_app.common.db import engine
from kb_app.common.errors import AppError
from kb_app.kb.ingest.vector_store import OUTPUT_FIELDS, search_tokens, tokenize_for_search
from kb_app.kb.models import (
    DETAIL_MISSING,
    DETAIL_SAVED,
    KB_DELETING,
    KB_REBUILDING,
    STAGE_EMBEDDING,
    STAGE_INTERNAL,
    STAGE_RESOLVE,
    STAGE_VECTOR_STORE,
    Chunk,
    KnowledgeBase,
    RetrievalLog,
    RetrievalLogDetail,
)
from kb_app.kb.permissions import RESOURCE_TYPE
from kb_app.kb.retrieval.schemas import (
    MAX_KBS,
    MatchedChild,
    SearchFilter,
    SearchHit,
    SearchIn,
    SearchOut,
    SkippedKb,
)
from kb_app.kb.retrieval.trace import RERANK_NO_CANDIDATES, RERANK_NOT_CONFIGURED, RERANK_OFF, RetrievalTrace
from kb_app.modelhub.embedding import EmbeddingError, ModelSpec, embed_query
from kb_app.modelhub.models import TYPE_RERANK, ProviderModel
from kb_app.modelhub.rerank import rerank
from kb_app.modelhub.service import model_problem, spec_for

logger = logging.getLogger(__name__)

RRF_K = 60
MIXED_EMBEDDING = "参与检索的知识库使用了不同的向量模型，分数不完全可比"
MIXED_RERANK = "参与检索的知识库使用了不同的重排序模型（或有的没有设置），分数不完全可比"
# 查询向量缓存：同一个模型、同一句查询在这段时间内不再调用向量接口。
# 网关对向量接口有频率限制，应用常会重复问相同的问题（或先后用不同方式检索同一句话）。
QUERY_CACHE_SECONDS = 24 * 3600
_pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="retrieval")


def search(
    db: Session,
    account: Account,
    body: SearchIn,
    api_key_id: str | None,
    scope: set[str] | None = None,
    *,
    lenient: bool = False,
    origin: dict[str, str | None] | None = None,
) -> SearchOut:
    """执行一次检索并写检索记录（汇总、过程详情、切片摘要）。被拒绝和出错的请求也会记录。

    scope：密钥限定的知识库，None 表示不限定（等同账号本人的权限）。
    lenient：指定的知识库里不存在、无权限、暂时不能检索的剔除并在 skipped 中说明，不整体报错（门户检索）。
    origin：写进检索记录的来源、助手、会话（设计文档 25.5 节）。
    """
    trace = RetrievalTrace()
    trace.conditions["request"] = body.model_dump(mode="json")
    trace.conditions["keyword_tokens"] = search_tokens(body.query)
    status, error_code, count = "ok", None, 0
    searched: list[str] = list(body.kb_ids or [])
    try:
        result = _search(db, account, body, scope, trace, lenient)
        searched = result.kb_ids
        result.took_ms = trace.elapsed_ms()
        result.retrieval_id = trace.retrieval_id
        count = len(result.results)
        return result
    except AppError as exc:
        status, error_code = ("forbidden" if exc.status == 403 else "error"), exc.code
        trace.set_error(exc.code, exc.message)
        # 错误响应里也带上 retrieval_id，方便调用方记下来排查
        exc.detail = {**exc.detail, "retrieval_id": trace.retrieval_id}
        raise
    except Exception as exc:
        logger.exception("检索出错（%s）", trace.retrieval_id)
        status, error_code = "error", "INTERNAL_ERROR"
        trace.set_error(error_code, f"{type(exc).__name__}: {exc}"[:500], STAGE_INTERNAL)
        raise AppError(500, "INTERNAL_ERROR", "服务器内部错误", {"retrieval_id": trace.retrieval_id}) from exc
    finally:
        _write_log(trace, account.id, api_key_id, body, searched, status, error_code, count, origin or {})


def _write_log(
    trace: RetrievalTrace,
    account_id: str,
    api_key_id: str | None,
    body: SearchIn,
    kb_ids: list[str],
    status: str,
    error_code: str | None,
    count: int,
    origin: dict[str, str | None],
) -> None:
    """汇总、详情、切片摘要在同一个事务里同步写入。详情用保存点单独回滚：详情写失败时汇总照样保存，
    并标记 detail_status = missing。用独立的连接写：检索失败时也要写，且记录写失败不能影响检索结果。

    检索在等写入完成，写法按实测选最快的（设计文档 17.10 节）：三张表都用 Core 语句，不经过 ORM；
    切片摘要（每次几十到上百行）用 COPY 写入。
    """
    started = time.perf_counter()
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(RetrievalLog.__table__).values(
                    id=trace.retrieval_id,
                    created_at=trace.created_at,
                    account_id=account_id,
                    api_key_id=api_key_id,
                    trace_id=body.trace_id,
                    kb_ids=kb_ids,
                    query=body.query,
                    mode=body.mode,
                    top_k=trace.return_cap,
                    result_count=count,
                    took_ms=trace.elapsed_ms(),
                    status=status,
                    error_code=error_code,
                    detail_status=DETAIL_SAVED,
                    failed_stage=trace.error["stage"] if trace.error else None,
                    source=origin.get("source"),
                    assistant_id=origin.get("assistant_id"),
                    conversation_id=origin.get("conversation_id"),
                )
            )
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(RetrievalLogDetail.__table__).values(
                            retrieval_id=trace.retrieval_id,
                            created_at=trace.created_at,
                            conditions=trace.detail_conditions(),
                            stages=trace.detail_stages(),
                            error=trace.error,
                        )
                    )
                    _copy_hits(conn, trace.hit_rows())
            except Exception:
                logger.exception("写检索过程详情失败（%s），只保存汇总", trace.retrieval_id)
                conn.execute(
                    update(RetrievalLog.__table__)
                    .where(RetrievalLog.id == trace.retrieval_id, RetrievalLog.created_at == trace.created_at)
                    .values(detail_status=DETAIL_MISSING)
                )
    except Exception:
        logger.exception("写检索记录失败")
    finally:
        logger.debug(
            "写检索记录耗时 %.1f 毫秒（%s，%s 个切片）",
            (time.perf_counter() - started) * 1000,
            trace.retrieval_id,
            len(trace.chunks),
        )


_HIT_COLUMNS = (
    "retrieval_id",
    "chunk_id",
    "created_at",
    "kb_id",
    "doc_id",
    "seq",
    "doc_name",
    "snippet",
    "final_rank",
)


def _copy_hits(conn: Connection, rows: list[dict[str, Any]]) -> None:
    """用 COPY 写切片摘要：比逐行或批量 INSERT 快 2~3 倍。"""
    if not rows:
        return
    cursor = conn.connection.driver_connection.cursor()  # type: ignore[union-attr]
    with cursor.copy(f"COPY retrieval_log_hit ({', '.join(_HIT_COLUMNS)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row([row[c] for c in _HIT_COLUMNS])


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


def _resolve_lenient(
    db: Session, account: Account, kb_ids: list[str], use_vector: bool
) -> tuple[list[KnowledgeBase], list[SkippedKb]]:
    """门户检索（设计文档 25.5 节）：指定的库里不存在或没有权限的剔除，暂时不能检索的跳过，都在 skipped 里说明。
    一个有权限的都没有时返回 403。"""
    levels = _levels(db, account, None, kb_ids)
    found = {
        kb.id: kb
        for kb in db.scalars(
            select(KnowledgeBase).where(KnowledgeBase.id.in_(levels), KnowledgeBase.status != KB_DELETING)
        )
    }
    if not found:
        raise AppError(403, "KB_FORBIDDEN", "以下知识库不存在或没有权限", {"kb_ids": kb_ids})
    usable, skipped = [], []
    for kb_id in kb_ids:
        kb = found.get(kb_id)
        if kb is None:
            # 不存在和无权限一样处理，不泄露名称
            skipped.append(SkippedKb(kb_id=kb_id, kb_name="", reason="不存在或没有权限"))
            continue
        reason = _unavailable_reason(db, kb, use_vector)
        if reason:
            skipped.append(SkippedKb(kb_id=kb.id, kb_name=kb.name, reason=reason[1]))
        else:
            usable.append(kb)
    return usable, skipped


def _resolve_kbs(
    db: Session, account: Account, body: SearchIn, scope: set[str] | None, lenient: bool = False
) -> tuple[list[KnowledgeBase], list[SkippedKb]]:
    """确定本次检索哪些知识库。

    指定了知识库：任何一个不能检索都整体报错，调用方明确要的库不能悄悄少查（lenient 时改为剔除并说明）。
    没有指定：在能访问的全部库里检索，暂时不能检索的跳过并在结果里说明。
    """
    use_vector = body.mode in ("vector", "hybrid")
    if body.kb_ids is not None and lenient:
        return _resolve_lenient(db, account, body.kb_ids, use_vector)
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
            f"这把密钥能访问 {len(kbs)} 个知识库，一次最多检索 {MAX_KBS} 个。请在「我的密钥」里给这把密钥限定知识库",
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


def _model_names(db: Session, model_ids: set[str]) -> dict[str, str]:
    if not model_ids:
        return {}
    return dict(
        db.execute(select(ProviderModel.id, ProviderModel.name).where(ProviderModel.id.in_(model_ids))).all()
    )


def _search(
    db: Session,
    account: Account,
    body: SearchIn,
    scope: set[str] | None,
    trace: RetrievalTrace,
    lenient: bool = False,
) -> SearchOut:
    trace.stage = STAGE_RESOLVE
    with trace.timed("resolve"):
        kbs, skipped = _resolve_kbs(db, account, body, scope, lenient)
    trace.conditions["skipped"] = [s.model_dump() for s in skipped]
    kb_ids = [kb.id for kb in kbs]
    use_vector = body.mode in ("vector", "hybrid")
    rerankers = {kb.id: kb.rerank_model_id for kb in kbs if kb.rerank_model_id} if body.rerank else {}
    keep = {kb.id: kb.rerank_top_n for kb in kbs}
    trace.return_cap = max(keep.values(), default=0)
    expr = build_filter(body.filter)
    trace.conditions["milvus_filter"] = expr
    trace.conditions["return_cap"] = trace.return_cap
    rerank_names = _model_names(db, {kb.rerank_model_id for kb in kbs if kb.rerank_model_id})
    for kb in kbs:
        trace.collection_conditions[kb.id] = {
            "kb_id": kb.id,
            "kb_name": kb.name,
            "collection_name": kb.collection_name,
            "embedding_model": {
                "id": kb.embedding_model_id,
                "name": kb.embedding_model,
                "dim": kb.embedding_dim,
            },
            "vector_cache_hit": None,
            "rerank_model": (
                {"id": kb.rerank_model_id, "name": rerank_names.get(kb.rerank_model_id, "")}
                if kb.rerank_model_id
                else None
            ),
            "limit": None,
            "top_n": kb.rerank_top_n,
        }
    if use_vector and len({kb.embedding_model_id for kb in kbs}) > 1:
        trace.warnings.append(MIXED_EMBEDDING)
    if rerankers and (len(set(rerankers.values())) > 1 or len(rerankers) < len(kbs)):
        trace.warnings.append(MIXED_RERANK)
    if not kbs:
        score_type = {"vector": "cosine", "keyword": "bm25"}.get(body.mode, "rrf")
        trace.skip_rerank(RERANK_OFF if not body.rerank else RERANK_NO_CANDIDATES)
        trace.set_final([], score_type, False)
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
        trace.stage = STAGE_EMBEDDING
        model_ids = list(dict.fromkeys(kb.embedding_model_id for kb in kbs))
        cache_hits: dict[str, bool] = {}
        with trace.timed("embedding"):
            try:
                specs = [spec_for(db, model_id) for model_id in model_ids]
                found = _pool.map(lambda s: query_vector(body.query, s), specs)
                for model_id, (vector, hit) in zip(model_ids, found, strict=True):
                    vectors[model_id] = vector  # type: ignore[index]
                    cache_hits[model_id] = hit  # type: ignore[index]
            except EmbeddingError as exc:
                logger.warning("查询文本向量化失败：%s", exc)
                raise AppError(
                    503, "EMBEDDING_UNAVAILABLE", "向量模型服务暂时不可用，可改用关键字检索"
                ) from exc
        for kb in kbs:
            trace.collection_conditions[kb.id]["vector_cache_hit"] = cache_hits.get(kb.embedding_model_id)  # type: ignore[arg-type]

    trace.stage = STAGE_VECTOR_STORE
    keyword = tokenize_for_search(body.query)
    with trace.timed("vector_store"):
        try:
            per_kb = list(
                _pool.map(
                    lambda kb: _search_one(kb, body, vectors.get(kb.embedding_model_id), keyword, expr),  # type: ignore[arg-type]
                    kbs,
                )
            )
        except Exception as exc:
            logger.exception("在向量库中检索失败")
            raise AppError(503, "VECTOR_STORE_UNAVAILABLE", "向量库暂时不可用") from exc
    for kb, r in zip(kbs, per_kb, strict=True):
        trace.set_collection(kb.id, r.dense, r.sparse, r.limit)

    trace.stage = STAGE_INTERNAL
    with trace.timed("merge"):
        if body.mode == "vector" and body.score_threshold is not None:
            # 各库的余弦分数来自各自的模型，阈值在各库内、合并之前生效
            kept = [r._replace(dense=[h for h in r.dense if h.score >= body.score_threshold]) for r in per_kb]
            for kb, before, after in zip(kbs, per_kb, kept, strict=True):
                trace.collection_stages[kb.id]["threshold_dropped"] = len(before.dense) - len(after.dense)
            per_kb = kept
        hits, score_type = merge(per_kb, body.mode)
    trace.set_fusion(hits, score_type)
    if any(h.metadata.get("parent_id") for h in hits):
        # 父子分段的库：命中的子段合并成父段，之后重排序、截取都以父段为单位（设计文档 22.6 节）
        with trace.timed("merge_parents"):
            hits = merge_parents(db, hits)
        trace.set_parents(hits)

    reranked = False
    ordered = hits
    if not body.rerank:
        trace.skip_rerank(RERANK_OFF)
    elif not rerankers:
        trace.skip_rerank(RERANK_NOT_CONFIGURED)
    elif not hits:
        trace.skip_rerank(RERANK_NO_CANDIDATES)
    else:
        with trace.timed("rerank"):
            try:
                ordered, score_type = rerank_hits(db, body.query, hits, rerankers)
                reranked = True
            except EmbeddingError as exc:
                logger.warning("重排序失败，返回未重排序的结果：%s", exc)
                trace.warnings.append(f"重排序模型暂时不可用，本次结果没有重排序（{exc}）")
                trace.fail_rerank(str(exc), _rerank_groups(hits, rerankers))
    # 每个库最多保留自己的返回数量，再取前 max(返回数量) 条
    results = cap_per_kb(ordered, keep)[: trace.return_cap]
    if reranked:
        kept_ids = {h.chunk_id for h in results}
        trace.set_rerank(hits, ordered, score_type, _rerank_groups(hits, rerankers), kept_ids)
    trace.set_final(results, score_type, reranked)
    return SearchOut(
        mode=body.mode,
        score_type=score_type,
        reranked=reranked,
        took_ms=0,
        results=results,
        kb_ids=kb_ids,
        skipped=skipped,  # type: ignore[arg-type]
        warnings=trace.warnings,
    )


def merge_parents(db: Session, hits: list[SearchHit]) -> list[SearchHit]:
    """把命中的子段合并成所属父段：一个父段一条，分数取子段里最高的，命中的子段放在 matched_children。

    hits 已按分数从高到低排好；父段出现在它分数最高的子段的位置，通用切片原样保留。
    子段在 Milvus 里能被检索到，说明它和父段都启用、属于已入库的版本，所以父段直接按编号取。
    """
    parent_ids = list(dict.fromkeys(h.metadata["parent_id"] for h in hits if h.metadata.get("parent_id")))
    parents = {c.id: c for c in db.scalars(select(Chunk).where(Chunk.id.in_(parent_ids)))}
    merged: dict[str, SearchHit] = {}
    out: list[SearchHit] = []
    for hit in hits:
        parent_id = hit.metadata.get("parent_id")
        if not parent_id:
            out.append(hit)
            continue
        parent = parents.get(parent_id)
        if parent is None:  # 父段刚被删除，Milvus 里的子段还没来得及删
            continue
        child = MatchedChild(chunk_id=hit.chunk_id, seq=hit.seq, content=hit.content, score=hit.score)
        if parent_id in merged:
            merged[parent_id].matched_children.append(child)
            continue
        merged[parent_id] = hit.model_copy(
            update={
                "chunk_id": parent.id,
                "seq": parent.seq,
                "content": parent.content,
                "metadata": {k: v for k, v in hit.metadata.items() if k != "parent_id"},
                "matched_children": [child],
            }
        )
        out.append(merged[parent_id])
    return out


def cap_per_kb(hits: list[SearchHit], caps: dict[str, int]) -> list[SearchHit]:
    """按顺序挑选，每个知识库挑满 caps[kb_id] 条后不再收它的条目；先后顺序不变。"""
    taken: dict[str, int] = {}
    out: list[SearchHit] = []
    for hit in hits:
        n = taken.get(hit.kb_id, 0)
        if n < caps.get(hit.kb_id, 0):
            taken[hit.kb_id] = n + 1
            out.append(hit)
    return out


def _rerank_groups(hits: list[SearchHit], rerankers: dict[str, str]) -> list[dict[str, Any]]:
    """候选按所属知识库的重排序模型分组（没设置模型的为 None），按出现顺序。"""
    groups: dict[str | None, int] = {}
    for hit in hits:
        model_id = rerankers.get(hit.kb_id)
        groups[model_id] = groups.get(model_id, 0) + 1
    return [{"rerank_model_id": model_id, "candidates": n} for model_id, n in groups.items()]


def rerank_hits(
    db: Session, query: str, hits: list[SearchHit], rerankers: dict[str, str]
) -> tuple[list[SearchHit], str]:
    """用各知识库的重排序模型给全部候选打分，统一按分数排序，返回（全部候选，rerank）。

    候选按所属知识库的重排序模型分组，一个模型调用一次。约定各库使用统一的重排序模型；
    没有设置模型的库保留原分数，与重排序分数一起排（不完全可比，调用方会给出提示）。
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
        return [h.model_copy(update={"score": score}) for score, h in zip(scores, group, strict=True)]

    scored = [h for model_id, group in groups.items() for h in run(model_id, group)]
    return _by_score(scored), "rerank"


def _cache_key(text: str, spec: ModelSpec) -> str:
    digest = hashlib.sha256(f"{spec.base_url}\n{spec.name}\n{spec.dim}\n{text}".encode()).hexdigest()
    return f"kb_platform:qvec:{spec.model_id}:{digest}"


def query_vector(text: str, spec: ModelSpec) -> tuple[list[float], bool]:
    """查询文本的向量，优先取缓存。返回（向量，是否命中缓存）。Redis 不可用时直接调用向量接口。"""
    key = _cache_key(text, spec)
    try:
        cached = get_redis().get(key)
    except Exception:  # noqa: BLE001 缓存不可用不影响检索
        cached = None
    if cached and len(cached) == 4 * spec.dim:
        return list(struct.unpack(f"<{spec.dim}f", cached)), True
    vector = embed_query(text, spec)
    try:
        get_redis().set(key, struct.pack(f"<{len(vector)}f", *vector), ex=QUERY_CACHE_SECONDS)
    except Exception:  # noqa: BLE001
        logger.warning("写入查询向量缓存失败", exc_info=True)
    return vector, False


class KbHits(NamedTuple):
    """一个知识库的检索结果：向量一路（余弦分数）和关键字一路（BM25 分数），按本次方式只填需要的。"""

    kb_id: str
    model_id: str | None
    dense: list[SearchHit]
    sparse: list[SearchHit]
    limit: int = 0  # 发给向量库的 limit，记录检索过程用


def _search_one(
    kb: KnowledgeBase, body: SearchIn, vector: list[float] | None, keyword: str, expr: str
) -> KbHits:
    client = get_milvus()
    # 每一路都取这个库的召回数量；融合检索两路合并后再按召回数量截取
    limit = kb.recall_top_k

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
    return KbHits(kb.id, kb.embedding_model_id, dense, sparse, limit)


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


def _sparse_normalized(per_kb: list[KbHits]) -> list[SearchHit]:
    """关键字一路跨库合并：各库的 BM25 分数除以本库最高分再比较。

    BM25 依赖各库自己的词频统计，小库里的词显得更稀有、分数偏高，直接比较会偏向小库。
    """
    hits: list[SearchHit] = []
    for r in per_kb:
        top = r.sparse[0].score if r.sparse and r.sparse[0].score > 0 else 1.0
        hits.extend(h.model_copy(update={"score": h.score / top}) for h in r.sparse)
    return _by_score(hits)


def merge(per_kb: list[KbHits], mode: str) -> tuple[list[SearchHit], str]:
    """把各知识库的候选统一排序，每个库最多保留自己的召回数量，返回（候选，分数类型）。

    跨库一律按分数直接排（设计文档 18.2 节），与请求中知识库的先后顺序无关：
    - 向量检索：按余弦分数（cosine）。约定各库使用统一的向量模型。
    - 关键字检索：按 BM25 分数（bm25）。
    - 融合检索：全部库的向量结果按余弦分数排成一路，关键字结果（各库分数除以本库最高分）排成一路，
      两路按名次融合（rrf）。余弦分和 BM25 分不能直接相加，这是唯一用 RRF 的地方。
    """
    dense = _by_score([h for r in per_kb for h in r.dense])
    if mode == "keyword":
        ordered, score_type = _by_score([h for r in per_kb for h in r.sparse]), "bm25"
    elif mode == "vector":
        ordered, score_type = dense, "cosine"
    else:
        sparse = _sparse_normalized(per_kb)
        ordered, score_type = _rrf([dense, sparse], len(dense) + len(sparse)), "rrf"
    return cap_per_kb(ordered, {r.kb_id: r.limit for r in per_kb}), score_type
