"""正在生成的回答（设计文档 25.8 节）。门户服务是单进程，登记在进程内即可。

每个回答在后台线程里执行（portal_app.agent.runner），事件放进队列；流式接口从队列取出，按 SSE 格式发给浏览器。
客户端断开连接或调用停止接口时，置位取消标志，模型调用和检索在下一段之间中断，已输出的内容保留。
"""

import asyncio
import json
import logging
import queue
import threading
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select, update

from portal_app.agent.runner import Runner, Turn
from portal_app.common.db import SessionLocal
from portal_app.models import STATUS_ERROR, STATUS_GENERATING, Message

logger = logging.getLogger(__name__)

_END = object()


class Run:
    def __init__(self, turn: Turn):
        self.turn = turn
        self.events: queue.Queue[Any] = queue.Queue()
        self.thread = threading.Thread(target=self._work, name=f"answer-{turn.message_id[:8]}", daemon=True)

    def emit(self, event: str, data: dict[str, Any]) -> None:
        self.events.put((event, data))

    def _work(self) -> None:
        try:
            Runner(self.turn, self.emit, SessionLocal).run()
        except Exception:
            logger.exception("回答线程异常退出（%s）", self.turn.message_id)
        finally:
            with _lock:
                _runs.pop(self.turn.message_id, None)
            self.events.put(_END)

    def stop(self) -> None:
        self.turn.cancel.set()


_runs: dict[str, Run] = {}
_lock = threading.Lock()


def start(turn: Turn) -> Run:
    run = Run(turn)
    with _lock:
        _runs[turn.message_id] = run
    run.thread.start()
    return run


def get(message_id: str) -> Run | None:
    with _lock:
        return _runs.get(message_id)


def running_in(conversation_id: str) -> Run | None:
    with _lock:
        return next((r for r in _runs.values() if r.turn.conversation_id == conversation_id), None)


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream(run: Run, first: dict[str, Any]) -> AsyncIterator[str]:
    """把回答的事件按 SSE 格式输出。连接断开（生成器被关闭）时停止生成。"""
    loop = asyncio.get_running_loop()
    finished = False
    try:
        yield sse("start", first)
        while True:
            try:
                item = await loop.run_in_executor(None, run.events.get, True, 15)
            except queue.Empty:
                # 长时间没有事件（如模型排队、长检索）时发注释行，防止中间的代理断开连接
                yield ": keep-alive\n\n"
                continue
            if item is _END:
                finished = True
                return
            event, data = item
            yield sse(event, data)
            if event == "done":
                finished = True
                return
    finally:
        if not finished:
            logger.info("客户端断开连接，停止生成（%s）", run.turn.message_id)
            run.stop()


def recover_interrupted() -> int:
    """服务重启后，把上次没有生成完的回答标为出错（内容保留）。"""
    with SessionLocal() as db:
        ids = db.scalars(select(Message.id).where(Message.status == STATUS_GENERATING)).all()
        if ids:
            db.execute(
                update(Message)
                .where(Message.id.in_(ids))
                .values(
                    status=STATUS_ERROR,
                    error_code="INTERRUPTED",
                    error_message="服务重启，回答中断，请重新生成",
                )
            )
            db.commit()
        return len(ids)
