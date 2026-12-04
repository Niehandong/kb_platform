"""密钥的创建、列表、修改、吊销，以及调用时的范围和频率限制。

个人管理自己的密钥和管理员管理服务账号的密钥共用这里的逻辑。
"""

import logging
import time
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.service import log_operation
from app.auth.models import Account, ApiKey, ApiKeyKb
from app.auth.permissions import effective_levels
from app.auth.schemas import KbBrief, KeyCreateIn, KeyCreateOut, KeyOut, KeyUpdateIn
from app.auth.security import generate_api_key
from app.common.clients import get_redis
from app.common.errors import AppError
from app.kb.models import KnowledgeBase

logger = logging.getLogger(__name__)

MAX_ACTIVE_KEYS = 20


def list_keys(db: Session, account_id: str) -> list[KeyOut]:
    keys = list(
        db.scalars(select(ApiKey).where(ApiKey.account_id == account_id).order_by(ApiKey.created_at.desc()))
    )
    return keys_out(db, keys)


def keys_out(db: Session, keys: list[ApiKey]) -> list[KeyOut]:
    restricted = [k.id for k in keys if k.kb_restricted]
    scopes: dict[str, list[KbBrief]] = {key_id: [] for key_id in restricted}
    if restricted:
        rows = db.execute(
            select(ApiKeyKb.key_id, KnowledgeBase.id, KnowledgeBase.name)
            .join(KnowledgeBase, KnowledgeBase.id == ApiKeyKb.kb_id)
            .where(ApiKeyKb.key_id.in_(restricted))
            .order_by(KnowledgeBase.name)
        )
        for key_id, kb_id, kb_name in rows:
            scopes[key_id].append(KbBrief(id=kb_id, name=kb_name))
    return [
        KeyOut.model_validate(k).model_copy(update={"kb_scope": scopes.get(k.id) if k.kb_restricted else None})
        for k in keys
    ]


def _check_expiry(expires_at: datetime | None) -> None:
    if expires_at is None:
        return
    if expires_at.tzinfo is None:
        raise AppError(400, "INVALID_PARAM", "过期时间必须带时区，例如 2027-01-01T00:00:00+08:00")
    if expires_at <= datetime.now(UTC):
        raise AppError(400, "INVALID_PARAM", "过期时间必须晚于当前时间")


def _check_scope(db: Session, owner: Account, kb_ids: list[str]) -> list[str]:
    """限定的知识库必须是所属账号本身能访问的。"""
    kb_ids = list(dict.fromkeys(kb_ids))
    if not kb_ids:
        raise AppError(400, "INVALID_PARAM", "限定知识库时至少选择一个；不想限定请不传 kb_ids")
    levels = effective_levels(db, owner, kb_ids)
    denied = [kb_id for kb_id in kb_ids if kb_id not in levels]
    if denied:
        raise AppError(
            400, "KB_FORBIDDEN", "以下知识库不存在，或密钥所属的账号没有权限", {"kb_ids": denied}
        )
    return kb_ids


def _set_scope(db: Session, key: ApiKey, kb_ids: list[str] | None) -> None:
    db.execute(delete(ApiKeyKb).where(ApiKeyKb.key_id == key.id))
    key.kb_restricted = kb_ids is not None
    for kb_id in kb_ids or []:
        db.add(ApiKeyKb(key_id=key.id, kb_id=kb_id))


