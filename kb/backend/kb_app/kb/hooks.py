"""知识库模块登记给平台的回调：启动补数据、中断恢复、运行状态、每日维护、模型占用。"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kb_app.common.db import SessionLocal, engine
from kb_app.config import get_settings
from kb_app.kb import partitions
from kb_app.kb.ingest import tasks
from kb_app.kb.models import (
    DETAIL_MISSING,
    DOC_EMBEDDING,
    DOC_FAILED,
    DOC_PARSING,
    KB_DELETING,
    KB_REBUILDING,
    Document,
    KnowledgeBase,
    RetrievalLog,
)
from kb_app.modelhub.models import ModelProvider, ProviderModel
from kb_app.ops.recovery import GRACE, requeue
from kb_app.registry import StatusItem

logger = logging.getLogger(__name__)

JOB_NAMES = {
    "parse_document": "解析文档",
    "embed_document": "向量化入库",
    "rebuild_knowledge_base": "重建索引",
    "delete_knowledge_base": "删除知识库",
}


def on_startup() -> None:
    """把没有登记向量模型的知识库（第一期建的库）归到第一个模型连接下的同名模型。"""
    with SessionLocal() as db:
        orphans = list(db.scalars(select(KnowledgeBase).where(KnowledgeBase.embedding_model_id.is_(None))))
        provider = db.scalar(select(ModelProvider).order_by(ModelProvider.created_at).limit(1))
        if not orphans or provider is None:
            return
        for kb in orphans:
            model = db.scalar(
                select(ProviderModel).where(
                    ProviderModel.provider_id == provider.id, ProviderModel.name == kb.embedding_model
                )
            )
            if model is None:
                model = ProviderModel(provider_id=provider.id, name=kb.embedding_model, dim=kb.embedding_dim)
                db.add(model)
                db.flush()
            kb.embedding_model_id = model.id
        db.commit()
        logger.info("已为 %s 个知识库登记向量模型", len(orphans))


def recover() -> dict[str, list[str]]:
    """停在「解析中」「向量化中」的文档和「重建中」「删除中」的知识库，重新入队。"""
    cutoff = datetime.now(UTC) - GRACE
    plan: dict[str, list[str]] = {name: [] for name in JOB_NAMES}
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
            plan["rebuild_knowledge_base" if status == KB_REBUILDING else "delete_knowledge_base"].append(
                kb_id
            )
    return requeue(
        plan,
        {name: getattr(tasks, name) for name in JOB_NAMES},
        {"rebuild_knowledge_base": 6 * 3600},
    )


def status(db: Session) -> tuple[list[StatusItem], list[str]]:
    def docs(doc_status: str) -> int:
        return db.scalar(select(func.count()).select_from(Document).where(Document.status == doc_status)) or 0

    rebuilding = dict(
        db.execute(
            select(KnowledgeBase.rebuild_error.is_(None), func.count())
            .where(KnowledgeBase.status == KB_REBUILDING)
            .group_by(KnowledgeBase.rebuild_error.is_(None))
        ).all()
    )
    failed_rebuilds = rebuilding.get(False, 0)
    items = [
        StatusItem("解析中的文档", docs(DOC_PARSING)),
        StatusItem("向量化中的文档", docs(DOC_EMBEDDING)),
        StatusItem("处理失败的文档", docs(DOC_FAILED)),
        StatusItem("重建中的知识库", rebuilding.get(True, 0)),
        StatusItem("重建失败的知识库", failed_rebuilds),
    ]
    warnings = [f"{failed_rebuilds} 个知识库重建索引失败，期间不能检索"] if failed_rebuilds else []

    # 检索记录（设计文档 17.9 节）
    missing_details = (
        db.scalar(
            select(func.count())
            .select_from(RetrievalLog)
            .where(
                RetrievalLog.created_at >= datetime.now(UTC) - timedelta(hours=24),
                RetrievalLog.detail_status == DETAIL_MISSING,
            )
        )
        or 0
    )
    items.append(StatusItem("近 24 小时检索过程保存失败", missing_details))
    if missing_details:
        warnings.append(f"近 24 小时有 {missing_details} 次检索的过程详情保存失败，原因见运行日志")
    no_next, crowded = partitions.health(db.connection())
    if no_next:
        warnings.append(f"检索记录缺少下个月的分区（{', '.join(no_next)}），每日维护可能没有正常执行")
    if crowded:
        warnings.append(f"检索记录的兜底分区里有数据（{', '.join(crowded)}），每日维护会把它们移到月份分区")
    return items, warnings


def maintain_retrieval_partitions() -> tuple[list[str], list[str]]:
    """补建检索记录的分区，并按保留天数删除过期的整月分区。返回（新建的，删除的）分区名。"""
    with engine.begin() as conn:
        created = partitions.ensure_partitions(conn) + partitions.adopt_default_rows(conn)
        dropped = partitions.drop_expired(conn, get_settings().RETRIEVAL_LOG_KEEP_DAYS)
    return created, dropped


def daily() -> str:
    created, dropped = maintain_retrieval_partitions()
    return f"检索记录分区：新建 {len(created)} 个，删除过期 {len(dropped)} 个" + (
        f"（删除 {', '.join(dropped)}）" if dropped else ""
    )


def model_usage(db: Session, model_ids: list[str]) -> dict[str, int]:
    """各模型被多少个知识库使用：作为向量模型或重排序模型都算。"""
    usage: dict[str, int] = {}
    for column in (KnowledgeBase.embedding_model_id, KnowledgeBase.rerank_model_id):
        rows = db.execute(select(column, func.count()).where(column.in_(model_ids)).group_by(column)).all()
        for model_id, n in rows:
            usage[model_id] = usage.get(model_id, 0) + n
    return usage
