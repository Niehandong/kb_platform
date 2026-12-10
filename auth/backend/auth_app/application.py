"""认证服务入口（设计文档第 20 章）：登录、账号、分组、密钥、授权、账号能力，以及给其他服务用的内部接口。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from auth_app.auth import (
    api_accounts,
    api_auth,
    api_groups,
    api_internal,
    api_modules,
    api_open,
    api_operation_logs,
)
from auth_app.auth.bootstrap import ensure_initial_admin
from auth_app.common import health
from auth_app.common.errors import register_error_handlers
from auth_app.common.logging import setup_logging
from auth_app.config import get_settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging("auth")
    get_settings().resolve_secret_key()
    ensure_initial_admin()
    logger.info("认证服务已启动")
    yield
    logger.info("认证服务已停止")


app = FastAPI(
    title="知识库平台 · 认证服务",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/v1/auth/docs",
    redoc_url=None,
    openapi_url="/api/v1/auth/openapi.json",
)
register_error_handlers(app)
app.include_router(health.make_router(("postgres", "redis")), prefix="/api/v1/auth")
app.include_router(api_auth.router, prefix="/api/v1")
app.include_router(api_accounts.router, prefix="/api/v1")
app.include_router(api_groups.router, prefix="/api/v1")
app.include_router(api_modules.router, prefix="/api/v1")
app.include_router(api_operation_logs.router, prefix="/api/v1")
app.include_router(api_open.router, prefix="/open/v1")
app.include_router(api_internal.router)
