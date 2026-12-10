"""检索过程的收集器：检索各步骤把条件、名次、分数和耗时填进来，检索结束后一次写入检索记录（设计文档 17.4、17.5 节）。

收集器只记录，不改变检索的返回值和排序。切片内容只在 retrieval_log_hit 里存一份摘要，
各步骤的列表里只放切片 ID、名次和分数。
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from kb_app.common.db import new_id
from kb_app.kb.models import STAGE_INTERNAL, STAGE_RESOLVE
from kb_app.kb.retrieval.schemas import SearchHit

SNIPPET_CHARS = 200

RERANK_OFF = "请求关闭重排序"
RERANK_NOT_CONFIGURED = "知识库未配置重排序模型"
RERANK_NO_CANDIDATES = "没有候选"


def ranked(hits: list[SearchHit]) -> list[dict[str, Any]]:
    return [{"chunk_id": h.chunk_id, "rank": i, "score": h.score} for i, h in enumerate(hits, start=1)]


@dataclass
class RetrievalTrace:
    retrieval_id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # 当前进行到哪一步；出错时就是失败的那一步
    stage: str = STAGE_RESOLVE
    conditions: dict[str, Any] = field(default_factory=dict)
    # 各集合的检索条件（conditions.collections）和两路召回（stages.collections），按知识库 ID
    collection_conditions: dict[str, dict[str, Any]] = field(default_factory=dict)
    collection_stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    fusion: dict[str, Any] | None = None
    # 父子分段的库：子段合并成父段这一步（设计文档 22.6 节）
    parents: dict[str, Any] | None = None
    rerank: dict[str, Any] | None = None
    final: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    timings_ms: dict[str, int] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    # 本次检索的返回上限：参与检索的各库返回数量的最大值（设计文档第 18 章）
    return_cap: int = 0
    # 本次涉及的切片快照，按切片 ID 去重
    chunks: dict[str, SearchHit] = field(default_factory=dict)
    _started: float = field(default_factory=time.perf_counter)

    @contextmanager
    def timed(self, step: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.timings_ms[step] = self.timings_ms.get(step, 0) + round(
                (time.perf_counter() - started) * 1000
            )

    def elapsed_ms(self) -> int:
        return round((time.perf_counter() - self._started) * 1000)

    def remember(self, hits: list[SearchHit]) -> None:
        for hit in hits:
            self.chunks.setdefault(hit.chunk_id, hit)

    def set_collection(self, kb_id: str, dense: list[SearchHit], sparse: list[SearchHit], limit: int) -> None:
        """一个集合在向量库返回的两路原始列表（dense 是余弦分数，sparse 是未归一化的 BM25 分数）。"""
        self.remember(dense)
        self.remember(sparse)
        self.collection_conditions.setdefault(kb_id, {})["limit"] = limit
        self.collection_stages[kb_id] = {
            "kb_id": kb_id,
            "dense": ranked(dense),
            "sparse": ranked(sparse),
            "threshold_dropped": 0,
        }

    def set_fusion(self, hits: list[SearchHit], score_type: str) -> None:
        self.remember(hits)
        self.fusion = {"score_type": score_type, "list": ranked(hits)}

    def set_parents(self, hits: list[SearchHit]) -> None:
        """合并父段后的候选：每个父段由哪些子段合成。通用切片的 children 为空。"""
        self.remember(hits)
        self.parents = {
            "list": [
                {**item, "children": [c.chunk_id for c in hit.matched_children]}
                for item, hit in zip(ranked(hits), hits, strict=True)
            ]
        }

    def skip_rerank(self, reason: str) -> None:
        self.rerank = {
            "executed": False,
            "skipped_reason": reason,
            "error": None,
            "groups": [],
            "score_type": None,
            "list": [],
        }

    def fail_rerank(self, message: str, groups: list[dict[str, Any]]) -> None:
        self.rerank = {
            "executed": False,
            "skipped_reason": None,
            "error": message,
            "groups": groups,
            "score_type": None,
            "list": [],
        }

    def set_rerank(
        self,
        before: list[SearchHit],
        after: list[SearchHit],
        score_type: str,
        groups: list[dict[str, Any]],
        kept: set[str],
    ) -> None:
        """精排的全部候选：精排前（粗排）的名次、精排后的名次和分数、是否保留到最终结果，按精排后的顺序。"""
        before_rank = {h.chunk_id: i for i, h in enumerate(before, start=1)}
        self.rerank = {
            "executed": True,
            "skipped_reason": None,
            "error": None,
            "groups": groups,
            "score_type": score_type,
            "list": [
                {
                    "chunk_id": h.chunk_id,
                    "before_rank": before_rank.get(h.chunk_id),
                    "after_rank": i,
                    "score": h.score,
                    "kept": h.chunk_id in kept,
                }
                for i, h in enumerate(after, start=1)
            ],
        }

    def set_final(self, hits: list[SearchHit], score_type: str, reranked: bool) -> None:
        self.remember(hits)
        self.final = {"score_type": score_type, "reranked": reranked, "list": ranked(hits)}

    def set_error(self, code: str, message: str, stage: str | None = None) -> None:
        self.error = {"stage": stage or self.stage or STAGE_INTERNAL, "code": code, "message": message}

    # ---------- 写入时用 ----------

    def detail_conditions(self) -> dict[str, Any]:
        conditions = dict(self.conditions)
        if self.collection_conditions:
            conditions["collections"] = list(self.collection_conditions.values())
        conditions["timings_ms"] = {**self.timings_ms, "total": self.elapsed_ms()}
        return conditions

    def detail_stages(self) -> dict[str, Any]:
        stages: dict[str, Any] = {"collections": list(self.collection_stages.values())}
        if self.fusion is not None:
            stages["fusion"] = self.fusion
        if self.parents is not None:
            stages["parents"] = self.parents
        if self.rerank is not None:
            stages["rerank"] = self.rerank
        if self.final is not None:
            stages["final"] = self.final
        stages["warnings"] = self.warnings
        return stages

    def hit_rows(self) -> list[dict[str, Any]]:
        final_rank = {item["chunk_id"]: item["rank"] for item in (self.final or {}).get("list", [])}
        return [
            {
                "retrieval_id": self.retrieval_id,
                "chunk_id": hit.chunk_id,
                "created_at": self.created_at,
                "kb_id": hit.kb_id,
                "doc_id": hit.doc_id,
                "seq": hit.seq,
                "doc_name": hit.doc_name,
                "snippet": hit.content[:SNIPPET_CHARS],
                "final_rank": final_rank.get(hit.chunk_id),
            }
            for hit in self.chunks.values()
        ]
