"""模型连接：测试连通性、获取模型列表并识别类型、添加模型、取知识库要用的模型、首次启动时生成默认连接。"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from kb_app import registry
from kb_app.common.db import SessionLocal
from kb_app.config import get_settings
from kb_app.modelhub import crypto, embedding, rerank
from kb_app.modelhub.embedding import EmbeddingError, ModelSpec
from kb_app.modelhub.models import (
    MODEL_AVAILABLE,
    MODEL_OFFLINE,
    TYPE_EMBEDDING,
    TYPE_RERANK,
    ModelProvider,
    ProviderModel,
)

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER_NAME = "默认连接"
_PROBE_TEXT = "模型检测"
_LIST_TIMEOUT = 15.0
_PROBE_TIMEOUT = 20.0
_PROBE_WORKERS = 8


# ---------- 取模型 ----------

TYPE_NAMES = {TYPE_EMBEDDING: "向量模型", TYPE_RERANK: "重排序模型"}


def model_problem(db: Session, model_id: str | None, model_type: str = TYPE_EMBEDDING) -> str | None:
    """模型不能调用的原因；能调用时返回 None。"""
    label = TYPE_NAMES[model_type]
    if model_id is None:
        return f"知识库没有设置{label}"
    model = db.get(ProviderModel, model_id)
    if model is None or model.model_type != model_type:
        return f"知识库使用的{label}已不存在"
    provider = db.get(ModelProvider, model.provider_id)
    if provider is None or not provider.enabled:
        return f"{label} {model.name} 所在的模型连接已停用"
    if model.status == MODEL_OFFLINE:
        return f"{label} {model.name} 在最近一次获取模型列表时已从模型连接里消失"
    return None


def spec_for(db: Session, model_id: str | None, model_type: str = TYPE_EMBEDDING) -> ModelSpec:
    """调用模型所需的信息。模型不能用时抛出 EmbeddingError。"""
    problem = model_problem(db, model_id, model_type)
    if problem:
        raise EmbeddingError(problem)
    model = db.get(ProviderModel, model_id)
    provider = db.get(ModelProvider, model.provider_id)  # type: ignore[union-attr]
    try:
        key = crypto.decrypt(provider.api_key_encrypted)  # type: ignore[union-attr]
    except ValueError as exc:
        raise EmbeddingError(str(exc)) from exc
    return ModelSpec(
        model_id=model.id,  # type: ignore[union-attr]
        name=model.name,  # type: ignore[union-attr]
        dim=model.dim or 0,  # type: ignore[union-attr]
        base_url=provider.base_url,  # type: ignore[union-attr]
        api_key=key,
    )


def selectable_models(
    db: Session, model_type: str = TYPE_EMBEDDING
) -> list[tuple[ProviderModel, ModelProvider]]:
    """知识库可以选的模型：已启用、可用、所在连接也启用。"""
    rows = db.execute(
        select(ProviderModel, ModelProvider)
        .join(ModelProvider, ModelProvider.id == ProviderModel.provider_id)
        .where(
            ProviderModel.model_type == model_type,
            ProviderModel.enabled.is_(True),
            ProviderModel.status == MODEL_AVAILABLE,
            ModelProvider.enabled.is_(True),
        )
        .order_by(ProviderModel.is_default.desc(), ModelProvider.name, ProviderModel.name)
    ).all()
    return [(m, p) for m, p in rows]


def default_model(db: Session) -> ProviderModel | None:
    """新建知识库默认用的向量模型。"""
    models = selectable_models(db)
    for model, _ in models:
        if model.is_default:
            return model
    return models[0][0] if models else None


# ---------- 连通性、模型列表、添加模型 ----------


def list_model_names(base_url: str, api_key: str) -> list[str]:
    url = base_url.rstrip("/") + "/models"
    try:
        with embedding.http_client(_LIST_TIMEOUT) as client:
            response = client.get(url, headers={"Authorization": f"Bearer {api_key}"})
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"连不上 {url}：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise EmbeddingError(
            f"读取模型列表失败：{url} 返回 HTTP {response.status_code}：{response.text[:200]}"
        )
    try:
        names = [item["id"] for item in response.json()["data"]]
    except (ValueError, KeyError, TypeError) as exc:
        raise EmbeddingError(f"{url} 返回的内容不是 OpenAI 兼容的模型列表") from exc
    return [n for n in dict.fromkeys(names) if isinstance(n, str) and n]


def test_connection(base_url: str, api_key: str) -> dict:
    """测试连通性：能读到模型列表即为连通。不抛异常，失败原因放在 error 里。"""
    started = time.perf_counter()
    try:
        names = list_model_names(base_url, api_key)
    except EmbeddingError as exc:
        return {
            "ok": False,
            "took_ms": round((time.perf_counter() - started) * 1000),
            "model_count": 0,
            "error": str(exc),
        }
    return {
        "ok": True,
        "took_ms": round((time.perf_counter() - started) * 1000),
        "model_count": len(names),
        "error": None,
    }


def check_models(base_url: str, api_key: str, models: list[ProviderModel]) -> list[dict]:
    """逐个试调连接下已添加的模型，返回每个模型能否调用、耗时、问题。只读，不修改模型状态。"""

    def one(model: ProviderModel) -> dict:
        started = time.perf_counter()
        error = None
        dim = None
        if model.model_type == TYPE_EMBEDDING:
            dim = probe_embedding(base_url, api_key, model.name)
            if not dim:
                error = "按向量模型试调失败"
            elif model.dim and dim != model.dim:
                error = f"维度从 {model.dim} 变成了 {dim}，用它的知识库需要重建索引"
        elif not probe_rerank(base_url, api_key, model.name):
            error = "按重排序模型试调失败"
        return {
            "model_id": model.id,
            "name": model.name,
            "model_type": model.model_type,
            "ok": error is None,
            "took_ms": round((time.perf_counter() - started) * 1000),
            "dim": dim,
            "error": error,
        }

    if not models:
        return []
    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        return list(pool.map(one, models))


def probe_embedding(base_url: str, api_key: str, name: str) -> int | None:
    """用一句短文本试调 /embeddings，能返回向量就是向量模型，返回维度；否则返回 None。"""
    url = base_url.rstrip("/") + "/embeddings"
    try:
        with embedding.http_client(_PROBE_TIMEOUT) as client:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": name, "input": [_PROBE_TEXT]},
            )
        if response.status_code != 200:
            return None
        return len(embedding.extract_vectors(response, 1)[0])
    except (httpx.HTTPError, EmbeddingError):
        return None


def probe_rerank(base_url: str, api_key: str, name: str) -> bool:
    """用一个查询和两篇短文试调 /rerank，能返回分数就是重排序模型。"""
    spec = ModelSpec(model_id="", name=name, dim=0, base_url=base_url, api_key=api_key)
    try:
        rerank.rerank(_PROBE_TEXT, ["模型检测", "无关内容"], spec, timeout=_PROBE_TIMEOUT, retry=False)
        return True
    except EmbeddingError:
        return False


def _detect_type(base_url: str, api_key: str, name: str) -> tuple[str | None, int | None]:
    dim = probe_embedding(base_url, api_key, name)
    if dim:
        return TYPE_EMBEDDING, dim
    if probe_rerank(base_url, api_key, name):
        return TYPE_RERANK, None
    return None, None


def discover(db: Session, provider: ModelProvider) -> list[dict]:
    """获取连接的模型列表，逐个试调识别类型，并更新已添加模型的状态。

    不自动添加：由管理员从清单里选择。连接里已没有的已添加模型标为下线（已被知识库使用的模型不能凭空消失）。
    """
    now = datetime.now(UTC)
    provider.last_checked_at = now
    try:
        key = crypto.decrypt(provider.api_key_encrypted)
        names = list_model_names(provider.base_url, key)
    except (EmbeddingError, ValueError) as exc:
        provider.last_check_error = str(exc)[:2000]
        db.commit()
        raise EmbeddingError(provider.last_check_error) from exc

    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        detected = dict(
            zip(names, pool.map(lambda n: _detect_type(provider.base_url, key, n), names), strict=True)
        )

    existing = {
        m.name: m for m in db.scalars(select(ProviderModel).where(ProviderModel.provider_id == provider.id))
    }
    for name, model in existing.items():
        if name in detected:
            model.status, model.checked_at = MODEL_AVAILABLE, now
            dim = detected[name][1]
            if model.model_type == TYPE_EMBEDDING and dim and dim != model.dim:
                logger.warning("模型 %s 的维度从 %s 变为 %s，用它的知识库需要重建索引", name, model.dim, dim)
                model.dim = dim
        else:
            model.status = MODEL_OFFLINE
    provider.last_check_error = None
    db.commit()
    logger.info(
        "获取模型连接 %s 的模型列表：共 %s 个，向量模型 %s 个，重排序模型 %s 个",
        provider.name,
        len(names),
        sum(t == TYPE_EMBEDDING for t, _ in detected.values()),
        sum(t == TYPE_RERANK for t, _ in detected.values()),
    )
    return [
        {
            "name": name,
            "detected_type": model_type,
            "dim": dim,
            "added_model_id": existing[name].id if name in existing else None,
            "added_type": existing[name].model_type if name in existing else None,
        }
        for name, (model_type, dim) in detected.items()
    ]


def add_models(
    db: Session, provider: ModelProvider, items: list[tuple[str, str]]
) -> tuple[list[ProviderModel], list[dict]]:
    """按所选类型试调一次，能用的添加到连接下。返回（添加的模型，失败的 [{name, reason}]）。不提交。"""
    key = crypto.decrypt(provider.api_key_encrypted)
    existing = {
        m.name for m in db.scalars(select(ProviderModel).where(ProviderModel.provider_id == provider.id))
    }
    todo = [(name, model_type) for name, model_type in items if name not in existing]
    failed = [{"name": name, "reason": "已经添加过"} for name, _ in items if name in existing]

    def check(item: tuple[str, str]) -> tuple[str, str, int | None, bool]:
        name, model_type = item
        if model_type == TYPE_EMBEDDING:
            dim = probe_embedding(provider.base_url, key, name)
            return name, model_type, dim, bool(dim)
        return name, model_type, None, probe_rerank(provider.base_url, key, name)

    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        results = list(pool.map(check, todo))
    now = datetime.now(UTC)
    added: list[ProviderModel] = []
    for name, model_type, dim, ok in results:
        if not ok:
            failed.append({"name": name, "reason": f"按{TYPE_NAMES[model_type]}试调失败，请确认模型类型"})
            continue
        model = ProviderModel(
            provider_id=provider.id, name=name, model_type=model_type, dim=dim, checked_at=now
        )
        db.add(model)
        added.append(model)
    db.flush()
    _ensure_one_default(db)
    return added, failed


def _ensure_one_default(db: Session) -> None:
    """还没有默认向量模型时，把第一个可选的设为默认。"""
    if db.scalar(select(ProviderModel.id).where(ProviderModel.is_default.is_(True)).limit(1)):
        return
    first = default_model(db)
    if first is not None:
        first.is_default = True


def set_default(db: Session, model: ProviderModel) -> None:
    db.execute(
        update(ProviderModel).where(ProviderModel.model_type == TYPE_EMBEDDING).values(is_default=False)
    )
    model.is_default = True


# ---------- 首次启动 ----------


def ensure_default_provider() -> None:
    """还没有任何模型连接时，用部署配置里的 EMBEDDING_* 生成一个默认连接。不发起网络请求。

    第一期建的、还没有登记模型的知识库由知识库模块在启动时补上（kb_app.kb.hooks.on_startup）。"""
    settings = get_settings()
    with SessionLocal() as db:
        if db.scalar(select(ModelProvider.id).limit(1)) is None:
            if not (settings.EMBEDDING_URL and settings.EMBEDDING_API_KEY):
                logger.info("没有配置 EMBEDDING_URL 和 EMBEDDING_API_KEY，请平台管理员在界面上添加模型连接")
                return
            base_url = settings.EMBEDDING_URL.rstrip("/").removesuffix("/embeddings")
            provider = ModelProvider(
                name=DEFAULT_PROVIDER_NAME,
                base_url=base_url,
                api_key_encrypted=crypto.encrypt(settings.EMBEDDING_API_KEY),
                api_key_hint=crypto.hint(settings.EMBEDDING_API_KEY),
                created_by="system",
            )
            db.add(provider)
            db.flush()
            db.add(
                ProviderModel(
                    provider_id=provider.id,
                    name=settings.EMBEDDING_MODEL,
                    model_type=TYPE_EMBEDDING,
                    dim=settings.EMBEDDING_DIM,
                    is_default=True,
                )
            )
            db.flush()
            logger.info("已根据部署配置创建默认模型连接 %s（%s）", base_url, settings.EMBEDDING_MODEL)

        db.commit()


def model_usage(db: Session, model_ids: list[str]) -> dict[str, int]:
    """各模型被多少对象使用（如知识库），由各模块登记的 model_usage 汇总。"""
    total: dict[str, int] = {}
    if not model_ids:
        return total
    for module in registry.modules():
        if module.model_usage is None:
            continue
        for model_id, n in module.model_usage(db, model_ids).items():
            total[model_id] = total.get(model_id, 0) + n
    return total
