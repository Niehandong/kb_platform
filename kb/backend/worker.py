"""任务进程入口：从 Redis 队列取任务执行（解析、切分、向量化、同步 Milvus）。"""

import logging
import socket
import sys
from datetime import UTC, datetime

from rq import Worker

from kb_app.audit import maintenance
from kb_app.common.clients import QUEUE_NAME, get_redis
from kb_app.common.logging import setup_logging

logger = logging.getLogger(__name__)

# 任务进程在 Redis 的登记有效期。空闲时约每 (WORKER_TTL - 15) 秒心跳一次（RQ 默认 420 秒，太久），
# 退出后登记在这段时间后消失。健康检查按 HEARTBEAT_STALE_SECONDS 判断是否卡死。
WORKER_TTL = 120
HEARTBEAT_STALE_SECONDS = 180


def main() -> None:
    setup_logging("worker")
    logger.info("任务进程已启动，队列：%s", QUEUE_NAME)
    maintenance.ensure_scheduled()
    worker = Worker([QUEUE_NAME], connection=get_redis(), worker_ttl=WORKER_TTL)
    # 日志已由 setup_logging 接管，不让 RQ 再加一套输出
    worker.work(logging_level=logging.getLogger().level, with_scheduler=True)


def check() -> int:
    """容器健康检查：本机的任务进程已在 Redis 登记，且最近 3 分钟内有心跳。"""
    host = socket.gethostname()
    now = datetime.now(UTC)
    for w in Worker.all(connection=get_redis()):
        beat = w.last_heartbeat
        if w.hostname == host and beat is not None:
            beat = beat if beat.tzinfo else beat.replace(tzinfo=UTC)
            if (now - beat).total_seconds() < HEARTBEAT_STALE_SECONDS:
                return 0
    print("本机没有心跳正常的任务进程", file=sys.stderr)
    return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(check())
    main()
