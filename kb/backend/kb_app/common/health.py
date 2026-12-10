"""健康检查：逐个检查依赖的组件，任何一个不可用时返回 503 并指出是哪个。"""

import logging
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from kb_app.common import clients
from kb_app.common.db import engine
from kb_app.config import get_settings

logger = logging.getLogger(__name__)


def _check_postgres() -> str:
    with engine.connect() as conn:
        return str(conn.execute(text("show server_version")).scalar())


def _check_redis() -> str:
    clients.get_redis().ping()
    return str(clients.get_redis().info("server")["redis_version"])


def _check_minio() -> str:
    exists = clients.get_minio().bucket_exists(get_settings().MINIO_BUCKET)
    return "桶已存在" if exists else "桶尚未创建"


def _check_milvus() -> str:
    return str(clients.get_milvus().get_server_version())


_CHECKS: dict[str, Callable[[], str]] = {
    "postgres": _check_postgres,
    "redis": _check_redis,
    "minio": _check_minio,
    "milvus": _check_milvus,
}


def register_check(name: str, check: Callable[[], str]) -> None:
    """增加一项检查，例如知识库服务检查认证服务是否可用。"""
    _CHECKS[name] = check


def check_all(names: tuple[str, ...] | None = None) -> dict[str, Any]:
    """逐个检查组件，返回每个组件的结果。names 为空时检查全部。"""
    components: dict[str, Any] = {}
    for name, check in _CHECKS.items():
        if names is not None and name not in names:
            continue
        started = time.perf_counter()
        try:
            info = check()
            components[name] = {"ok": True, "info": info}
        except Exception as exc:
            logger.warning("健康检查失败：%s：%s", name, exc)
            components[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
        components[name]["took_ms"] = round((time.perf_counter() - started) * 1000)
    return components


def make_router(names: tuple[str, ...] | None = None) -> APIRouter:
    """健康检查接口。各服务只检查自己用到的组件，例如认证服务只检查 postgres 和 redis。"""
    router = APIRouter(tags=["健康检查"])

    @router.get("/health", summary="检查服务进程及各依赖组件是否可用")
    def health() -> JSONResponse:
        components = check_all(names)
        ok = all(c["ok"] for c in components.values())
        return JSONResponse({"ok": ok, "components": components}, status_code=200 if ok else 503)

    return router
