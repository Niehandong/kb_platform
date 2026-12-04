"""模型连接：检测模型列表、取知识库要用的模型、首次启动时生成默认连接。"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.common.db import SessionLocal
from app.config import get_settings
from app.ingest import embedding
from app.ingest.embedding import EmbeddingError, ModelSpec
from app.modelhub import crypto
from app.modelhub.models import MODEL_AVAILABLE, MODEL_OFFLINE, EmbeddingModel, ModelProvider

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER_NAME = "默认连接"
_PROBE_TEXT = "向量模型检测"
_LIST_TIMEOUT = 15.0
_PROBE_TIMEOUT = 20.0
_PROBE_WORKERS = 8


# ---------- 取模型 ----------


def model_problem(db: Session, model_id: str | None) -> str | None:
    """模型不能调用的原因；能调用时返回 None。"""
    if model_id is None:
        return "知识库没有设置向量模型"
    model = db.get(EmbeddingModel, model_id)
    if model is None:
        return "知识库使用的向量模型已不存在"
    provider = db.get(ModelProvider, model.provider_id)
    if provider is None or not provider.enabled:
        return f"向量模型 {model.name} 所在的模型连接已停用"
    if model.status == MODEL_OFFLINE:
        return f"向量模型 {model.name} 在最近一次检测中已从模型连接里消失"
    return None


def spec_for(db: Session, model_id: str | None) -> ModelSpec:
    """知识库调用向量模型所需的信息。模型不能用时抛出 EmbeddingError。"""
    problem = model_problem(db, model_id)
    if problem:
        raise EmbeddingError(problem)
    model = db.get(EmbeddingModel, model_id)
    provider = db.get(ModelProvider, model.provider_id)  # type: ignore[union-attr]
    try:
        key = crypto.decrypt(provider.api_key_encrypted)  # type: ignore[union-attr]
    except ValueError as exc:
        raise EmbeddingError(str(exc)) from exc
    return ModelSpec(model_id=model.id, name=model.name, dim=model.dim, base_url=provider.base_url, api_key=key)  # type: ignore[union-attr]


def selectable_models(db: Session) -> list[tuple[EmbeddingModel, ModelProvider]]:
    """建库或更换模型时可以选的模型：已启用、可用、所在连接也启用。"""
    rows = db.execute(
        select(EmbeddingModel, ModelProvider)
        .join(ModelProvider, ModelProvider.id == EmbeddingModel.provider_id)
        .where(
            EmbeddingModel.enabled.is_(True),
            EmbeddingModel.status == MODEL_AVAILABLE,
            ModelProvider.enabled.is_(True),
        )
        .order_by(EmbeddingModel.is_default.desc(), ModelProvider.name, EmbeddingModel.name)
    ).all()
    return [(m, p) for m, p in rows]


def default_model(db: Session) -> EmbeddingModel | None:
    models = selectable_models(db)
    for model, _ in models:
        if model.is_default:
            return model
    return models[0][0] if models else None


# ---------- 检测 ----------


def _list_model_names(base_url: str, api_key: str) -> list[str]:
    url = base_url.rstrip("/") + "/models"
    try:
        with embedding.http_client(_LIST_TIMEOUT) as client:
            response = client.get(url, headers={"Authorization": f"Bearer {api_key}"})
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"连不上 {url}：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise EmbeddingError(f"读取模型列表失败：{url} 返回 HTTP {response.status_code}：{response.text[:200]}")
    try:
        names = [item["id"] for item in response.json()["data"]]
    except (ValueError, KeyError, TypeError) as exc:
        raise EmbeddingError(f"{url} 返回的内容不是 OpenAI 兼容的模型列表") from exc
    return [n for n in dict.fromkeys(names) if isinstance(n, str) and n]


def _probe(base_url: str, api_key: str, name: str) -> int | None:
    """用一句短文本试调，能返回向量的就是向量模型，返回维度；否则返回 None。"""
    url = base_url.rstrip("/") + "/embeddings"
    try:
        with embedding.http_client(_PROBE_TIMEOUT) as client:
            response = client.post(
                url, headers={"Authorization": f"Bearer {api_key}"}, json={"model": name, "input": [_PROBE_TEXT]}
            )
        if response.status_code != 200:
            return None
        return len(embedding.extract_vectors(response, 1)[0])
    except (httpx.HTTPError, EmbeddingError):
        return None


def detect(db: Session, provider: ModelProvider) -> dict:
    """读取连接的模型列表，逐个试调识别向量模型。

    只新增和更新，不删除：已被知识库使用的模型不能凭空消失；连接里已没有的标记为 offline。
    """
    now = datetime.now(UTC)
    provider.last_checked_at = now
    try:
        key = crypto.decrypt(provider.api_key_encrypted)
        names = _list_model_names(provider.base_url, key)
    except (EmbeddingError, ValueError) as exc:
        provider.last_check_error = str(exc)[:2000]
        db.commit()
        raise EmbeddingError(provider.last_check_error) from exc

    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        dims = dict(zip(names, pool.map(lambda n: _probe(provider.base_url, key, n), names), strict=True))
    found = {name: dim for name, dim in dims.items() if dim}

    existing = {m.name: m for m in db.scalars(select(EmbeddingModel).where(EmbeddingModel.provider_id == provider.id))}
    added, changed = [], []
    for name, dim in found.items():
        model = existing.get(name)
        if model is None:
            db.add(EmbeddingModel(provider_id=provider.id, name=name, dim=dim, checked_at=now))
            added.append(name)
            continue
        if model.dim != dim:
            changed.append(name)
        model.dim, model.status, model.checked_at = dim, MODEL_AVAILABLE, now
    offline = [m.name for name, m in existing.items() if name not in found and m.status != MODEL_OFFLINE]
    for name, model in existing.items():
        if name not in found:
            model.status = MODEL_OFFLINE
    provider.last_check_error = None
    db.flush()
    _ensure_one_default(db)
    db.commit()
    logger.info(
        "检测模型连接 %s：共 %s 个模型，向量模型 %s 个，新增 %s，维度变化 %s，下线 %s",
        provider.name, len(names), len(found), added, changed, offline,
    )
    return {
        "total_models": len(names),
        "embedding_models": sorted(found),
        "added": added,
        "dim_changed": changed,
        "offline": offline,
    }


def _ensure_one_default(db: Session) -> None:
    """还没有默认模型时，把第一个可选的设为默认。"""
    if db.scalar(select(EmbeddingModel.id).where(EmbeddingModel.is_default.is_(True)).limit(1)):
        return
    first = default_model(db)
    if first is not None:
        first.is_default = True


def set_default(db: Session, model: EmbeddingModel) -> None:
    db.execute(update(EmbeddingModel).values(is_default=False))
    model.is_default = True


# ---------- 首次启动 ----------


def ensure_default_provider() -> None:
    """还没有任何模型连接时，用部署配置里的 EMBEDDING_* 生成一个默认连接，
    并把没有设置模型的知识库（第一期建的库）归到对应的模型下。不发起网络请求。"""
    settings = get_settings()
    with SessionLocal() as db:
        from app.kb.models import KnowledgeBase  # 避免循环导入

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
                EmbeddingModel(
                    provider_id=provider.id, name=settings.EMBEDDING_MODEL, dim=settings.EMBEDDING_DIM, is_default=True
                )
            )
            db.flush()
            logger.info("已根据部署配置创建默认模型连接 %s（%s）", base_url, settings.EMBEDDING_MODEL)

        orphans = list(db.scalars(select(KnowledgeBase).where(KnowledgeBase.embedding_model_id.is_(None))))
        if orphans:
            provider = db.scalar(select(ModelProvider).order_by(ModelProvider.created_at).limit(1))
            for kb in orphans:
                model = db.scalar(
                    select(EmbeddingModel).where(
                        EmbeddingModel.provider_id == provider.id,  # type: ignore[union-attr]
                        EmbeddingModel.name == kb.embedding_model,
                    )
                )
                if model is None:
                    model = EmbeddingModel(
                        provider_id=provider.id,  # type: ignore[union-attr]
                        name=kb.embedding_model,
                        dim=kb.embedding_dim,
                    )
                    db.add(model)
                    db.flush()
                kb.embedding_model_id = model.id
            logger.info("已为 %s 个知识库登记向量模型", len(orphans))
        db.commit()
