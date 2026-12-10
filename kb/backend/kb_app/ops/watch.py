"""接口进程里的后台巡检线程：定期向认证服务登记、恢复中断的任务，并确认每日维护任务仍在排程中。

放在接口进程而不是任务进程：任务进程正是可能出问题的一方；Redis 数据丢失时，
排在队列里的定时任务也会一起丢，需要队列之外的东西把它们补回来。
多个接口进程同时运行时，用 Redis 锁保证同一时间只有一个在巡检。
"""

import logging
import threading

from kb_app.audit import maintenance
from kb_app.common.clients import get_redis
from kb_app.ops.recovery import recover_interrupted
from kb_app.ops.registration import register_with_auth

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 300
FIRST_DELAY_SECONDS = 60
_LOCK_KEY = "kb_platform:ops:watch"


def run_once() -> None:
    if not get_redis().set(_LOCK_KEY, "1", nx=True, ex=INTERVAL_SECONDS - 10):
        return
    register_with_auth()
    recover_interrupted()
    maintenance.ensure_scheduled()


class Watcher:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="ops-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        if self._stop.wait(FIRST_DELAY_SECONDS):
            return
        while True:
            try:
                run_once()
            except Exception:  # noqa: BLE001 巡检失败不影响接口进程，下一轮再试
                logger.exception("后台巡检失败")
            if self._stop.wait(INTERVAL_SECONDS):
                return
