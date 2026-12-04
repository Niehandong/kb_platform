"""系统状态（平台管理员）：组件、队列、任务进程、处理中的工作、磁盘余量，以及据此给出的告警。"""

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from rq import Worker
from rq.registry import FailedJobRegistry, ScheduledJobRegistry, StartedJobRegistry
from sqlalchemy import func, select

from app.audit.service import log_operation
from app.auth.deps import AdminAccount, Db
from app.common import health
from app.common.clients import get_queue, get_redis
from app.config import get_settings
from app.kb.models import DOC_EMBEDDING, DOC_FAILED, DOC_PARSING, KB_REBUILDING, Document, KnowledgeBase
from app.ops.recovery import recover_interrupted

logger = logging.getLogger(__name__)
router = APIRouter(tags=["系统状态"])

DISK_WARN_FREE_RATIO = 0.10
DISK_WARN_FREE_GB = 5
# 任务进程空闲时约每 105 秒心跳一次（见 worker.py 的 WORKER_TTL）；超过这个值说明卡死或已退出
WORKER_STALE_SECONDS = 180


def _disk() -> dict[str, Any]:
    """数据目录所在磁盘的用量。日志目录与其他数据卷在同一个目录下（deploy/volumes）。"""
    path = Path(get_settings().LOG_DIR).resolve()
    usage = shutil.disk_usage(path if path.exists() else Path.cwd())
    return {
        "path": str(path),
        "total_gb": round(usage.total / 1024**3, 1),
        "free_gb": round(usage.free / 1024**3, 1),
        "used_ratio": round(usage.used / usage.total, 3),
    }


def _queue() -> dict[str, Any]:
    queue = get_queue()
    return {
        "queued": queue.count,
        "running": StartedJobRegistry(queue=queue).count,
        "scheduled": ScheduledJobRegistry(queue=queue).count,
        "failed": FailedJobRegistry(queue=queue).count,
    }


def _workers() -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    out = []
    for w in Worker.all(connection=get_redis()):
        beat = w.last_heartbeat
        if beat is not None and beat.tzinfo is None:
            beat = beat.replace(tzinfo=UTC)
        job = w.get_current_job()
        out.append(
            {
                "name": w.name,
                "state": w.get_state(),
                "last_heartbeat": beat,
                "seconds_since_heartbeat": round((now - beat).total_seconds()) if beat else None,
                "current_job": job.func_name.rsplit(".", 1)[-1] if job else None,
            }
        )
    return out


def _work(db: Db) -> dict[str, int]:
    def docs(status: str) -> int:
        return db.scalar(select(func.count()).select_from(Document).where(Document.status == status)) or 0

    rebuilding = db.execute(
        select(KnowledgeBase.rebuild_error.is_(None), func.count())
        .where(KnowledgeBase.status == KB_REBUILDING)
        .group_by(KnowledgeBase.rebuild_error.is_(None))
    ).all()
    counts = {bool(ok): n for ok, n in rebuilding}
    return {
        "documents_parsing": docs(DOC_PARSING),
        "documents_embedding": docs(DOC_EMBEDDING),
        "documents_failed": docs(DOC_FAILED),
        "kbs_rebuilding": counts.get(True, 0),
        "kbs_rebuild_failed": counts.get(False, 0),
    }


@router.get("/system/status", summary="系统状态与告警")
def system_status(_: AdminAccount, db: Db) -> dict[str, Any]:
    components = health.check_all()
    warnings: list[str] = [f"{name} 不可用：{c['error']}" for name, c in components.items() if not c["ok"]]
    result: dict[str, Any] = {"components": components, "checked_at": datetime.now(UTC)}

    try:
        result["disk"] = disk = _disk()
        if disk["free_gb"] < DISK_WARN_FREE_GB or 1 - disk["used_ratio"] < DISK_WARN_FREE_RATIO:
            warnings.append(
                f"数据盘剩余 {disk['free_gb']} GB（已用 {disk['used_ratio']:.0%}）。磁盘写满会导致 Redis、"
                "数据库写入失败，请清理或扩容"
            )
    except OSError as exc:
        result["disk"] = None
        warnings.append(f"读取磁盘用量失败：{exc}")

    if components["redis"]["ok"]:
        result["queue"] = _queue()
        result["workers"] = workers = _workers()
        if not workers:
            warnings.append("没有在运行的任务进程，上传的文档不会被处理")
        elif all((w["seconds_since_heartbeat"] or 0) > WORKER_STALE_SECONDS for w in workers):
            warnings.append("任务进程超过 3 分钟没有心跳，可能已卡死")
    else:
        result["queue"], result["workers"] = None, []

    if components["postgres"]["ok"]:
        result["work"] = work = _work(db)
        if work["kbs_rebuild_failed"]:
            warnings.append(f"{work['kbs_rebuild_failed']} 个知识库重建索引失败，期间不能检索")
    result["warnings"] = warnings
    return result


@router.post("/system/recover", summary="立即检查并重新入队中断的任务")
def recover(admin: AdminAccount, db: Db) -> dict[str, Any]:
    recovered = recover_interrupted()
    if recovered:
        detail = {k: len(v) for k, v in recovered.items()}
        log_operation(db, admin.id, "system.recover", "system", "tasks", detail=detail)
        db.commit()
    return {"recovered": recovered}
