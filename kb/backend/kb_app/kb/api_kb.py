"""知识库与授权的接口。"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kb_app import authclient as auth
from kb_app.audit.service import log_operation
from kb_app.authclient import (
    LEVEL_EDIT,
    LEVEL_MANAGE,
    LEVEL_READ,
    SUBJECT_ACCOUNT,
    Account,
    CurrentAccount,
    Db,
    Grant,
)
from kb_app.common.clients import enqueue
from kb_app.common.db import new_id
from kb_app.common.errors import AppError
from kb_app.kb.ingest import tasks, vector_store
from kb_app.kb.ingest.chunking import ChunkConfig, ChunkModeLocked, with_mode
from kb_app.kb.models import (
    DOC_EMBEDDING,
    DOC_PARSING,
    KB_ACTIVE,
    KB_DELETING,
    KB_REBUILDING,
    Document,
    KnowledgeBase,
)
from kb_app.kb.permissions import CAPABILITY_CREATE, RESOURCE_TYPE, sync_kb
from kb_app.kb.schemas import GrantIn, GrantOut, KbCreateIn, KbOut, KbUpdateIn, SwitchModelIn
from kb_app.modelhub.models import TYPE_RERANK, ModelProvider, ProviderModel
from kb_app.modelhub.service import default_model, model_problem, selectable_models

logger = logging.getLogger(__name__)
router = APIRouter(tags=["知识库"])


def get_kb(db: Session, account: Account, kb_id: str, required: str) -> tuple[KnowledgeBase, str]:
    """取知识库并校验权限，返回（知识库，当前账号的档位）。正在删除的知识库视为不存在。"""
    level = auth.require_level(db, account, RESOURCE_TYPE, kb_id, required)
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or kb.status == KB_DELETING:
        raise AppError(404, "NOT_FOUND", "知识库不存在")
    return kb, level


def _out(db: Session, kb: KnowledgeBase, level: str, document_count: int) -> KbOut:
    model = db.get(ProviderModel, kb.embedding_model_id) if kb.embedding_model_id else None
    provider = db.get(ModelProvider, model.provider_id) if model else None
    reranker = db.get(ProviderModel, kb.rerank_model_id) if kb.rerank_model_id else None
    rerank_provider = db.get(ModelProvider, reranker.provider_id) if reranker else None
    return KbOut(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        is_public=kb.is_public,
        status=kb.status,
        embedding_model_id=kb.embedding_model_id,
        embedding_model=kb.embedding_model,
        embedding_dim=kb.embedding_dim,
        embedding_provider=provider.name if provider else None,
        model_problem=model_problem(db, kb.embedding_model_id),
        rerank_model_id=kb.rerank_model_id,
        rerank_model=reranker.name if reranker else None,
        rerank_provider=rerank_provider.name if rerank_provider else None,
        rerank_problem=model_problem(db, kb.rerank_model_id, TYPE_RERANK) if kb.rerank_model_id else None,
        recall_top_k=kb.recall_top_k,
        rerank_top_n=kb.rerank_top_n,
        chunk_config=kb.chunk_config,
        my_level=level,  # type: ignore[arg-type]
        document_count=document_count,
        rebuild_error=kb.rebuild_error,
        created_at=kb.created_at,
    )


def _pick_model(db: Session, model_id: str | None) -> ProviderModel:
    """建库或更换模型时选的模型：必须是当前可选的。"""
    if model_id is None:
        model = default_model(db)
        if model is None:
            raise AppError(409, "NO_EMBEDDING_MODEL", "平台还没有可用的向量模型，请平台管理员先添加模型连接")
        return model
    selectable = {m.id: m for m, _ in selectable_models(db)}
    if model_id not in selectable:
        raise AppError(400, "MODEL_UNAVAILABLE", "这个向量模型不存在、已停用或暂时不可用，请重新选择")
    return selectable[model_id]


def _pick_reranker(db: Session, model_id: str | None) -> ProviderModel | None:
    """知识库选的重排序模型：必须是当前可选的；None 表示不重排序。"""
    if model_id is None:
        return None
    selectable = {m.id: m for m, _ in selectable_models(db, TYPE_RERANK)}
    if model_id not in selectable:
        raise AppError(400, "MODEL_UNAVAILABLE", "这个重排序模型不存在、已停用或暂时不可用，请重新选择")
    return selectable[model_id]


def _document_count(db: Session, kb_id: str) -> int:
    return db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id)) or 0


@router.get("/knowledge-bases", response_model=list[KbOut], summary="我能访问的知识库")
def list_kbs(account: CurrentAccount, db: Db) -> list[KbOut]:
    levels = auth.levels(db, account, RESOURCE_TYPE)
    if not levels:
        return []
    kbs = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.id.in_(levels), KnowledgeBase.status != KB_DELETING)
        .order_by(KnowledgeBase.created_at.desc())
    ).all()
    counts = dict(
        db.execute(
            select(Document.kb_id, func.count()).where(Document.kb_id.in_(levels)).group_by(Document.kb_id)
        ).all()
    )
    return [_out(db, kb, levels[kb.id], counts.get(kb.id, 0)) for kb in kbs]


@router.post("/knowledge-bases", response_model=KbOut, summary="创建知识库，创建者自动获得管理权限")
def create_kb(body: KbCreateIn, account: CurrentAccount, db: Db) -> KbOut:
    auth.require_capability(db, account, CAPABILITY_CREATE, "你没有创建知识库的权限，请联系平台管理员开通")
    model = _pick_model(db, body.embedding_model_id)
    reranker = _pick_reranker(db, body.rerank_model_id)
    kb_id = new_id()
    kb = KnowledgeBase(
        id=kb_id,
        name=body.name.strip(),
        description=body.description.strip(),
        is_public=body.is_public,
        collection_name=vector_store.collection_name(kb_id),
        embedding_model_id=model.id,
        embedding_model=model.name,
        embedding_dim=model.dim,
        rerank_model_id=reranker.id if reranker else None,
        recall_top_k=body.recall_top_k,
        rerank_top_n=body.rerank_top_n,
        chunk_config=body.chunk_config.stored(),
        status=KB_ACTIVE,
        created_by=account.id,
    )
    db.add(kb)
    db.flush()
    log_operation(
        db,
        account.id,
        "kb.create",
        "knowledge_base",
        kb.id,
        kb_id=kb.id,
        detail={"name": kb.name, "model": model.name},
    )
    try:
        vector_store.create_collection(kb.collection_name, kb.embedding_dim)
    except Exception as exc:
        db.rollback()
        logger.exception("创建 Milvus 集合失败")
        raise AppError(503, "VECTOR_STORE_UNAVAILABLE", "向量库暂时不可用，知识库未创建") from exc
    # 登记到认证服务，并把管理权限授给创建者；认证服务不可用时撤回，知识库不创建
    try:
        sync_kb(kb)
        auth.put_grant(
            resource_type=RESOURCE_TYPE,
            resource_id=kb.id,
            subject_type=SUBJECT_ACCOUNT,
            subject_id=account.id,
            level=LEVEL_MANAGE,
            operator_id=account.id,
            check_subject=False,
        )
    except AppError:
        db.rollback()
        _undo_create(kb_id, kb.collection_name)
        raise
    db.commit()
    return _out(db, kb, LEVEL_MANAGE, 0)


def _undo_create(kb_id: str, collection: str) -> None:
    """新建知识库中途失败时尽量清理；清理失败只记日志，启动时的全量对账会再清一次认证服务里的记录。"""
    try:
        vector_store.drop_collection(collection)
    except Exception as exc:
        logger.warning("清理 Milvus 集合 %s 失败：%s", collection, exc)
    try:
        auth.forget_resource(RESOURCE_TYPE, kb_id)
    except AppError as exc:
        logger.warning("从认证服务撤回知识库 %s 失败：%s", kb_id, exc.message)


@router.get("/knowledge-bases/{kb_id}", response_model=KbOut, summary="知识库详情")
def get_kb_detail(kb_id: str, account: CurrentAccount, db: Db) -> KbOut:
    kb, level = get_kb(db, account, kb_id, LEVEL_READ)
    return _out(db, kb, level, _document_count(db, kb.id))


def chunk_config_for(kb: KnowledgeBase, config: ChunkConfig | dict[str, Any]) -> ChunkConfig:
    """按知识库的切分方式确定最终设置（设计文档 22.2 节）：没写方式的补上，写了不同方式的拒绝。"""
    try:
        if isinstance(config, dict):
            config = ChunkConfig.model_validate(config)
        return with_mode(config, kb.chunk_config.get("mode", "general"))
    except ChunkModeLocked as exc:
        raise AppError(400, "CHUNK_MODE_LOCKED", str(exc)) from exc
    except ValidationError as exc:
        reasons = "；".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise AppError(400, "INVALID_PARAM", f"切分设置不正确：{reasons}") from exc


@router.patch(
    "/knowledge-bases/{kb_id}",
    response_model=KbOut,
    summary="修改知识库",
    description="修改默认切分设置需要「编辑」权限；修改名称、描述、是否公开、重排序模型、召回数量和返回数量需要「管理」权限。",
)
def update_kb(kb_id: str, body: KbUpdateIn, account: CurrentAccount, db: Db) -> KbOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "rerank_model_id" in body.model_fields_set:
        changes["rerank_model_id"] = body.rerank_model_id
    needs_manage = any(
        name in changes
        for name in ("name", "description", "is_public", "rerank_model_id", "recall_top_k", "rerank_top_n")
    )
    kb, level = get_kb(db, account, kb_id, LEVEL_MANAGE if needs_manage else LEVEL_EDIT)
    if body.chunk_config is not None:
        changes["chunk_config"] = chunk_config_for(kb, body.chunk_config).stored()
    if changes.get("rerank_top_n", kb.rerank_top_n) > changes.get("recall_top_k", kb.recall_top_k):
        raise AppError(400, "INVALID_PARAM", "返回数量不能大于召回数量")
    if changes.get("rerank_model_id") and changes["rerank_model_id"] != kb.rerank_model_id:
        _pick_reranker(db, changes["rerank_model_id"])
    before = {name: getattr(kb, name) for name in changes}
    for name, value in changes.items():
        setattr(kb, name, value.strip() if isinstance(value, str) else value)
    if changes and before != changes:
        if {"name", "is_public"} & changes.keys():
            sync_kb(kb)
        log_operation(
            db,
            account.id,
            "kb.update",
            "knowledge_base",
            kb.id,
            kb_id=kb.id,
            detail={"before": before, "after": changes},
        )
        db.commit()
    return _out(db, kb, level, _document_count(db, kb.id))


@router.delete(
    "/knowledge-bases/{kb_id}",
    summary="删除知识库：知识库、文档、切片标记删除，原始文件保留，向量库中的数据移除；界面上不能恢复",
)
def delete_kb(
    kb_id: str,
    account: CurrentAccount,
    db: Db,
    purge_retrieval: Annotated[
        bool, Query(description="同时彻底清除检索记录中这个知识库的切片摘要和文档名，在后台任务里执行")
    ] = False,
) -> dict:
    kb, _ = get_kb(db, account, kb_id, LEVEL_MANAGE)
    documents = _document_count(db, kb.id)
    kb.status = KB_DELETING
    log_operation(
        db,
        account.id,
        "kb.delete",
        "knowledge_base",
        kb.id,
        kb_id=kb.id,
        detail={"name": kb.name, "documents": documents, "purge_retrieval": purge_retrieval},
    )
    db.commit()
    enqueue(tasks.delete_knowledge_base, kb.id, account.id if purge_retrieval else None)
    return {"deleted_documents": documents}


def _start_rebuild(db: Session, kb: KnowledgeBase) -> None:
    busy = db.scalar(
        select(func.count())
        .select_from(Document)
        .where(Document.kb_id == kb.id, Document.status.in_((DOC_PARSING, DOC_EMBEDDING)))
    )
    if busy:
        raise AppError(409, "DOCUMENTS_BUSY", f"有 {busy} 份文档正在解析或入库，请等它们处理完再操作")
    kb.status = KB_REBUILDING
    kb.rebuild_error = None


@router.post(
    "/knowledge-bases/{kb_id}/rebuild",
    response_model=KbOut,
    summary="重建索引",
    description="用这个知识库的向量模型，按数据库里的切片重新生成它在 Milvus 中的全部数据。"
    "重建期间不能检索，也不能上传或修改文档。上一次重建失败时可以再次发起。",
)
def rebuild_kb(kb_id: str, account: CurrentAccount, db: Db) -> KbOut:
    kb, level = get_kb(db, account, kb_id, LEVEL_MANAGE)
    if kb.status == KB_REBUILDING and kb.rebuild_error is None:
        raise AppError(409, "INVALID_STATUS", "正在重建索引，请等待完成")
    _start_rebuild(db, kb)
    log_operation(
        db, account.id, "kb.rebuild", "knowledge_base", kb.id, kb_id=kb.id, detail={"name": kb.name}
    )
    db.commit()
    enqueue(tasks.rebuild_knowledge_base, kb.id, timeout=6 * 3600)
    return _out(db, kb, level, _document_count(db, kb.id))


@router.post(
    "/knowledge-bases/{kb_id}/switch-model",
    response_model=KbOut,
    summary="更换向量模型并重建索引",
    description="换成另一个向量模型，并立即用它重建索引。重建期间不能检索，也不能上传或修改文档；"
    "重建失败时可以重试，也可以换回原来的模型。",
)
def switch_model(kb_id: str, body: SwitchModelIn, account: CurrentAccount, db: Db) -> KbOut:
    kb, level = get_kb(db, account, kb_id, LEVEL_MANAGE)
    if kb.status == KB_REBUILDING and kb.rebuild_error is None:
        raise AppError(409, "INVALID_STATUS", "正在重建索引，请等待完成")
    if body.embedding_model_id == kb.embedding_model_id and kb.status != KB_REBUILDING:
        raise AppError(400, "INVALID_PARAM", "选择的就是现在使用的模型")
    model = _pick_model(db, body.embedding_model_id)
    _start_rebuild(db, kb)
    before = kb.embedding_model
    kb.embedding_model_id, kb.embedding_model, kb.embedding_dim = model.id, model.name, model.dim
    log_operation(
        db,
        account.id,
        "kb.switch_model",
        "knowledge_base",
        kb.id,
        kb_id=kb.id,
        detail={"name": kb.name, "before": before, "after": model.name},
    )
    db.commit()
    enqueue(tasks.rebuild_knowledge_base, kb.id, timeout=6 * 3600)
    return _out(db, kb, level, _document_count(db, kb.id))


# ---------- 授权（记录由认证服务保存，这里只做知识库层面的校验和日志） ----------


def _grant_out(grant: Grant) -> GrantOut:
    return GrantOut(
        id=grant.id,
        subject_type=grant.subject_type,  # type: ignore[arg-type]
        subject_id=grant.subject_id,
        subject_name=grant.subject_name or "（已不存在）",
        level=grant.level,  # type: ignore[arg-type]
        created_at=grant.created_at,
    )


@router.get("/knowledge-bases/{kb_id}/grants", response_model=list[GrantOut], summary="知识库的授权列表")
def list_grants(kb_id: str, account: CurrentAccount, db: Db) -> list[GrantOut]:
    kb, _ = get_kb(db, account, kb_id, LEVEL_MANAGE)
    return [_grant_out(g) for g in auth.list_grants(RESOURCE_TYPE, kb.id)]


@router.put(
    "/knowledge-bases/{kb_id}/grants",
    response_model=GrantOut,
    summary="授权给分组或账号；对象已有授权时改为新的档位",
)
def put_grant(kb_id: str, body: GrantIn, account: CurrentAccount, db: Db) -> GrantOut:
    kb, _ = get_kb(db, account, kb_id, LEVEL_MANAGE)
    grant, before = auth.put_grant(
        resource_type=RESOURCE_TYPE,
        resource_id=kb.id,
        subject_type=body.subject_type,
        subject_id=body.subject_id,
        level=body.level,
        operator_id=account.id,
    )
    if before != body.level:
        log_operation(
            db,
            account.id,
            "kb.grant",
            "kb_grant",
            grant.id,
            kb_id=kb.id,
            detail={
                "subject_type": body.subject_type,
                "subject": grant.subject_name,
                "before": before,
                "after": body.level,
            },
        )
    db.commit()
    return _grant_out(grant)


@router.delete("/knowledge-bases/{kb_id}/grants/{grant_id}", summary="取消授权")
def delete_grant(kb_id: str, grant_id: str, account: CurrentAccount, db: Db) -> dict:
    kb, _ = get_kb(db, account, kb_id, LEVEL_MANAGE)
    grant = auth.remove_grant(RESOURCE_TYPE, kb.id, grant_id)
    log_operation(
        db,
        account.id,
        "kb.revoke",
        "kb_grant",
        grant.id,
        kb_id=kb.id,
        detail={
            "subject_type": grant.subject_type,
            "subject": grant.subject_name,
            "level": grant.level,
        },
    )
    db.commit()
    return {"removed": 1}
