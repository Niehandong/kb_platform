"""模型连接管理（平台管理员）与知识库可选的模型列表（所有登录账号）。"""

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from kb_app.audit.service import log_operation
from kb_app.authclient import AdminAccount, CurrentAccount, Db
from kb_app.common.db import mark_deleted
from kb_app.common.errors import AppError
from kb_app.modelhub import crypto, service
from kb_app.modelhub.embedding import EmbeddingError
from kb_app.modelhub.models import TYPE_EMBEDDING, TYPE_RERANK, ModelProvider, ProviderModel
from kb_app.modelhub.schemas import (
    AddModelsIn,
    AddModelsOut,
    DiscoverOut,
    ModelOut,
    ModelUpdateIn,
    ProviderIn,
    ProviderOut,
    ProviderUpdateIn,
    SelectableModel,
    TestIn,
    TestOut,
    TestSavedIn,
)

router = APIRouter(tags=["模型连接"])


def _provider_out(db: Session, provider: ModelProvider) -> ProviderOut:
    models = list(
        db.scalars(
            select(ProviderModel).where(ProviderModel.provider_id == provider.id).order_by(ProviderModel.name)
        )
    )
    counts = service.model_usage(db, [m.id for m in models])
    out = ProviderOut.model_validate(provider)
    out.models = [
        ModelOut.model_validate(m).model_copy(update={"usage_count": counts.get(m.id, 0)}) for m in models
    ]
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


@router.get("/model-providers", response_model=list[ProviderOut], summary="模型连接及其下添加的模型")
def list_providers(_: AdminAccount, db: Db) -> list[ProviderOut]:
    return [
        _provider_out(db, p) for p in db.scalars(select(ModelProvider).order_by(ModelProvider.created_at))
    ]


@router.post("/model-providers/test", response_model=TestOut, summary="测试还没保存的连接能否连通")
def test_unsaved(body: TestIn, _: AdminAccount) -> TestOut:
    return TestOut(**service.test_connection(body.base_url, body.api_key.strip()))


@router.post(
    "/model-providers",
    response_model=ProviderOut,
    summary="添加模型连接",
    description="只保存连接。之后用「获取模型列表」查看连接里的模型，再选择要用的添加。",
)
def create_provider(body: ProviderIn, admin: AdminAccount, db: Db) -> ProviderOut:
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
    log_operation(
        db,
        admin.id,
        "model.provider_create",
        "model_provider",
        provider.id,
        detail={"name": name, "base_url": body.base_url},
    )
    db.commit()
    return _provider_out(db, provider)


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
        log_operation(
            db,
            admin.id,
            "model.provider_update",
            "model_provider",
            provider.id,
            detail={"name": provider.name, **changes},
        )
        db.commit()
    return _provider_out(db, provider)


@router.post(
    "/model-providers/{provider_id}/test",
    response_model=TestOut,
    summary="测试这个连接：能否连通，以及它下面已添加的模型能否调用",
)
def test_provider(provider_id: str, _: AdminAccount, db: Db, body: TestSavedIn | None = None) -> TestOut:
    provider = _get_provider(db, provider_id)
    key = crypto.decrypt(provider.api_key_encrypted)
    base_url = (body.base_url if body else None) or provider.base_url
    result = service.test_connection(base_url, key)
    if result["ok"] and base_url == provider.base_url:
        models = list(
            db.scalars(
                select(ProviderModel)
                .where(ProviderModel.provider_id == provider.id)
                .order_by(ProviderModel.model_type, ProviderModel.name)
            )
        )
        result["models"] = service.check_models(provider.base_url, key, models)
    return TestOut(**result)


@router.post(
    "/model-providers/{provider_id}/discover",
    response_model=DiscoverOut,
    summary="获取模型列表",
    description="读取连接的模型列表，逐个试调识别类型（embedding 或 rerank），并更新已添加模型的状态。"
    "不会自动添加，由管理员选择后调用「添加模型」。",
)
def discover(provider_id: str, admin: AdminAccount, db: Db) -> DiscoverOut:
    provider = _get_provider(db, provider_id)
    log_operation(
        db, admin.id, "model.provider_detect", "model_provider", provider.id, detail={"name": provider.name}
    )
    db.commit()
    try:
        models = service.discover(db, provider)
    except EmbeddingError as exc:
        raise AppError(
            502,
            "PROVIDER_UNAVAILABLE",
            f"获取模型列表失败：{exc}",
            {"provider": _provider_out(db, provider).model_dump(mode="json")},
        ) from exc
    return DiscoverOut(models=models, provider=_provider_out(db, provider))  # type: ignore[arg-type]


