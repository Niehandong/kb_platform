"""接口进程入口。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import modules_api, registry
from app.audit import api as audit_api
from app.auth.bootstrap import ensure_initial_admin
from app.common import clients, health
from app.common.errors import register_error_handlers
from app.common.logging import setup_logging
from app.config import get_settings
from app.modelhub import api as modelhub_api
from app.modelhub.service import ensure_default_provider
from app.ops import api as ops_api
from app.ops.watch import Watcher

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
    ensure_initial_admin()
    ensure_default_provider()
    for module in registry.modules():
        if module.on_startup is not None:
            module.on_startup()
    logger.info("已启用的模块：%s", "、".join(m.title for m in registry.modules()))
    watcher = Watcher()
    watcher.start()
    logger.info("接口进程已启动")
    yield
    watcher.stop()
    logger.info("接口进程已停止")


app = FastAPI(
    title="知识库平台",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/v1/docs",
    redoc_url=None,
    openapi_url="/api/v1/openapi.json",
)
register_error_handlers(app)
# 平台公共部分
app.include_router(health.router, prefix="/api/v1")
app.include_router(modules_api.router, prefix="/api/v1")
app.include_router(audit_api.router, prefix="/api/v1")
app.include_router(modelhub_api.router, prefix="/api/v1")
app.include_router(ops_api.router, prefix="/api/v1")
# 各模块（认证模块总是启用，其余按 MODULES 配置）
for _module in registry.modules():
    for _router, _prefix in _module.routers:
        app.include_router(_router, prefix=_prefix)
