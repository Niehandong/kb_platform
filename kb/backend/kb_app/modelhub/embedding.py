"""调用向量模型（OpenAI 兼容接口）。

每个知识库有自己的向量模型（见 kb_app.modelhub），调用时传入 ModelSpec。入库和查询必须用同一个模型。
"""

import logging
import time
from dataclasses import dataclass

import httpx

from kb_app.config import get_settings

logger = logging.getLogger(__name__)

_RETRY_STATUS = {429, 500, 502, 503, 504}
_MAX_WAIT_SECONDS = 30
# 查询时有人在等结果：只做几次很短的重试，仍不行就尽快报错，由调用方决定是否改用关键字检索
_QUERY_WAITS = (0.2, 0.5, 1.0)
_QUERY_TIMEOUT = 10.0


class EmbeddingError(Exception):
    """向量模型不可用或返回异常。message 会显示给操作者，不包含密钥。"""


@dataclass(frozen=True)
class ModelSpec:
    """调用一个向量模型所需的全部信息。"""

    model_id: str
    name: str
    dim: int
    base_url: str
    api_key: str = ""

    @property
    def embeddings_url(self) -> str:
        return self.base_url.rstrip("/") + "/embeddings"

    def __repr__(self) -> str:  # 不让密钥出现在日志和异常里
        return f"ModelSpec(name={self.name!r}, dim={self.dim}, base_url={self.base_url!r})"


def http_client(timeout: float) -> httpx.Client:
    """所有对模型接口的请求都从这里创建客户端，测试时替换成假的接口。"""
    return httpx.Client(timeout=timeout)


def embed_query(text: str, spec: ModelSpec) -> list[float]:
    """把查询文本转成向量。与入库用同一个模型，但重试等待很短。"""
    return _embed([text], spec, waits=_QUERY_WAITS, timeout=_QUERY_TIMEOUT)[0]


def embed_texts(texts: list[str], spec: ModelSpec) -> list[list[float]]:
    """把一批文本转成向量，顺序与输入一致。用于入库：分批请求，遇到限流或临时故障耐心重试。"""
    waits = tuple(
        min(2**attempt, _MAX_WAIT_SECONDS) for attempt in range(1, get_settings().EMBEDDING_MAX_RETRIES + 1)
    )
    return _embed(texts, spec, waits=waits, timeout=120.0)


def _embed(
    texts: list[str], spec: ModelSpec, *, waits: tuple[float, ...], timeout: float
) -> list[list[float]]:
    if not spec.api_key:
        raise EmbeddingError(f"模型连接没有配置密钥，不能调用 {spec.name}")
    if not texts:
        return []
    headers = {"Authorization": f"Bearer {spec.api_key}"}
    batch_size = get_settings().EMBEDDING_BATCH_SIZE
    vectors: list[list[float]] = []
    with http_client(timeout) as client:
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            vectors.extend(_embed_batch(client, headers, spec, batch, waits))
    return vectors


def _embed_batch(
    client: httpx.Client, headers: dict[str, str], spec: ModelSpec, batch: list[str], waits: tuple[float, ...]
) -> list[list[float]]:
    """请求一批。waits 是每次重试前等待的秒数，长度即最多重试的次数。"""
    payload = {"model": spec.name, "input": batch}
    last_error = ""
    for attempt in range(len(waits) + 1):
        if attempt:
            wait = waits[attempt - 1]
            logger.warning(
                "向量接口（%s）第 %s 次重试，%s 秒后进行：%s", spec.name, attempt, wait, last_error
            )
            time.sleep(wait)
        try:
            response = client.post(spec.embeddings_url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            last_error = f"网络错误：{type(exc).__name__}"
            continue
        if response.status_code in _RETRY_STATUS:
            last_error = f"HTTP {response.status_code}"
            continue
        if response.status_code != 200:
            raise EmbeddingError(
                f"向量接口（{spec.name}）返回 HTTP {response.status_code}：{response.text[:200]}"
            )
        vectors = extract_vectors(response, len(batch))
        if any(len(v) != spec.dim for v in vectors):
            raise EmbeddingError(
                f"向量模型 {spec.name} 返回的维度是 {len(vectors[0])}，与登记的 {spec.dim} 不一致，"
                "请平台管理员重新检测模型连接"
            )
        return vectors
    raise EmbeddingError(f"向量接口（{spec.name}）连续失败 {len(waits) + 1} 次，最后一次：{last_error}")


def extract_vectors(response: httpx.Response, expected: int) -> list[list[float]]:
    try:
        items = sorted(response.json()["data"], key=lambda item: item.get("index", 0))
        vectors = [item["embedding"] for item in items]
    except (ValueError, KeyError, TypeError) as exc:
        raise EmbeddingError(f"向量接口返回的内容无法识别：{response.text[:200]}") from exc
    if len(vectors) != expected:
        raise EmbeddingError(f"向量接口返回 {len(vectors)} 条，与请求的 {expected} 条不符")
    if not all(
        isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v[:5]) for v in vectors
    ):
        raise EmbeddingError("向量接口返回的不是数值向量")
    return vectors
