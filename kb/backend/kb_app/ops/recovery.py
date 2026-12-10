"""恢复中断的后台任务。

任务进程崩溃、被重启，或 Redis 数据丢失（例如磁盘写满）时，队列里的任务会丢，
而数据库里的记录仍停在「处理中」（例如文档「解析中」、知识库「重建中」），界面上永远转圈。
具体找哪些记录由各模块登记的 recover 回调决定，这里提供公共的查询队列和重新入队。
每个任务开头都会检查状态，重复入队不会重复处理。
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from rq.job import Job
from rq.registry import StartedJobRegistry

from kb_app import registry
from kb_app.common import clients
from kb_app.common.clients import get_queue, get_redis

logger = logging.getLogger(__name__)

# 刚改完状态、还没来得及入队的记录不算中断
GRACE = timedelta(minutes=2)


def queued_work() -> set[tuple[str, str]]:
    """队列中等待或正在执行的任务：（任务函数名，对象编号）。"""
    queue = get_queue()
    ids = list(queue.get_job_ids()) + list(StartedJobRegistry(queue=queue).get_job_ids())
    work: set[tuple[str, str]] = set()
    for job in Job.fetch_many(ids, connection=get_redis()):
        if job is not None and job.args:
            work.add((job.func_name.rsplit(".", 1)[-1], str(job.args[0])))
    return work


def requeue(
    plan: dict[str, list[str]], funcs: dict[str, Callable[..., Any]], timeouts: dict[str, int]
) -> dict[str, list[str]]:
    """把 plan 里（任务名 -> 对象编号）不在队列中的重新入队，返回实际重新入队的。供各模块的恢复回调使用。"""
    queued = queued_work()
    recovered: dict[str, list[str]] = {}
    for func_name, ids in plan.items():
        missing = [i for i in ids if (func_name, i) not in queued]
        if not missing:
            continue
        for object_id in missing:
            clients.enqueue(funcs[func_name], object_id, timeout=timeouts.get(func_name, 1800))
        recovered[func_name] = missing
        logger.warning("发现 %s 个中断的任务（%s），已重新入队：%s", len(missing), func_name, missing)
    return recovered


def recover_interrupted() -> dict[str, list[str]]:
    """让各已启用模块把中断的任务重新入队，返回重新入队的对象编号（按任务分类）。"""
    recovered: dict[str, list[str]] = {}
    for module in registry.modules():
        if module.recover is None:
            continue
        try:
            recovered.update(module.recover())
        except Exception:
            logger.exception("恢复中断的任务失败（%s）", module.title)
    return recovered
