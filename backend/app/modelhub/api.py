"""模型连接管理（平台管理员）与可选向量模型列表（所有登录账号）。"""

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import log_operation
from app.auth.deps import AdminAccount, CurrentAccount, Db
from app.common.errors import AppError
from app.ingest.embedding import EmbeddingError
from app.kb.models import KnowledgeBase
from app.modelhub import crypto, service
from app.modelhub.models import EmbeddingModel, ModelProvider
from app.modelhub.schemas import (
    DetectOut,
    ModelOut,
    ModelUpdateIn,
    ProviderIn,
    ProviderOut,
    ProviderUpdateIn,
    SelectableModel,
)

router = APIRouter(tags=["模型连接"])


def _provider_out(db: Session, provider: ModelProvider) -> ProviderOut:
    models = list(
        db.scalars(
            select(EmbeddingModel).where(EmbeddingModel.provider_id == provider.id).order_by(EmbeddingModel.name)
        )
    )
    counts = dict(
        db.execute(
            select(KnowledgeBase.embedding_model_id, func.count())
            .where(KnowledgeBase.embedding_model_id.in_([m.id for m in models]))
            .group_by(KnowledgeBase.embedding_model_id)
        ).all()
    )
    out = ProviderOut.model_validate(provider)
    out.models = [ModelOut.model_validate(m).model_copy(update={"kb_count": counts.get(m.id, 0)}) for m in models]
    return out


def _get_provider(db: Session, provider_id: str) -> ModelProvider:
    provider = db.get(ModelProvider, provider_id)
    if provider is None:
        raise AppError(404, "NOT_FOUND", "模型连接不存在")
    return provider


def _check_name(db: Session, name: str, exclude_id: str | None = None) -> None:
    query = select(ModelProvider.id).where(ModelProvider.name == name)
    if exclude_id:
        query = query.where(ModelProvider.id != exclude_id)
    if db.scalar(query):
        raise AppError(409, "NAME_TAKEN", "已有同名的模型连接")


def _detect(db: Session, provider: ModelProvider) -> DetectOut:
    try:
        result = service.detect(db, provider)
    except EmbeddingError as exc:
        raise AppError(
            502, "PROVIDER_UNAVAILABLE", f"检测失败：{exc}", {"provider": _provider_out(db, provider).model_dump(mode="json")}
        ) from exc
    return DetectOut(**result, provider=_provider_out(db, provider))


@router.get("/model-providers", response_model=list[ProviderOut], summary="模型连接及其下的向量模型")
def list_providers(_: AdminAccount, db: Db) -> list[ProviderOut]:
    return [_provider_out(db, p) for p in db.scalars(select(ModelProvider).order_by(ModelProvider.created_at))]


@router.post(
    "/model-providers",
    response_model=DetectOut,
    summary="添加模型连接并立即检测模型列表",
    description="检测失败时连接仍会保存，可以修正地址或密钥后重新检测。",
)
def create_provider(body: ProviderIn, admin: AdminAccount, db: Db) -> DetectOut:
    name = body.name.strip()
    _check_name(db, name)
    provider = ModelProvider(
        name=name,
        base_url=body.base_url,
        api_key_encrypted=crypto.encrypt(body.api_key.strip()),
        api_key_hint=crypto.hint(body.api_key.strip()),
        created_by=admin.id,
    )
    db.add(provider)
    db.flush()
    log_operation(db, admin.id, "model.provider_create", "model_provider", provider.id, detail={"name": name, "base_url": body.base_url})
    db.commit()
    return _detect(db, provider)


