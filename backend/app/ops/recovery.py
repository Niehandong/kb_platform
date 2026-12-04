"""恢复中断的后台任务。

任务进程崩溃、被重启，或 Redis 数据丢失（例如磁盘写满）时，队列里的任务会丢，
而数据库里的文档仍停在「解析中」「向量化中」，知识库停在「重建中」「删除中」，界面上永远转圈。
这里找出这样的记录并重新入队。每个任务开头都会检查状态，重复入队不会重复处理。
"""

import logging
from datetime import UTC, datetime, timedelta

from rq.job import Job
from rq.registry import StartedJobRegistry
from sqlalchemy import select

from app.common import clients
from app.common.clients import get_queue, get_redis
from app.common.db import SessionLocal
from app.ingest import tasks
from app.kb.models import DOC_EMBEDDING, DOC_PARSING, KB_DELETING, KB_REBUILDING, Document, KnowledgeBase

logger = logging.getLogger(__name__)

# 刚改完状态、还没来得及入队的记录不算中断
GRACE = timedelta(minutes=2)


def _queued_work() -> set[tuple[str, str]]:
    """队列中等待或正在执行的任务：（任务函数名，对象编号）。"""
    queue = get_queue()
    ids = list(queue.get_job_ids()) + list(StartedJobRegistry(queue=queue).get_job_ids())
    work: set[tuple[str, str]] = set()
    for job in Job.fetch_many(ids, connection=get_redis()):
        if job is not None and job.args:
            work.add((job.func_name.rsplit(".", 1)[-1], str(job.args[0])))
    return work


def recover_interrupted() -> dict[str, list[str]]:
    """把中断的任务重新入队，返回重新入队的对象编号（按任务分类）。"""
    queued = _queued_work()
    cutoff = datetime.now(UTC) - GRACE
    plan: dict[str, list[str]] = {
        "parse_document": [],
        "embed_document": [],
        "rebuild_knowledge_base": [],
        "delete_knowledge_base": [],
    }
    with SessionLocal() as db:
        docs = db.execute(
            select(Document.id, Document.status).where(
                Document.status.in_((DOC_PARSING, DOC_EMBEDDING)), Document.updated_at < cutoff
            )
        ).all()
        for doc_id, status in docs:
            plan["parse_document" if status == DOC_PARSING else "embed_document"].append(doc_id)
        kbs = db.execute(
            select(KnowledgeBase.id, KnowledgeBase.status).where(
                KnowledgeBase.updated_at < cutoff,
                (KnowledgeBase.status == KB_DELETING)
                | ((KnowledgeBase.status == KB_REBUILDING) & KnowledgeBase.rebuild_error.is_(None)),
            )
        ).all()
        for kb_id, status in kbs:
            task = "rebuild_knowledge_base" if status == KB_REBUILDING else "delete_knowledge_base"
            plan[task].append(kb_id)

    recovered: dict[str, list[str]] = {}
    for func_name, ids in plan.items():
        missing = [i for i in ids if (func_name, i) not in queued]
        if not missing:
            continue
        func = getattr(tasks, func_name)
        timeout = 6 * 3600 if func_name == "rebuild_knowledge_base" else 1800
        for object_id in missing:
            clients.enqueue(func, object_id, timeout=timeout)
        recovered[func_name] = missing
        logger.warning("发现 %s 个中断的任务（%s），已重新入队：%s", len(missing), func_name, missing)
    return recovered
