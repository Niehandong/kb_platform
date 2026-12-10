"""调用认证服务内部接口的 HTTP 客户端（设计文档 20.5 节）。

认证服务返回的错误原样转成 AppError（状态码、code、message、detail 都不变），调用方看到的错误与拆分前一致；
连不上认证服务时返回 503 AUTH_UNAVAILABLE。不做缓存，权限变更立即生效。
"""

import logging
from typing import Any

import httpx

from portal_app.common import internal
from portal_app.common.errors import AppError
from portal_app.config import get_settings

logger = logging.getLogger(__name__)

_client: httpx.Client | None = None


def set_client(client: httpx.Client | None) -> None:
    """替换底层客户端。测试里换成认证服务应用的测试客户端。"""
    global _client
    _client = client


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.Client(base_url=settings.AUTH_URL, timeout=settings.AUTH_TIMEOUT_SECONDS)
    return _client


def call(method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None) -> Any:
    """调用 /internal/auth{path}，返回解析后的 JSON。"""
    try:
        response = _get_client().request(
            method,
            f"/internal/auth{path}",
            json=json,
            params=params,
            headers={internal.HEADER: internal.internal_token()},
        )
    except httpx.HTTPError as exc:
        logger.warning("调用认证服务失败：%s %s：%s", method, path, exc)
        raise AppError(503, "AUTH_UNAVAILABLE", "认证服务暂时不可用，请稍后再试") from exc
    if response.status_code >= 400:
        try:
            body = response.json()
            raise AppError(response.status_code, body["code"], body["message"], body.get("detail") or {})
        except (ValueError, KeyError, TypeError):
            logger.warning("认证服务返回了无法识别的错误：%s %s：%s", method, path, response.status_code)
            raise AppError(503, "AUTH_UNAVAILABLE", "认证服务暂时不可用，请稍后再试") from None
    return response.json()


def ping() -> str:
    """健康检查用：认证服务能否连通、内部凭证是否一致。"""
    call("POST", "/names", json={})
    return "可用"
