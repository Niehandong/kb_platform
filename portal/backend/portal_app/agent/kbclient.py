"""调用知识库服务（设计文档 25.5 节）。把用户的登录凭证原样转过去，知识库服务照常向认证服务鉴权，门户不能冒充别人。"""

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from portal_app.common.errors import AppError
from portal_app.config import get_settings

logger = logging.getLogger(__name__)

_client: httpx.Client | None = None


def set_client(client: httpx.Client | None) -> None:
    """替换底层客户端。测试里换成知识库服务应用的测试客户端。"""
    global _client
    _client = client


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.Client(base_url=settings.KB_URL, timeout=settings.KB_TIMEOUT_SECONDS)
    return _client


def _call(method: str, path: str, token: str, **kwargs: Any) -> Any:
    try:
        response = _get_client().request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    except httpx.HTTPError as exc:
        logger.warning("调用知识库服务失败：%s %s：%s", method, path, exc)
        raise AppError(503, "KB_UNAVAILABLE", "知识库服务暂时不可用，请稍后再试") from exc
    if response.status_code >= 400:
        try:
            body = response.json()
            raise AppError(response.status_code, body["code"], body["message"], body.get("detail") or {})
        except (ValueError, KeyError, TypeError):
            raise AppError(503, "KB_UNAVAILABLE", "知识库服务暂时不可用，请稍后再试") from None
    return response.json()


@dataclass(frozen=True)
class Hit:
    kb_id: str
    kb_name: str
    doc_id: str
    doc_name: str
    chunk_id: str
    content: str
    score: float


@dataclass(frozen=True)
class SearchResult:
    retrieval_id: str
    hits: list[Hit]


def search(
    token: str, query: str, kb_ids: list[str], *, assistant_id: str | None, conversation_id: str | None
) -> SearchResult:
    body = {
        "query": query,
        "kb_ids": kb_ids,
        "source": "portal",
        "assistant_id": assistant_id,
        "conversation_id": conversation_id,
    }
    data = _call("POST", "/api/v1/retrieval/search", token, json=body)
    hits = [
        Hit(
            kb_id=h["kb_id"],
            kb_name=h["kb_name"],
            doc_id=h["doc_id"],
            doc_name=h["doc_name"],
            chunk_id=h["chunk_id"],
            content=h["content"],
            score=float(h["score"]),
        )
        for h in data.get("results", [])
    ]
    return SearchResult(retrieval_id=data.get("retrieval_id", ""), hits=hits)


def knowledge_bases(token: str) -> list[dict[str, Any]]:
    """当前用户能访问的知识库（管理员绑定知识库时选择用）。"""
    return _call("GET", "/api/v1/knowledge-bases", token)
