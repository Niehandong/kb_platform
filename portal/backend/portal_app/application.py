"""门户服务入口（设计文档第 25 章）：诊断助手的聊天接口和门户管理接口。身份和权限都交给认证服务。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from portal_app.admin import api as admin_api
from portal_app.authclient.client import ping as auth_ping
from portal_app.chat import api as chat_api
from portal_app.chat import runs
from portal_app.chat.catalog import ensure_default_provider
from portal_app.common import health
from portal_app.common.errors import register_error_handlers
from portal_app.common.logging import setup_logging
from portal_app.config import get_settings
from portal_app.registration import Registrar

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging("portal")
    get_settings().resolve_secret_key()
    ensure_default_provider()
    interrupted = runs.recover_interrupted()
    if interrupted:
        logger.info("上次没有生成完的回答 %s 条，已标为中断", interrupted)
    registrar = Registrar()
    registrar.start()
    logger.info("门户服务已启动")
    yield
    registrar.stop()
    logger.info("门户服务已停止")


app = FastAPI(
    title="诊断助手平台 · 门户服务",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/v1/portal/docs",
    redoc_url=None,
    openapi_url="/api/v1/portal/openapi.json",
)
register_error_handlers(app)
health.register_check("auth", auth_ping)
app.include_router(health.make_router(), prefix="/api/v1/portal")
app.include_router(chat_api.router, prefix="/api/v1")
app.include_router(admin_api.router, prefix="/api/v1")
