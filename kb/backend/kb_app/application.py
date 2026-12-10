"""知识库服务入口（设计文档第 20 章）。身份和权限都交给认证服务，见 kb_app.authclient。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from kb_app import registry
from kb_app.authclient.client import ping as auth_ping
from kb_app.common import clients, health
from kb_app.common.errors import register_error_handlers
from kb_app.common.logging import setup_logging
from kb_app.config import get_settings
from kb_app.modelhub import api as modelhub_api
from kb_app.modelhub.service import ensure_default_provider
from kb_app.ops import api as ops_api
from kb_app.ops.registration import register_with_auth
from kb_app.ops.watch import Watcher

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging("api")
    get_settings().resolve_secret_key()
    try:
        clients.ensure_bucket()
    except Exception as exc:
        # 存储暂时不可用不阻止启动，健康检查会如实反映
        logger.warning("创建存储桶失败，稍后可通过健康检查确认：%s", exc)
    ensure_default_provider()
    register_with_auth()
    for module in registry.modules():
        if module.on_startup is not None:
            module.on_startup()
    logger.info("已启用的模块：%s", "、".join(m.title for m in registry.modules()))
    watcher = Watcher()
    watcher.start()
    logger.info("知识库服务已启动")
    yield
    watcher.stop()
    logger.info("知识库服务已停止")


app = FastAPI(
    title="知识库平台 · 知识库服务",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/v1/docs",
    redoc_url=None,
    openapi_url="/api/v1/openapi.json",
)
register_error_handlers(app)
# 平台公共部分（认证、账号、操作日志、模块说明在认证服务里）
health.register_check("auth", auth_ping)
app.include_router(health.make_router(), prefix="/api/v1")
app.include_router(modelhub_api.router, prefix="/api/v1")
app.include_router(ops_api.router, prefix="/api/v1")
# 业务模块（按 MODULES 配置）
for _module in registry.modules():
    for _router, _prefix in _module.routers:
        app.include_router(_router, prefix=_prefix)
