"""检索记录详情：组装返回内容，并按查看人当前的权限隐藏无权查看的知识库（设计文档 17.6.3 节）。

隐藏在服务端完成，不交给前端：
- conditions.collections、stages.collections、conditions.skipped 中无权库的块整块去掉；
- fusion、parents、rerank、final 列表中无权库的条目只保留名次和分数，chunk_id 换成 null 并标 hidden
  （parents 里的子段编号 children 同时清空）；
- chunks 中不返回无权库的切片；request.kb_ids 中去掉无权库，只体现在 hidden_kb_count 里。
"""

from copy import deepcopy
from typing import Any, Literal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from kb_app.authclient import LEVEL_MANAGE, LEVEL_READ, Account, has_level, levels
from kb_app.kb.models import Chunk, Document, KnowledgeBase, RetrievalLog, RetrievalLogDetail, RetrievalLogHit

ChunkState = Literal["exists", "chunk_gone", "doc_deleted", "purged"]

_RANKED_LISTS = ("fusion", "parents", "rerank", "final")


def can_open(db: Session, account: Account, log: RetrievalLog) -> bool:
    """平台管理员、发起人（账号本人或自己名下的密钥）、对其中任一知识库有「管理」权限的人可以打开。"""
    if account.is_admin or log.account_id == account.id:
        return True
    return any(has_level(level, LEVEL_MANAGE) for level in levels(db, account, "kb", log.kb_ids).values())


def readable_kbs(db: Session, account: Account, kb_ids: set[str]) -> set[str]:
    """查看人当前能读取的知识库。平台管理员视为全部可读，包括已删除的库。"""
    if account.is_admin:
        return set(kb_ids)
    return {
        kb_id for kb_id, level in levels(db, account, "kb", kb_ids).items() if has_level(level, LEVEL_READ)
    }


def _involved_kbs(
    log: RetrievalLog, detail: RetrievalLogDetail | None, hits: list[RetrievalLogHit]
) -> set[str]:
    kb_ids = set(log.kb_ids or [])
    kb_ids.update(hit.kb_id for hit in hits)
    if detail is not None:
        conditions = detail.conditions or {}
        kb_ids.update(c["kb_id"] for c in conditions.get("collections", []))
        kb_ids.update(s["kb_id"] for s in conditions.get("skipped", []))
        kb_ids.update((conditions.get("request") or {}).get("kb_ids") or [])
        kb_ids.update(c["kb_id"] for c in (detail.stages or {}).get("collections", []))
    return kb_ids


def _hide_conditions(conditions: dict[str, Any], visible: set[str]) -> dict[str, Any]:
    conditions = deepcopy(conditions)
    if "collections" in conditions:
        conditions["collections"] = [c for c in conditions["collections"] if c["kb_id"] in visible]
    if "skipped" in conditions:
        conditions["skipped"] = [s for s in conditions["skipped"] if s["kb_id"] in visible]
    request = conditions.get("request")
    if request and request.get("kb_ids") is not None:
        request["kb_ids"] = [kb_id for kb_id in request["kb_ids"] if kb_id in visible]
    return conditions


def _hide_stages(stages: dict[str, Any], visible_chunks: set[str], visible: set[str]) -> dict[str, Any]:
    stages = deepcopy(stages)
    if "collections" in stages:
        stages["collections"] = [c for c in stages["collections"] if c["kb_id"] in visible]
    for name in _RANKED_LISTS:
        step = stages.get(name)
        if not step or "list" not in step:
            continue
        for item in step["list"]:
            if item.get("chunk_id") not in visible_chunks:
                item["chunk_id"] = None
                item["hidden"] = True
                if "children" in item:
                    item["children"] = []
    return stages


