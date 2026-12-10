"""向认证服务登记本服务的模块和资源（设计文档 20.4 节）。启动时和后台巡检每一轮都执行。"""

import logging

from kb_app import authclient, registry
from kb_app.common.db import SessionLocal

logger = logging.getLogger(__name__)


def register_with_auth() -> None:
    """向认证服务登记各模块（能力、资源类型），并把资源全量对一次账（设计文档 20.4 节）。

    认证服务暂时不可用时只记日志、不阻止启动；后台巡检每一轮都会再登记一次。
    """
    try:
        for module in registry.modules():
            authclient.register_module(module)
            with SessionLocal() as db:
                for rt in module.resource_types:
                    result = authclient.sync_resources(rt.type, rt.list_all(db))
                    if any(result.values()):
                        logger.info("与认证服务对账（%s）：%s", rt.label, result)
    except Exception as exc:
        logger.warning("向认证服务登记失败，稍后重试：%s", exc)
        return
    logger.debug("已向认证服务登记：%s", "、".join(m.title for m in registry.modules()))
