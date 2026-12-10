"""向认证服务登记门户模块和助手资源（设计文档 20.4、25.6 节）。

启动时登记一次；认证服务暂时不可用时不阻止启动，后台线程每分钟重试，成功后每 10 分钟全量对账一次。
"""

import logging
import threading

from sqlalchemy import select

from portal_app import authclient
from portal_app.chat.access import RESOURCE_ASSISTANT
from portal_app.common.db import SessionLocal
from portal_app.models import Assistant

logger = logging.getLogger(__name__)

MODULE_NAME = "portal"
MODULE_TITLE = "诊断助手"
RETRY_SECONDS = 60
SYNC_SECONDS = 600


def register_with_auth() -> bool:
    try:
        authclient.register_module(MODULE_NAME, MODULE_TITLE, [(RESOURCE_ASSISTANT, "助手")])
        with SessionLocal() as db:
            items = [(a.id, a.name, a.is_public) for a in db.scalars(select(Assistant))]
        result = authclient.sync_resources(RESOURCE_ASSISTANT, items)
        if any(result.values()):
            logger.info("与认证服务对账（助手）：%s", result)
        return True
    except Exception as exc:
        logger.warning("向认证服务登记失败，稍后重试：%s", exc)
        return False


class Registrar:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="auth-registrar", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        ok = register_with_auth()
        while not self._stop.wait(SYNC_SECONDS if ok else RETRY_SECONDS):
            ok = register_with_auth()
