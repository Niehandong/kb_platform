"""门户管理的接口（设计文档 25.7 节），只有平台管理员能用：对话模型、助手、对话记录、反馈。"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from portal_app import authclient
from portal_app.agent import kbclient, llm
from portal_app.audit.service import log_operation
from portal_app.authclient import AdminAccount
from portal_app.chat import access, catalog
from portal_app.chat.api import (
    ConversationOut,
    MessagesOut,
    _conversation_out,
    conversation_messages,
    text_of,
)
from portal_app.common.db import get_db, mark_deleted
from portal_app.common.errors import AppError
from portal_app.models import (
    MODE_AGENT,
    RATING_DOWN,
    ROLE_ASSISTANT,
    Assistant,
    AssistantKb,
    ChatModel,
    ChatProvider,
    Conversation,
    Message,
    MessageFeedback,
    MessageStep,
)

router = APIRouter(prefix="/portal/admin", tags=["门户管理"])
Db = Annotated[Session, Depends(get_db)]


# ---------- 对话模型连接 ----------


class ModelOut(BaseModel):
    id: str
    provider_id: str
    name: str
    display_name: str
    is_local: bool
    supports_tools: bool | None
    assistant_mode: str
    visible: bool
    is_default: bool
    max_concurrency: int
    sort_order: int


class ProviderOut(BaseModel):
    id: str
    name: str
    base_url: str
    has_api_key: bool
    models: list[ModelOut]
    created_at: datetime


def _model_out(m: ChatModel) -> ModelOut:
    return ModelOut(
        id=m.id,
        provider_id=m.provider_id,
        name=m.name,
        display_name=m.display_name,
        is_local=m.is_local,
        supports_tools=m.supports_tools,
        assistant_mode=m.assistant_mode,
        visible=m.visible,
        is_default=m.is_default,
        max_concurrency=m.max_concurrency,
        sort_order=m.sort_order,
    )


def _provider_out(db: Session, p: ChatProvider) -> ProviderOut:
    models = db.scalars(
        select(ChatModel).where(ChatModel.provider_id == p.id).order_by(ChatModel.sort_order, ChatModel.name)
    ).all()
    return ProviderOut(
        id=p.id,
        name=p.name,
        base_url=p.base_url,
        has_api_key=bool(p.api_key_encrypted),
        models=[_model_out(m) for m in models],
        created_at=p.created_at,
    )


def _get_provider(db: Session, provider_id: str) -> ChatProvider:
    provider = db.get(ChatProvider, provider_id)
    if provider is None:
        raise AppError(404, "NOT_FOUND", "模型连接不存在")
    return provider


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(min_length=1, max_length=500, description="接口地址，到 /v1 为止")
    api_key: str = Field(default="", max_length=500)

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("接口地址要以 http:// 或 https:// 开头")
        if value.endswith("/chat/completions"):
            value = value.removesuffix("/chat/completions")
        return value


class ProviderUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500, description="不传表示不改；传空字符串表示清除")


def _name_taken(db: Session, model: Any, name: str, exclude: str | None = None) -> bool:
    query = select(model.id).where(model.name == name)
    if exclude:
        query = query.where(model.id != exclude)
    return db.scalar(query) is not None


@router.get("/providers", response_model=list[ProviderOut], summary="对话模型连接及其模型")
def list_providers(_: AdminAccount, db: Db) -> list[ProviderOut]:
    return [_provider_out(db, p) for p in db.scalars(select(ChatProvider).order_by(ChatProvider.created_at))]


@router.post("/providers", response_model=ProviderOut, summary="添加对话模型连接")
def create_provider(body: ProviderIn, admin: AdminAccount, db: Db) -> ProviderOut:
    name = body.name.strip()
    if _name_taken(db, ChatProvider, name):
        raise AppError(409, "PROVIDER_EXISTS", "连接名称已存在")
    provider = ChatProvider(
        name=name, base_url=body.base_url, api_key_encrypted=catalog.encrypt_key(body.api_key.strip())
    )
    db.add(provider)
    db.flush()
    log_operation(db, admin.id, "portal.provider_create", "chat_provider", provider.id, detail={"name": name})
    db.commit()
    return _provider_out(db, provider)


@router.patch("/providers/{provider_id}", response_model=ProviderOut, summary="修改对话模型连接")
def update_provider(provider_id: str, body: ProviderUpdateIn, admin: AdminAccount, db: Db) -> ProviderOut:
    provider = _get_provider(db, provider_id)
    if body.name is not None:
        name = body.name.strip()
        if _name_taken(db, ChatProvider, name, provider.id):
            raise AppError(409, "PROVIDER_EXISTS", "连接名称已存在")
        provider.name = name
    if body.base_url is not None:
        provider.base_url = ProviderIn._url(body.base_url)  # type: ignore[call-arg]
    if body.api_key is not None:
        provider.api_key_encrypted = catalog.encrypt_key(body.api_key.strip())
    log_operation(
        db,
        admin.id,
        "portal.provider_update",
        "chat_provider",
        provider.id,
        detail={"name": provider.name, "api_key_changed": body.api_key is not None},
    )
    db.commit()
    return _provider_out(db, provider)


@router.delete("/providers/{provider_id}", summary="删除对话模型连接及其模型（逻辑删除）")
def delete_provider(provider_id: str, admin: AdminAccount, db: Db) -> dict:
    provider = _get_provider(db, provider_id)
    models = db.scalars(select(ChatModel).where(ChatModel.provider_id == provider.id)).all()
    mark_deleted(provider, *models)
    log_operation(
        db, admin.id, "portal.provider_delete", "chat_provider", provider.id, detail={"name": provider.name}
    )
    db.commit()
    return {"removed_models": len(models)}


class DiscoverOut(BaseModel):
    models: list[str] = Field(description="连接上可用的模型名")
    added: list[str] = Field(description="已添加到这个连接的模型名")


@router.post("/providers/{provider_id}/discover", response_model=DiscoverOut, summary="获取连接上的模型列表")
def discover(provider_id: str, _: AdminAccount, db: Db) -> DiscoverOut:
    provider = _get_provider(db, provider_id)
    names = llm.list_models(provider.base_url, catalog.decrypt_key(provider))
    added = db.scalars(select(ChatModel.name).where(ChatModel.provider_id == provider.id)).all()
    return DiscoverOut(models=names, added=sorted(added))


# ---------- 对话模型 ----------


class ModelIn(BaseModel):
    provider_id: str
    name: str = Field(min_length=1, max_length=128)
    display_name: str = Field(default="", max_length=128)
    is_local: bool = False
    assistant_mode: Literal["agent", "fixed"] = MODE_AGENT
    visible: bool = True
    max_concurrency: int = Field(default=4, ge=1, le=100)
    sort_order: int = 0
    check_tools: bool = Field(default=True, description="添加时试调一次，检测是否支持工具调用")


class ModelUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    is_local: bool | None = None
    assistant_mode: Literal["agent", "fixed"] | None = None
    visible: bool | None = None
    is_default: Literal[True] | None = Field(default=None, description="设为默认模型（只能设，不能取消）")
    max_concurrency: int | None = Field(default=None, ge=1, le=100)
    sort_order: int | None = None


def _get_model(db: Session, model_id: str) -> ChatModel:
    model = db.get(ChatModel, model_id)
    if model is None:
        raise AppError(404, "NOT_FOUND", "模型不存在")
    return model


def _probe(db: Session, model: ChatModel) -> None:
    try:
        model.supports_tools = llm.probe_tools(catalog.spec_for(db, model))
    except AppError as exc:
        raise AppError(502, "MODEL_CHECK_FAILED", f"试调模型失败：{exc.message}", exc.detail) from exc


@router.post("/models", response_model=ModelOut, summary="添加对话模型；默认试调一次，检测是否支持工具调用")
def create_model(body: ModelIn, admin: AdminAccount, db: Db) -> ModelOut:
    provider = _get_provider(db, body.provider_id)
    name = body.name.strip()
    if db.scalar(select(ChatModel.id).where(ChatModel.provider_id == provider.id, ChatModel.name == name)):
        raise AppError(409, "MODEL_EXISTS", "这个连接里已经有这个模型")
    model = ChatModel(
        provider_id=provider.id,
        name=name,
        display_name=body.display_name.strip() or name,
        is_local=body.is_local,
        assistant_mode=body.assistant_mode,
        visible=body.visible,
        max_concurrency=body.max_concurrency,
        sort_order=body.sort_order,
    )
    db.add(model)
    db.flush()
    if body.check_tools:
        _probe(db, model)
    # 还没有标为默认的模型时，第一个可见的模型成为默认
    if model.visible and not any(m.is_default for m in catalog.visible_models(db)):
        catalog.set_default(db, model)
    log_operation(
        db,
        admin.id,
        "portal.model_add",
        "chat_model",
        model.id,
        detail={"name": name, "provider": provider.name},
    )
    db.commit()
    return _model_out(model)


@router.patch(
    "/models/{model_id}",
    response_model=ModelOut,
    summary="修改对话模型：显示名、可见、默认、执行方式、并发上限",
)
def update_model(model_id: str, body: ModelUpdateIn, admin: AdminAccount, db: Db) -> ModelOut:
    model = _get_model(db, model_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if changes.pop("is_default", None):
        catalog.set_default(db, model)
        changes["is_default"] = True
    if changes.get("visible") is False and model.is_default:
        raise AppError(400, "DEFAULT_MODEL_HIDDEN", "默认模型必须对用户可见，请先把别的模型设为默认")
    for name, value in changes.items():
        if name != "is_default":
            setattr(
                model, name, value.strip() if isinstance(value, str) and name == "display_name" else value
            )
    log_operation(
        db, admin.id, "portal.model_update", "chat_model", model.id, detail={"name": model.name, **changes}
    )
    db.commit()
    return _model_out(model)


@router.post("/models/{model_id}/check", response_model=ModelOut, summary="重新检测模型是否支持工具调用")
def check_model(model_id: str, _: AdminAccount, db: Db) -> ModelOut:
    model = _get_model(db, model_id)
    _probe(db, model)
    db.commit()
    return _model_out(model)


@router.delete("/models/{model_id}", summary="删除对话模型（逻辑删除）")
def delete_model(model_id: str, admin: AdminAccount, db: Db) -> dict:
    model = _get_model(db, model_id)
    if model.is_default:
        raise AppError(400, "DEFAULT_MODEL", "不能删除默认模型，请先把别的模型设为默认")
    mark_deleted(model)
    log_operation(db, admin.id, "portal.model_remove", "chat_model", model.id, detail={"name": model.name})
    db.commit()
    return {"ok": True}


# ---------- 助手 ----------


class BoundKb(BaseModel):
    kb_id: str
    kb_name: str


class AssistantOut(BaseModel):
    id: str
    name: str
    expertise: str
    prompt: str
    enabled: bool
    is_public: bool
    max_searches: int
    sort_order: int
    knowledge_bases: list[BoundKb]
    created_at: datetime
    updated_at: datetime


class AssistantIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    expertise: str = Field(min_length=1, max_length=2000, description="擅长什么，必填；主智能体靠它分派")
    prompt: str = Field(default="", max_length=8000)
    enabled: bool = True
    is_public: bool = False
    max_searches: int = Field(default=4, ge=1, le=10)
    sort_order: int = 0
    kb_ids: list[str] = Field(min_length=1, max_length=20, description="绑定的知识库，1 到 20 个")

    @field_validator("expertise")
    @classmethod
    def _expertise(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写助手擅长什么")
        return value.strip()


class AssistantUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    expertise: str | None = Field(default=None, min_length=1, max_length=2000)
    prompt: str | None = Field(default=None, max_length=8000)
    enabled: bool | None = None
    is_public: bool | None = None
    max_searches: int | None = Field(default=None, ge=1, le=10)
    sort_order: int | None = None
    kb_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)


def _assistant_out(db: Session, a: Assistant) -> AssistantOut:
    bound = access.bound_kbs(db, [a.id]).get(a.id, [])
    return AssistantOut(
        id=a.id,
        name=a.name,
        expertise=a.expertise,
        prompt=a.prompt,
        enabled=a.enabled,
        is_public=a.is_public,
        max_searches=a.max_searches,
        sort_order=a.sort_order,
        knowledge_bases=[BoundKb(kb_id=b.kb_id, kb_name=b.kb_name) for b in bound],
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


def _get_assistant(db: Session, assistant_id: str) -> Assistant:
    assistant = db.get(Assistant, assistant_id)
    if assistant is None:
        raise AppError(404, "NOT_FOUND", "助手不存在")
    return assistant


def _kb_names(admin: authclient.Account, kb_ids: list[str]) -> dict[str, str]:
    """要绑定的知识库必须存在，并且管理员能看到。返回编号到名称。"""
    known = {kb["id"]: kb["name"] for kb in kbclient.knowledge_bases(admin.token)}
    missing = [k for k in kb_ids if k not in known]
    if missing:
        raise AppError(400, "KB_NOT_FOUND", "以下知识库不存在", {"kb_ids": missing})
    return {k: known[k] for k in kb_ids}


def _bind(db: Session, assistant: Assistant, names: dict[str, str]) -> None:
    current = {b.kb_id: b for b in access.bound_kbs(db, [assistant.id]).get(assistant.id, [])}
    for kb_id, binding in current.items():
        if kb_id not in names:
            mark_deleted(binding)
        else:
            binding.kb_name = names[kb_id]
    for kb_id, name in names.items():
        if kb_id not in current:
            db.add(AssistantKb(assistant_id=assistant.id, kb_id=kb_id, kb_name=name))


def _sync(assistant: Assistant) -> None:
    authclient.put_resource(access.RESOURCE_ASSISTANT, assistant.id, assistant.name, assistant.is_public)


@router.get("/assistants", response_model=list[AssistantOut], summary="全部助手")
def list_assistants(_: AdminAccount, db: Db) -> list[AssistantOut]:
    rows = db.scalars(select(Assistant).order_by(Assistant.sort_order, Assistant.created_at)).all()
    return [_assistant_out(db, a) for a in rows]


@router.get("/knowledge-bases", summary="可以绑定的知识库（取自知识库服务）")
def bindable_kbs(admin: AdminAccount) -> list[dict[str, Any]]:
    return [
        {
            "id": kb["id"],
            "name": kb["name"],
            "description": kb.get("description", ""),
            "is_public": kb.get("is_public", False),
        }
        for kb in kbclient.knowledge_bases(admin.token)
    ]


@router.post("/assistants", response_model=AssistantOut, summary="新建助手")
def create_assistant(body: AssistantIn, admin: AdminAccount, db: Db) -> AssistantOut:
    name = body.name.strip()
    if _name_taken(db, Assistant, name):
        raise AppError(409, "ASSISTANT_EXISTS", "助手名称已存在")
    names = _kb_names(admin, list(dict.fromkeys(body.kb_ids)))
    assistant = Assistant(
        name=name,
        expertise=body.expertise,
        prompt=body.prompt.strip(),
        enabled=body.enabled,
        is_public=body.is_public,
        max_searches=body.max_searches,
        sort_order=body.sort_order,
        created_by=admin.id,
    )
    db.add(assistant)
    db.flush()
    _bind(db, assistant, names)
    log_operation(
        db,
        admin.id,
        "portal.assistant_create",
        "assistant",
        assistant.id,
        detail={"name": name, "kb_ids": list(names)},
    )
    db.flush()
    _sync(assistant)
    db.commit()
    return _assistant_out(db, assistant)


@router.patch("/assistants/{assistant_id}", response_model=AssistantOut, summary="修改助手")
def update_assistant(assistant_id: str, body: AssistantUpdateIn, admin: AdminAccount, db: Db) -> AssistantOut:
    assistant = _get_assistant(db, assistant_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    kb_ids = changes.pop("kb_ids", None)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
        if _name_taken(db, Assistant, changes["name"], assistant.id):
            raise AppError(409, "ASSISTANT_EXISTS", "助手名称已存在")
    if "expertise" in changes and not changes["expertise"].strip():
        raise AppError(400, "INVALID_PARAM", "请填写助手擅长什么")
    for name, value in changes.items():
        setattr(assistant, name, value.strip() if isinstance(value, str) else value)
    if kb_ids is not None:
        _bind(db, assistant, _kb_names(admin, list(dict.fromkeys(kb_ids))))
        changes["kb_ids"] = kb_ids
    log_operation(
        db,
        admin.id,
        "portal.assistant_update",
        "assistant",
        assistant.id,
        detail={"name": assistant.name, **changes},
    )
    db.flush()
    _sync(assistant)
    db.commit()
    return _assistant_out(db, assistant)


@router.delete("/assistants/{assistant_id}", summary="删除助手（逻辑删除；已有对话保留）")
def delete_assistant(assistant_id: str, admin: AdminAccount, db: Db) -> dict:
    assistant = _get_assistant(db, assistant_id)
    bindings = access.bound_kbs(db, [assistant.id]).get(assistant.id, [])
    mark_deleted(assistant, *bindings)
    log_operation(
        db, admin.id, "portal.assistant_delete", "assistant", assistant.id, detail={"name": assistant.name}
    )
    db.commit()
    authclient.forget_resource(access.RESOURCE_ASSISTANT, assistant.id)
    return {"ok": True}


# ---------- 助手的授权与缺口（设计文档 25.2 节第 3 条） ----------


class GrantGap(BaseModel):
    kb_id: str
    kb_name: str


class GrantOut(BaseModel):
    id: str
    subject_type: str
    subject_id: str
    subject_name: str | None
    level: str
    created_at: datetime
    missing_kbs: list[GrantGap] = Field(description="这个授权对象对助手绑定的哪些知识库没有只读权限")


class GrantIn(BaseModel):
    subject_type: Literal["account", "group"]
    subject_id: str
    level: Literal["read", "edit", "manage"] = "read"


def _kb_public(admin: authclient.Account) -> dict[str, bool]:
    return {kb["id"]: bool(kb.get("is_public")) for kb in kbclient.knowledge_bases(admin.token)}


def _gaps(admin: authclient.Account, bound: list[AssistantKb], grant: authclient.Grant) -> list[GrantGap]:
    if not bound:
        return []
    ids = [b.kb_id for b in bound]
    if grant.subject_type == authclient.SUBJECT_ACCOUNT:
        readable = set(authclient.levels(grant.subject_id, access.RESOURCE_KB, ids))
    else:
        # 分组：知识库公开，或者这个分组本身有授权
        public = _kb_public(admin)
        readable = {
            kb_id
            for kb_id in ids
            if public.get(kb_id)
            or any(
                g.subject_type == grant.subject_type and g.subject_id == grant.subject_id
                for g in authclient.list_grants(access.RESOURCE_KB, kb_id)
            )
        }
    return [GrantGap(kb_id=b.kb_id, kb_name=b.kb_name) for b in bound if b.kb_id not in readable]


def _grant_out(admin: authclient.Account, bound: list[AssistantKb], g: authclient.Grant) -> GrantOut:
    return GrantOut(
        id=g.id,
        subject_type=g.subject_type,
        subject_id=g.subject_id,
        subject_name=g.subject_name,
        level=g.level,
        created_at=g.created_at,
        missing_kbs=_gaps(admin, bound, g),
    )


@router.get(
    "/assistants/{assistant_id}/grants",
    response_model=list[GrantOut],
    summary="助手的授权，附带每个对象的知识库缺口",
)
def list_assistant_grants(assistant_id: str, admin: AdminAccount, db: Db) -> list[GrantOut]:
    assistant = _get_assistant(db, assistant_id)
    bound = access.bound_kbs(db, [assistant.id]).get(assistant.id, [])
    return [
        _grant_out(admin, bound, g) for g in authclient.list_grants(access.RESOURCE_ASSISTANT, assistant.id)
    ]


@router.put("/assistants/{assistant_id}/grants", response_model=GrantOut, summary="授权使用助手")
def put_assistant_grant(assistant_id: str, body: GrantIn, admin: AdminAccount, db: Db) -> GrantOut:
    assistant = _get_assistant(db, assistant_id)
    grant, before = authclient.put_grant(
        resource_type=access.RESOURCE_ASSISTANT,
        resource_id=assistant.id,
        subject_type=body.subject_type,
        subject_id=body.subject_id,
        level=body.level,
        operator_id=admin.id,
    )
    log_operation(
        db,
        admin.id,
        "portal.assistant_grant",
        "assistant",
        assistant.id,
        detail={
            "name": assistant.name,
            "subject_type": body.subject_type,
            "subject_id": body.subject_id,
            "level": body.level,
            "before": before,
        },
    )
    db.commit()
    bound = access.bound_kbs(db, [assistant.id]).get(assistant.id, [])
    return _grant_out(admin, bound, grant)


@router.delete("/assistants/{assistant_id}/grants/{grant_id}", summary="取消助手的授权")
def delete_assistant_grant(assistant_id: str, grant_id: str, admin: AdminAccount, db: Db) -> dict:
    assistant = _get_assistant(db, assistant_id)
    grant = authclient.remove_grant(access.RESOURCE_ASSISTANT, assistant.id, grant_id)
    log_operation(
        db,
        admin.id,
        "portal.assistant_revoke",
        "assistant",
        assistant.id,
        detail={"name": assistant.name, "subject_type": grant.subject_type, "subject_id": grant.subject_id},
    )
    db.commit()
    return {"ok": True}


@router.post(
    "/assistants/{assistant_id}/grants/{grant_id}/fill-gaps",
    response_model=GrantOut,
    summary="一键补授：给这个授权对象补上助手绑定的知识库的只读权限",
)
def fill_gaps(assistant_id: str, grant_id: str, admin: AdminAccount, db: Db) -> GrantOut:
    assistant = _get_assistant(db, assistant_id)
    bound = access.bound_kbs(db, [assistant.id]).get(assistant.id, [])
    grant = next(
        (g for g in authclient.list_grants(access.RESOURCE_ASSISTANT, assistant.id) if g.id == grant_id), None
    )
    if grant is None:
        raise AppError(404, "NOT_FOUND", "授权不存在")
    filled = []
    for gap in _gaps(admin, bound, grant):
        authclient.put_grant(
            resource_type=access.RESOURCE_KB,
            resource_id=gap.kb_id,
            subject_type=grant.subject_type,
            subject_id=grant.subject_id,
            level=authclient.LEVEL_READ,
            operator_id=admin.id,
        )
        filled.append(gap.kb_id)
    if filled:
        log_operation(
            db,
            admin.id,
            "portal.assistant_fill_gaps",
            "assistant",
            assistant.id,
            detail={
                "name": assistant.name,
                "subject_type": grant.subject_type,
                "subject_id": grant.subject_id,
                "kb_ids": filled,
            },
        )
        db.commit()
    return _grant_out(admin, bound, grant)


# ---------- 对话记录与反馈（设计文档 25.2 节第 11 条） ----------


class AdminConversationOut(ConversationOut):
    account_id: str
    account_name: str | None
    message_count: int
    disliked: bool
    deleted: bool


class ConversationPage(BaseModel):
    total: int
    items: list[AdminConversationOut]


@router.get(
    "/conversations", response_model=ConversationPage, summary="对话记录：可按用户、助手、时间、是否被踩筛选"
)
def admin_conversations(
    _: AdminAccount,
    db: Db,
    account_id: str | None = None,
    assistant_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    disliked: bool = False,
    keyword: Annotated[str | None, Query(max_length=100, description="标题包含")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConversationPage:
    query = select(Conversation).execution_options(include_deleted=True)
    if account_id:
        query = query.where(Conversation.account_id == account_id)
    if assistant_id:
        used = (
            select(MessageStep.id)
            .join(Message, Message.id == MessageStep.message_id)
            .where(Message.conversation_id == Conversation.id, MessageStep.assistant_id == assistant_id)
        )
        query = query.where((Conversation.assistant_id == assistant_id) | exists(used))
    if start:
        query = query.where(Conversation.last_active_at >= start)
    if end:
        query = query.where(Conversation.created_at <= end)
    if keyword:
        query = query.where(Conversation.title.contains(keyword))
    if disliked:
        down = (
            select(MessageFeedback.id)
            .join(Message, Message.id == MessageFeedback.message_id)
            .where(Message.conversation_id == Conversation.id, MessageFeedback.rating == RATING_DOWN)
        )
        query = query.where(exists(down))
    # 子查询不带外层的执行选项，计数时要再声明一次，否则已删除的会话不计入
    total = (
        db.scalar(select(func.count()).select_from(query.subquery()).execution_options(include_deleted=True))
        or 0
    )
    rows = db.scalars(
        query.order_by(Conversation.last_active_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    ids = [c.id for c in rows]
    counts = dict(
        db.execute(
            select(Message.conversation_id, func.count())
            .where(Message.conversation_id.in_(ids), Message.is_active.is_(True))
            .group_by(Message.conversation_id)
        ).all()
    )
    down_ids = set(
        db.scalars(
            select(Message.conversation_id)
            .join(MessageFeedback, MessageFeedback.message_id == Message.id)
            .where(Message.conversation_id.in_(ids), MessageFeedback.rating == RATING_DOWN)
        ).all()
    )
    names = authclient.account_names(c.account_id for c in rows)
    return ConversationPage(
        total=total,
        items=[
            AdminConversationOut(
                **_conversation_out(db, c).model_dump(),
                account_id=c.account_id,
                account_name=names.get(c.account_id),
                message_count=counts.get(c.id, 0),
                disliked=c.id in down_ids,
                deleted=c.deleted_at is not None,
            )
            for c in rows
        ],
    )


class AdminStepOut(BaseModel):
    message_id: str
    seq: int
    type: str
    assistant: str | None
    input: dict[str, Any]
    output: str
    hits: int | None
    retrieval_id: str | None
    error: str | None
    took_ms: int | None


class AdminConversationDetail(MessagesOut):
    account_id: str
    account_name: str | None
    deleted: bool
    steps: list[AdminStepOut] = Field(description="全部回答的完整过程")
    feedback: list[dict[str, Any]]
    inactive_answers: list[dict[str, Any]] = Field(description="重新生成前的旧回答")


@router.get(
    "/conversations/{conversation_id}",
    response_model=AdminConversationDetail,
    summary="查看对话详情（记操作日志）",
)
def admin_conversation(conversation_id: str, admin: AdminAccount, db: Db) -> AdminConversationDetail:
    conversation = db.get(Conversation, conversation_id, execution_options={"include_deleted": True})
    if conversation is None:
        raise AppError(404, "NOT_FOUND", "会话不存在")
    base = conversation_messages(db, conversation, None)
    all_messages = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id).order_by(Message.seq)
    ).all()
    ids = [m.id for m in all_messages]
    steps = db.scalars(
        select(MessageStep)
        .where(MessageStep.message_id.in_(ids))
        .order_by(MessageStep.created_at, MessageStep.seq)
    ).all()
    feedback = db.scalars(select(MessageFeedback).where(MessageFeedback.message_id.in_(ids))).all()
    names = authclient.account_names([conversation.account_id, *(f.account_id for f in feedback)])
    log_operation(
        db,
        admin.id,
        "conversation.view",
        "conversation",
        conversation.id,
        detail={
            "title": conversation.title,
            "account": names.get(conversation.account_id, conversation.account_id),
        },
    )
    db.commit()
    return AdminConversationDetail(
        **base.model_dump(),
        account_id=conversation.account_id,
        account_name=names.get(conversation.account_id),
        deleted=conversation.deleted_at is not None,
        steps=[
            AdminStepOut(
                message_id=s.message_id,
                seq=s.seq,
                type=s.step_type,
                assistant=s.assistant_name,
                input=s.input,
                output=s.output,
                hits=s.hits,
                retrieval_id=s.retrieval_id,
                error=s.error,
                took_ms=s.took_ms,
            )
            for s in steps
        ],
        feedback=[
            {
                "message_id": f.message_id,
                "account_name": names.get(f.account_id),
                "rating": f.rating,
                "reasons": f.reasons,
                "comment": f.comment,
                "created_at": f.updated_at,
            }
            for f in feedback
        ],
        inactive_answers=[
            {"id": m.id, "seq": m.seq, "text": text_of(m), "status": m.status, "model_name": m.model_name}
            for m in all_messages
            if not m.is_active and m.role == ROLE_ASSISTANT
        ],
    )


class FeedbackItem(BaseModel):
    id: str
    message_id: str
    conversation_id: str
    conversation_title: str
    account_name: str | None
    rating: str
    reasons: list[str]
    comment: str
    answer: str
    question: str
    model_name: str | None
    assistants: list[str]
    created_at: datetime


class FeedbackPage(BaseModel):
    total: int
    items: list[FeedbackItem]


@router.get("/feedback", response_model=FeedbackPage, summary="反馈列表，最新的在前")
def admin_feedback(
    _: AdminAccount,
    db: Db,
    rating: Literal["up", "down"] | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> FeedbackPage:
    query = select(MessageFeedback)
    if rating:
        query = query.where(MessageFeedback.rating == rating)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(MessageFeedback.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    messages = {
        m.id: m
        for m in db.scalars(
            select(Message)
            .where(Message.id.in_([f.message_id for f in rows]))
            .execution_options(include_deleted=True)
        )
    }
    conversations = {
        c.id: c
        for c in db.scalars(
            select(Conversation)
            .where(Conversation.id.in_({m.conversation_id for m in messages.values()}))
            .execution_options(include_deleted=True)
        )
    }
    used = {}
    for s in db.scalars(
        select(MessageStep).where(
            MessageStep.message_id.in_(list(messages)), MessageStep.assistant_id.is_not(None)
        )
    ):
        used.setdefault(s.message_id, set()).add(s.assistant_name or "")
    names = authclient.account_names(f.account_id for f in rows)
    out = []
    for f in rows:
        message = messages.get(f.message_id)
        if message is None:
            continue
        question = db.scalar(
            select(Message)
            .where(
                Message.conversation_id == message.conversation_id,
                Message.seq < message.seq,
                Message.role == "user",
            )
            .order_by(Message.seq.desc())
            .limit(1)
        )
        conversation = conversations.get(message.conversation_id)
        out.append(
            FeedbackItem(
                id=f.id,
                message_id=f.message_id,
                conversation_id=message.conversation_id,
                conversation_title=conversation.title if conversation else "",
                account_name=names.get(f.account_id),
                rating=f.rating,
                reasons=f.reasons,
                comment=f.comment,
                answer=text_of(message),
                question=text_of(question) if question else "",
                model_name=message.model_name,
                assistants=sorted(used.get(message.id, set())),
                created_at=f.updated_at,
            )
        )
    return FeedbackPage(total=total, items=out)
