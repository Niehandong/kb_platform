"""每日维护任务：执行各模块登记的维护（如补建检索记录的分区）。每天凌晨 3 点执行，
由接口进程的后台巡检负责排程（见 kb_app.ops.watch）。"""

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from kb_app import registry
from kb_app.common.clients import get_queue

logger = logging.getLogger(__name__)
JOB_ID = "daily-maintenance"
RUN_HOUR = 3
_TZ = ZoneInfo("Asia/Shanghai")


def daily() -> None:
    """依次执行各已启用模块登记的每日维护；某个模块失败不影响其他模块。"""
    for module in registry.modules():
        if module.daily is None:
            continue
        try:
            logger.info("每日维护（%s）：%s", module.title, module.daily())
        except Exception:
            logger.exception("每日维护失败（%s）", module.title)


def next_run(now: datetime | None = None) -> datetime:
    """下一次执行时间：北京时间凌晨 3 点。"""
    now = (now or datetime.now(UTC)).astimezone(_TZ)
    target = now.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def ensure_scheduled() -> bool:
    """确认下一次每日维护已排程，没有就安排上。返回是否新安排了。

    每天的任务用不同的编号（带日期）。不能让任务在执行中用同一个编号给自己排下一次：
    任务结束时会按编号删除任务数据，把刚排好的下一次也一起删掉。
    """
    run_at = next_run()
    job_id = f"{JOB_ID}-{run_at:%Y%m%d}"
    queue = get_queue()
    if queue.fetch_job(job_id) is not None:
        return False
    queue.enqueue_at(run_at, daily, job_id=job_id, result_ttl=0, failure_ttl=7 * 86400)
    logger.info("已安排每日维护：%s", run_at.isoformat())
    return True
