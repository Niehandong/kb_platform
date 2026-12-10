"""调用对话模型（OpenAI 兼容的 /chat/completions，流式）。不用智能体框架（设计文档 25.2 节第 12 条）。

- 一律流式调用：文字一段一段交给 on_delta；停止生成时在两段之间中断，连接随即关闭。
- 工具调用的参数分段到达，按 index 拼起来。
- 每个模型有同时调用数上限（设计文档 25.9 节），超出时排队；开始排队时调用 on_queue 一次。
"""

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from portal_app.common.errors import AppError
from portal_app.config import get_settings

logger = logging.getLogger(__name__)


class Cancelled(Exception):
    """用户停止了生成，或客户端断开了连接。"""


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    base_url: str
    api_key: str
    max_concurrency: int


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str

    def args(self) -> dict[str, Any]:
        try:
            value = json.loads(self.arguments or "{}")
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}


@dataclass
class Completion:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)

    def as_message(self) -> dict[str, Any]:
        """放回对话历史里的 assistant 消息。"""
        message: dict[str, Any] = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in self.tool_calls
            ]
        return message


# ---------- 并发上限 ----------

_limits: dict[str, threading.BoundedSemaphore] = {}
_limits_lock = threading.Lock()


def _semaphore(spec: ModelSpec) -> threading.BoundedSemaphore:
    with _limits_lock:
        key = f"{spec.id}:{spec.max_concurrency}"
        if key not in _limits:
            _limits[key] = threading.BoundedSemaphore(max(1, spec.max_concurrency))
        return _limits[key]


class _Slot:
    """占用模型的一个调用名额。拿不到时排队，排队期间也响应停止。"""

    def __init__(self, spec: ModelSpec, cancel: threading.Event, on_queue: Callable[[], None] | None):
        self.semaphore = _semaphore(spec)
        self.cancel = cancel
        self.on_queue = on_queue

    def __enter__(self) -> None:
        if self.semaphore.acquire(blocking=False):
            return
        if self.on_queue:
            self.on_queue()
        deadline = time.monotonic() + get_settings().AGENT_QUEUE_TIMEOUT_SECONDS
        while not self.semaphore.acquire(timeout=0.5):
            if self.cancel.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise AppError(503, "MODEL_BUSY", "模型繁忙，排队超时。可以稍后再试，或手动换一个模型")

    def __exit__(self, *_: object) -> None:
        self.semaphore.release()


# ---------- 调用 ----------

_client: httpx.Client | None = None


def set_client(client: httpx.Client | None) -> None:
    """替换底层客户端。测试里可换成假的模型接口。"""
    global _client
    _client = client


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        timeout = get_settings().AGENT_CALL_TIMEOUT_SECONDS
        _client = httpx.Client(timeout=httpx.Timeout(timeout, connect=10))
    return _client


def _model_error(spec: ModelSpec, detail: str) -> AppError:
    logger.warning("调用对话模型 %s 失败：%s", spec.name, detail)
    return AppError(
        502,
        "MODEL_UNAVAILABLE",
        f"模型 {spec.name} 暂时不可用，可以稍后再试，或手动换一个模型",
        {"model": spec.name, "reason": detail[:300]},
    )


def chat(
    spec: ModelSpec,
    messages: list[dict[str, Any]],
    *,
    cancel: threading.Event,
    tools: list[dict[str, Any]] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_queue: Callable[[], None] | None = None,
    temperature: float = 0.3,
    max_tokens: int | None = None,
) -> Completion:
    body: dict[str, Any] = {
        "model": spec.name,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": temperature,
    }
    if tools:
        body["tools"] = tools
    if max_tokens:
        body["max_tokens"] = max_tokens
    headers = {"Content-Type": "application/json"}
    if spec.api_key:
        headers["Authorization"] = f"Bearer {spec.api_key}"
    url = spec.base_url.rstrip("/") + "/chat/completions"

    result = Completion()
    calls: dict[int, ToolCall] = {}
    with _Slot(spec, cancel, on_queue):
        if cancel.is_set():
            raise Cancelled()
        try:
            with _get_client().stream("POST", url, json=body, headers=headers) as response:
                if response.status_code >= 400:
                    response.read()
                    raise _model_error(spec, f"HTTP {response.status_code}: {response.text[:300]}")
                for line in response.iter_lines():
                    if cancel.is_set():
                        raise Cancelled()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("usage"):
                        result.usage = {k: v for k, v in chunk["usage"].items() if isinstance(v, int)}
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if text:
                            result.content += text
                            if on_delta:
                                on_delta(text)
                        for part in delta.get("tool_calls") or []:
                            index = part.get("index", len(calls))
                            call = calls.setdefault(index, ToolCall(id="", name="", arguments=""))
                            call.id = part.get("id") or call.id
                            function = part.get("function") or {}
                            call.name += function.get("name") or ""
                            call.arguments += function.get("arguments") or ""
                        if choice.get("finish_reason"):
                            result.finish_reason = choice["finish_reason"]
        except httpx.HTTPError as exc:
            if cancel.is_set():
                raise Cancelled() from exc
            raise _model_error(spec, f"{type(exc).__name__}: {exc}") from exc
    result.tool_calls = [
        ToolCall(id=c.id or f"call_{i}", name=c.name, arguments=c.arguments)
        for i, c in sorted(calls.items())
        if c.name
    ]
    return result


def probe_tools(spec: ModelSpec) -> bool:
    """试调一次，看模型会不会按要求调用工具（添加模型、检测时用）。"""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_time",
                "description": "查询某个城市的当前时间",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            },
        }
    ]
    messages = [
        {"role": "system", "content": "需要时调用工具。"},
        {"role": "user", "content": "北京现在几点？请调用工具查询。"},
    ]
    result = chat(spec, messages, cancel=threading.Event(), tools=tools, max_tokens=200, temperature=0)
    return any(c.name == "get_time" for c in result.tool_calls)


def list_models(base_url: str, api_key: str) -> list[str]:
    """读取连接上的模型列表（GET /models）。"""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        response = _get_client().get(base_url.rstrip("/") + "/models", headers=headers, timeout=20)
    except httpx.HTTPError as exc:
        raise AppError(502, "PROVIDER_UNREACHABLE", f"连接不上：{type(exc).__name__}: {exc}"[:300]) from exc
    if response.status_code >= 400:
        raise AppError(
            502, "PROVIDER_UNREACHABLE", f"接口返回 HTTP {response.status_code}：{response.text[:200]}"
        )
    try:
        data = response.json().get("data") or []
        return sorted({str(m["id"]) for m in data if isinstance(m, dict) and m.get("id")})
    except (ValueError, AttributeError) as exc:
        raise AppError(502, "PROVIDER_UNREACHABLE", "返回的模型列表无法识别") from exc