@router.patch("/model-providers/{provider_id}", response_model=ProviderOut, summary="修改模型连接")
def update_provider(provider_id: str, body: ProviderUpdateIn, admin: AdminAccount, db: Db) -> ProviderOut:
    provider = _get_provider(db, provider_id)
    changes: dict[str, object] = {}
    if body.name is not None and body.name.strip() != provider.name:
        _check_name(db, body.name.strip(), provider.id)
        provider.name = changes["name"] = body.name.strip()
    if body.base_url is not None and body.base_url != provider.base_url:
        provider.base_url = changes["base_url"] = body.base_url
    if body.api_key is not None:
        provider.api_key_encrypted = crypto.encrypt(body.api_key.strip())
        provider.api_key_hint = crypto.hint(body.api_key.strip())
        changes["api_key"] = "已更换"
    if body.enabled is not None and body.enabled != provider.enabled:
        provider.enabled = changes["enabled"] = body.enabled
    if changes:
        log_operation(db, admin.id, "model.provider_update", "model_provider", provider.id, detail={"name": provider.name, **changes})
        db.commit()
    return _provider_out(db, provider)


@router.post("/model-providers/{provider_id}/detect", response_model=DetectOut, summary="重新检测模型列表")
def detect_provider(provider_id: str, admin: AdminAccount, db: Db) -> DetectOut:
    provider = _get_provider(db, provider_id)
    log_operation(db, admin.id, "model.provider_detect", "model_provider", provider.id, detail={"name": provider.name})
    db.commit()
    return _detect(db, provider)


@router.delete("/model-providers/{provider_id}", summary="删除模型连接；有知识库在用其下的模型时不能删除")
def delete_provider(provider_id: str, admin: AdminAccount, db: Db) -> dict:
    provider = _get_provider(db, provider_id)
    model_ids = select(EmbeddingModel.id).where(EmbeddingModel.provider_id == provider.id)
    in_use = db.scalar(select(func.count()).select_from(KnowledgeBase).where(KnowledgeBase.embedding_model_id.in_(model_ids)))
    if in_use:
        raise AppError(409, "PROVIDER_IN_USE", f"有 {in_use} 个知识库在用这个连接下的模型，请先给它们更换模型，或改为停用连接")
    for model in db.scalars(select(EmbeddingModel).where(EmbeddingModel.provider_id == provider.id)):
        db.delete(model)
    db.delete(provider)
    log_operation(db, admin.id, "model.provider_delete", "model_provider", provider_id, detail={"name": provider.name})
    db.flush()
    service._ensure_one_default(db)
    db.commit()
    return {"ok": True}


@router.patch("/embedding-models/{model_id}", response_model=ModelOut, summary="启用、停用向量模型，或设为默认")
def update_model(model_id: str, body: ModelUpdateIn, admin: AdminAccount, db: Db) -> ModelOut:
    model = db.get(EmbeddingModel, model_id)
    if model is None:
        raise AppError(404, "NOT_FOUND", "向量模型不存在")
    if body.is_default is False:
        raise AppError(400, "INVALID_PARAM", "请把另一个模型设为默认，而不是取消这个")
    changes: dict[str, object] = {}
    if body.enabled is not None and body.enabled != model.enabled:
        if not body.enabled and model.is_default:
            raise AppError(409, "IS_DEFAULT", "这是新建知识库的默认模型，请先把另一个模型设为默认")
        model.enabled = changes["enabled"] = body.enabled
    if body.is_default and not model.is_default:
        if not model.enabled or service.model_problem(db, model.id):
            raise AppError(409, "MODEL_UNAVAILABLE", "只能把启用且可用的模型设为默认")
        service.set_default(db, model)
        changes["is_default"] = True
    if changes:
        log_operation(db, admin.id, "model.update", "embedding_model", model.id, detail={"name": model.name, **changes})
        db.commit()
    count = db.scalar(select(func.count()).select_from(KnowledgeBase).where(KnowledgeBase.embedding_model_id == model.id))
    return ModelOut.model_validate(model).model_copy(update={"kb_count": count or 0})


@router.get(
    "/embedding-models",
    response_model=list[SelectableModel],
    summary="建库或更换模型时可以选择的向量模型",
)
def selectable(_: CurrentAccount, db: Db) -> list[SelectableModel]:
    return [
        SelectableModel(id=m.id, name=m.name, dim=m.dim, provider_name=p.name, is_default=m.is_default)
        for m, p in service.selectable_models(db)
    ]