@router.post(
    "/model-providers/{provider_id}/models",
    response_model=AddModelsOut,
    summary="添加模型",
    description="按所选类型逐个试调一次，能用的才添加；已添加过的、试调失败的列在 failed 里。",
)
def add_models(provider_id: str, body: AddModelsIn, admin: AdminAccount, db: Db) -> AddModelsOut:
    provider = _get_provider(db, provider_id)
    items = list({m.name: m.model_type for m in body.models}.items())
    added, failed = service.add_models(db, provider, items)
    if added:
        log_operation(
            db,
            admin.id,
            "model.add",
            "model_provider",
            provider.id,
            detail={"name": provider.name, "models": [f"{m.name}（{m.model_type}）" for m in added]},
        )
    db.commit()
    return AddModelsOut(added=[m.name for m in added], failed=failed, provider=_provider_out(db, provider))  # type: ignore[arg-type]


@router.delete("/model-providers/{provider_id}", summary="删除模型连接；有知识库在用其下的模型时不能删除")
def delete_provider(provider_id: str, admin: AdminAccount, db: Db) -> dict:
    provider = _get_provider(db, provider_id)
    model_ids = list(db.scalars(select(ProviderModel.id).where(ProviderModel.provider_id == provider.id)))
    in_use = sum(service.model_usage(db, model_ids).values())
    if in_use:
        raise AppError(
            409,
            "PROVIDER_IN_USE",
            f"有 {in_use} 个知识库在用这个连接下的模型，请先给它们更换模型，或改为停用连接",
        )
    mark_deleted(*db.scalars(select(ProviderModel).where(ProviderModel.provider_id == provider.id)), provider)
    log_operation(
        db, admin.id, "model.provider_delete", "model_provider", provider_id, detail={"name": provider.name}
    )
    db.flush()
    service._ensure_one_default(db)
    db.commit()
    return {"ok": True}


def _get_model(db: Session, model_id: str) -> ProviderModel:
    model = db.get(ProviderModel, model_id)
    if model is None:
        raise AppError(404, "NOT_FOUND", "模型不存在")
    return model


@router.patch(
    "/provider-models/{model_id}", response_model=ModelOut, summary="启用、停用模型，或设为默认向量模型"
)
def update_model(model_id: str, body: ModelUpdateIn, admin: AdminAccount, db: Db) -> ModelOut:
    model = _get_model(db, model_id)
    if body.is_default and model.model_type != TYPE_EMBEDDING:
        raise AppError(400, "INVALID_PARAM", "只有向量模型可以设为默认")
    if body.is_default is False:
        raise AppError(400, "INVALID_PARAM", "请把另一个模型设为默认，而不是取消这个")
    changes: dict[str, object] = {}
    if body.enabled is not None and body.enabled != model.enabled:
        if not body.enabled and model.is_default:
            raise AppError(409, "IS_DEFAULT", "这是新建知识库的默认模型，请先把另一个模型设为默认")
        model.enabled = changes["enabled"] = body.enabled
    if body.is_default and not model.is_default:
        if not model.enabled or service.model_problem(db, model.id, model.model_type):
            raise AppError(409, "MODEL_UNAVAILABLE", "只能把启用且可用的模型设为默认")
        service.set_default(db, model)
        changes["is_default"] = True
    if changes:
        log_operation(
            db, admin.id, "model.update", "provider_model", model.id, detail={"name": model.name, **changes}
        )
        db.commit()
    count = service.model_usage(db, [model.id]).get(model.id, 0)
    return ModelOut.model_validate(model).model_copy(update={"usage_count": count})


@router.delete("/provider-models/{model_id}", summary="从连接里移除模型；有知识库在用时不能移除")
def delete_model(model_id: str, admin: AdminAccount, db: Db) -> dict:
    model = _get_model(db, model_id)
    in_use = service.model_usage(db, [model.id]).get(model.id, 0)
    if in_use:
        raise AppError(
            409, "MODEL_IN_USE", f"有 {in_use} 个知识库在用这个模型，请先给它们更换模型，或改为停用"
        )
    log_operation(db, admin.id, "model.remove", "provider_model", model.id, detail={"name": model.name})
    mark_deleted(model)
    db.flush()
    service._ensure_one_default(db)
    db.commit()
    return {"ok": True}


def _selectable(db: Session, model_type: str) -> list[SelectableModel]:
    return [
        SelectableModel(id=m.id, name=m.name, dim=m.dim, provider_name=p.name, is_default=m.is_default)
        for m, p in service.selectable_models(db, model_type)
    ]


@router.get("/embedding-models", response_model=list[SelectableModel], summary="知识库可以选择的向量模型")
def selectable_embedding(_: CurrentAccount, db: Db) -> list[SelectableModel]:
    return _selectable(db, TYPE_EMBEDDING)


@router.get("/rerank-models", response_model=list[SelectableModel], summary="知识库可以选择的重排序模型")
def selectable_rerank(_: CurrentAccount, db: Db) -> list[SelectableModel]:
    return _selectable(db, TYPE_RERANK)