def _chunk_states(db: Session, hits: list[RetrievalLogHit]) -> tuple[dict[str, ChunkState], dict[str, str]]:
    """各切片的现状，以及仍然存在的切片的当前完整内容（摘要只存了前 200 字，页面悬停时显示全文）。"""
    live = [hit for hit in hits if hit.purged_at is None]
    chunk_ids = {hit.chunk_id for hit in live}
    doc_ids = {hit.doc_id for hit in live}
    contents: dict[str, str] = (
        dict(db.execute(select(Chunk.id, Chunk.content).where(Chunk.id.in_(chunk_ids))).tuples().all())
        if chunk_ids
        else {}
    )
    existing_chunks = set(contents)
    existing_docs = set(db.scalars(select(Document.id).where(Document.id.in_(doc_ids)))) if doc_ids else set()
    states: dict[str, ChunkState] = {}
    for hit in hits:
        if hit.purged_at is not None:
            states[hit.chunk_id] = "purged"
        elif hit.chunk_id in existing_chunks:
            states[hit.chunk_id] = "exists"
        elif hit.doc_id in existing_docs:
            states[hit.chunk_id] = "chunk_gone"
        else:
            states[hit.chunk_id] = "doc_deleted"
    return states, contents


def build_detail(db: Session, account: Account, log: RetrievalLog) -> dict[str, Any]:
    """按 created_at 带上分区键查详情和摘要，再按查看人当前权限隐藏。"""
    detail = db.scalar(
        select(RetrievalLogDetail).where(
            RetrievalLogDetail.retrieval_id == log.id, RetrievalLogDetail.created_at == log.created_at
        )
    )
    hits = list(
        db.scalars(
            select(RetrievalLogHit).where(
                RetrievalLogHit.retrieval_id == log.id, RetrievalLogHit.created_at == log.created_at
            )
        )
    )
    involved = _involved_kbs(log, detail, hits)
    visible = readable_kbs(db, account, involved)
    visible_hits = [hit for hit in hits if hit.kb_id in visible]
    visible_chunks = {hit.chunk_id for hit in visible_hits}

    names = dict(
        db.execute(
            select(KnowledgeBase.id, KnowledgeBase.name).where(KnowledgeBase.id.in_(sorted(visible)))
        ).all()
    )
    if detail is not None:
        for c in (detail.conditions or {}).get("collections", []):
            names.setdefault(c["kb_id"], c.get("kb_name") or "")
    states, contents = _chunk_states(db, visible_hits)
    chunks = {
        hit.chunk_id: {
            "kb_id": hit.kb_id,
            "kb_name": names.get(hit.kb_id, ""),
            "doc_id": hit.doc_id,
            "doc_name": hit.doc_name,
            "seq": hit.seq,
            "snippet": hit.snippet,
            "content": contents.get(hit.chunk_id),
            "final_rank": hit.final_rank,
            "current": states[hit.chunk_id],
        }
        for hit in visible_hits
    }
    return {
        "kb_ids": [kb_id for kb_id in log.kb_ids or [] if kb_id in visible],
        "conditions": _hide_conditions(detail.conditions, visible) if detail is not None else None,
        "stages": _hide_stages(detail.stages, visible_chunks, visible) if detail is not None else None,
        "error": detail.error if detail is not None else None,
        "chunks": chunks,
        "hidden_kb_count": len(involved - visible),
    }


def purge_snippets(db: Session, *, doc_id: str | None = None, kb_id: str | None = None) -> int:
    """彻底清除检索记录里某个文档或知识库的切片摘要和文档名（设计文档 17.6.4 节），返回清除的行数。
    不提交事务，由调用方和删除放在同一个事务里。"""
    query = update(RetrievalLogHit).where(RetrievalLogHit.purged_at.is_(None))
    if doc_id:
        query = query.where(RetrievalLogHit.doc_id == doc_id)
    elif kb_id:
        query = query.where(RetrievalLogHit.kb_id == kb_id)
    else:
        raise ValueError("doc_id 和 kb_id 至少指定一个")
    return db.execute(query.values(snippet=None, doc_name=None, purged_at=func.now())).rowcount
