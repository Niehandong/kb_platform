"""对话模型（设计文档 25.2 节第 6、7 条）：可见的模型、默认模型、调用时的连接信息；首次启动时生成默认连接。"""

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from portal_app.agent.llm import ModelSpec
from portal_app.common.crypto import InvalidToken, decrypt, encrypt
from portal_app.common.db import SessionLocal
from portal_app.common.errors import AppError
from portal_app.config import get_settings
from portal_app.models import ChatModel, ChatProvider

logger = logging.getLogger(__name__)

KEY_PURPOSE = "portal-chat-provider-key"


def encrypt_key(plain: str) -> str:
    return encrypt(plain, KEY_PURPOSE) if plain else ""


def decrypt_key(provider: ChatProvider) -> str:
    if not provider.api_key_encrypted:
        return ""
    try:
        return decrypt(provider.api_key_encrypted, KEY_PURPOSE)
    except InvalidToken as exc:
        raise AppError(
            502, "MODEL_KEY_INVALID", f"模型连接「{provider.name}」的密钥无法解密，请管理员重新填写"
        ) from exc


def visible_models(db: Session) -> list[ChatModel]:
    """对用户可见的模型：连接未删除、模型可见。默认模型排在最前。"""
    rows = db.scalars(
        select(ChatModel)
        .join(ChatProvider, ChatProvider.id == ChatModel.provider_id)
        .where(ChatModel.visible.is_(True))
        .order_by(ChatModel.is_default.desc(), ChatModel.sort_order, ChatModel.display_name)
    ).all()
    return list(rows)


def default_model(db: Session) -> ChatModel | None:
    models = visible_models(db)
    return next((m for m in models if m.is_default), models[0] if models else None)


def choose(db: Session, model_id: str | None) -> ChatModel:
    """用户这一轮选的模型；不传时用默认模型。系统不自动切换模型（设计文档 25.2 节第 7 条）。"""
    if model_id:
        model = db.get(ChatModel, model_id)
        if model is None or not model.visible or db.get(ChatProvider, model.provider_id) is None:
            raise AppError(400, "MODEL_NOT_AVAILABLE", "这个模型已不可用，请换一个模型")
        return model
    model = default_model(db)
    if model is None:
        raise AppError(503, "NO_MODEL", "还没有可用的对话模型，请联系管理员配置")
    return model


def spec_for(db: Session, model: ChatModel) -> ModelSpec:
    provider = db.get(ChatProvider, model.provider_id)
    if provider is None:
        raise AppError(400, "MODEL_NOT_AVAILABLE", "这个模型已不可用，请换一个模型")
    return ModelSpec(
        id=model.id,
        name=model.name,
        base_url=provider.base_url,
        api_key=decrypt_key(provider),
        max_concurrency=model.max_concurrency,
    )


def set_default(db: Session, model: ChatModel) -> None:
    """设为默认模型；其他模型取消默认。不提交。"""
    for other in db.scalars(
        select(ChatModel).where(ChatModel.is_default.is_(True), ChatModel.id != model.id)
    ):
        other.is_default = False
    model.is_default = True
    model.visible = True


def ensure_default_provider() -> None:
    """首次启动（从来没有过对话模型连接，包括已删除的）时，按配置生成默认连接和模型。"""
    settings = get_settings()
    if not settings.CHAT_BASE_URL:
        return
    with SessionLocal() as db:
        total = db.scalar(
            select(func.count()).select_from(ChatProvider).execution_options(include_deleted=True)
        )
        if total:
            return
        provider = ChatProvider(
            name="默认连接",
            base_url=settings.CHAT_BASE_URL.rstrip("/"),
            api_key_encrypted=encrypt_key(settings.CHAT_API_KEY),
        )
        db.add(provider)
        db.flush()
        local = {n.strip() for n in settings.CHAT_LOCAL_MODELS.split(",") if n.strip()}
        names = [n.strip() for n in settings.CHAT_MODELS.split(",") if n.strip()]
        for order, name in enumerate(dict.fromkeys(names)):
            db.add(
                ChatModel(
                    provider_id=provider.id,
                    name=name,
                    display_name=name,
                    is_local=name in local,
                    visible=True,
                    is_default=order == 0,
                    sort_order=order,
                )
            )
        db.commit()
        logger.info("已生成默认对话模型连接：%s", "、".join(names))
