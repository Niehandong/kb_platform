"""调用重排序模型（rerank）。

接口：POST {连接地址}/rerank，请求 {model, query, documents, top_n}，返回 results[].index / relevance_score。
Cohere、Jina、Xinference、vLLM 等都是这个格式。
"""

import logging
import time

import httpx

from kb_app.modelhub.embedding import EmbeddingError, ModelSpec, http_client

logger = logging.getLogger(__name__)

_RETRY_STATUS = {429, 500, 502, 503, 504}
# 检索时有人在等结果：只做很短的重试，仍不行就放弃重排序
_WAITS = (0.3, 1.0)
_TIMEOUT = 15.0


class RerankError(EmbeddingError):
    """重排序模型不可用或返回异常。message 会显示给操作者，不包含密钥。"""


def rerank_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/rerank"


def rerank(
    query: str, documents: list[str], spec: ModelSpec, *, timeout: float = _TIMEOUT, retry: bool = True
) -> list[float]:
    """给每篇文档打相关度分数，顺序与 documents 一致。retry=False 时不重试（识别模型类型时用）。"""
    waits = _WAITS if retry else ()
    if not documents:
        return []
    if not spec.api_key:
        raise RerankError(f"模型连接没有配置密钥，不能调用 {spec.name}")
    body = {"model": spec.name, "query": query, "documents": documents, "top_n": len(documents)}
    last_error = ""
    for attempt in range(len(waits) + 1):
        if attempt:
            wait = waits[attempt - 1]
            logger.warning(
                "重排序接口（%s）第 %s 次重试，%s 秒后进行：%s", spec.name, attempt, wait, last_error
            )
            time.sleep(wait)
        try:
            with http_client(timeout) as client:
                response = client.post(
                    rerank_url(spec.base_url), headers={"Authorization": f"Bearer {spec.api_key}"}, json=body
                )
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}"
            continue
        if response.status_code in _RETRY_STATUS:
            last_error = f"HTTP {response.status_code}"
            continue
        if response.status_code != 200:
            raise RerankError(
                f"重排序接口（{spec.name}）返回 HTTP {response.status_code}：{response.text[:200]}"
            )
        return extract_scores(response, len(documents))
    raise RerankError(f"重排序接口（{spec.name}）暂时不可用：{last_error}")


def extract_scores(response: httpx.Response, expected: int) -> list[float]:
    try:
        results = response.json()["results"]
        scores: list[float | None] = [None] * expected
        for item in results:
            scores[int(item["index"])] = float(item["relevance_score"])
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise RerankError("重排序接口返回的不是 rerank 格式（results[].index / relevance_score）") from exc
    if any(s is None for s in scores):
        raise RerankError(
            f"重排序接口只返回了 {sum(s is not None for s in scores)} 条，少于请求的 {expected} 条"
        )
    return [float(s) for s in scores]  # type: ignore[arg-type]