def create_key(db: Session, *, owner: Account, operator: Account, body: KeyCreateIn) -> KeyCreateOut:
    _check_expiry(body.expires_at)
    kb_ids = _check_scope(db, owner, body.kb_ids) if body.kb_ids is not None else None
    active = db.scalar(
        select(func.count())
        .select_from(ApiKey)
        .where(ApiKey.account_id == owner.id, ApiKey.revoked_at.is_(None))
    )
    if (active or 0) >= MAX_ACTIVE_KEYS:
        raise AppError(400, "TOO_MANY_KEYS", f"每个账号最多保留 {MAX_ACTIVE_KEYS} 把未吊销的密钥")

    plain, prefix, key_hash = generate_api_key()
    key = ApiKey(
        account_id=owner.id,
        name=body.name.strip(),
        key_prefix=prefix,
        key_hash=key_hash,
        expires_at=body.expires_at,
        rate_limit_per_minute=body.rate_limit_per_minute,
        created_by=operator.id,
    )
    db.add(key)
    db.flush()
    _set_scope(db, key, kb_ids)
    log_operation(
        db,
        operator.id,
        "key.create",
        "api_key",
        key.id,
        detail={
            "owner": owner.username,
            "name": key.name,
            "kb_count": len(kb_ids) if kb_ids is not None else "不限",
            "rate_limit": body.rate_limit_per_minute or "不限",
        },
    )
    db.commit()
    return KeyCreateOut(key=plain, info=keys_out(db, [key])[0])


def update_key(db: Session, *, owner: Account, key_id: str, operator: Account, body: KeyUpdateIn) -> KeyOut:
    key = db.get(ApiKey, key_id)
    if key is None or key.account_id != owner.id:
        raise AppError(404, "NOT_FOUND", "密钥不存在")
    if key.revoked_at is not None:
        raise AppError(409, "INVALID_STATUS", "密钥已吊销，不能修改")
    fields = body.model_fields_set
    changes: dict[str, object] = {}
    if "name" in fields and body.name is not None:
        key.name = body.name.strip()
        changes["name"] = key.name
    if "expires_at" in fields:
        _check_expiry(body.expires_at)
        key.expires_at = body.expires_at
        changes["expires_at"] = body.expires_at.isoformat() if body.expires_at else "不过期"
    if "rate_limit_per_minute" in fields:
        key.rate_limit_per_minute = body.rate_limit_per_minute
        changes["rate_limit"] = body.rate_limit_per_minute or "不限"
    if "kb_ids" in fields:
        kb_ids = _check_scope(db, owner, body.kb_ids) if body.kb_ids is not None else None
        _set_scope(db, key, kb_ids)
        changes["kb_count"] = len(kb_ids) if kb_ids is not None else "不限"
    if changes:
        log_operation(db, operator.id, "key.update", "api_key", key.id, detail={"owner": owner.username, **changes})
        db.commit()
    return keys_out(db, [key])[0]


def revoke_key(db: Session, *, owner_id: str, key_id: str, operator: Account) -> KeyOut:
    key = db.get(ApiKey, key_id)
    if key is None or key.account_id != owner_id:
        raise AppError(404, "NOT_FOUND", "密钥不存在")
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        log_operation(db, operator.id, "key.revoke", "api_key", key.id, detail={"name": key.name})
        db.commit()
    return keys_out(db, [key])[0]


# ---------- 调用时 ----------


def key_scope(db: Session, key: ApiKey) -> set[str] | None:
    """密钥限定的知识库；None 表示不限定。"""
    if not key.kb_restricted:
        return None
    return set(db.scalars(select(ApiKeyKb.kb_id).where(ApiKeyKb.key_id == key.id)))


def check_rate_limit(key: ApiKey) -> None:
    """按自然分钟计数。Redis 不可用时放行并记日志：限流不能让召回接口整体不可用。"""
    limit = key.rate_limit_per_minute
    if not limit:
        return
    now = time.time()
    minute = int(now // 60)
    counter = f"kb_platform:rate:{key.id}:{minute}"
    try:
        redis = get_redis()
        pipe = redis.pipeline()
        pipe.incr(counter)
        pipe.expire(counter, 120)
        count = pipe.execute()[0]
    except Exception as exc:
        logger.warning("调用频率计数失败，本次不限流：%s", exc)
        return
    if count > limit:
        retry_after = max(1, int(60 - now % 60) + 1)
        raise AppError(
            429,
            "RATE_LIMITED",
            f"这把密钥每分钟最多调用 {limit} 次，请稍后再试",
            {"limit_per_minute": limit, "retry_after_seconds": retry_after},
        )
