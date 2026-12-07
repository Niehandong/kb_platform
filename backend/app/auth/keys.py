"""密钥的创建、列表、修改、吊销，以及调用时的范围和频率限制。

个人管理自己的密钥和管理员管理服务账号的密钥共用这里的逻辑。
"""

import logging
import time
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.service import log_operation
from app.auth import access
from app.auth.models import Account, ApiKey, ApiKeyScope
from app.auth.schemas import KeyCreateIn, KeyCreateOut, KeyOut, KeyUpdateIn, ResourceBrief
from app.auth.security import generate_api_key
from app.common.clients import get_redis
from app.common.errors import AppError

logger = logging.getLogger(__name__)

MAX_ACTIVE_KEYS = 20
MAX_SCOPE_ITEMS = 200

Scopes = dict[str, list[str]]


def key_names(db: Session, key_ids: set[str | None]) -> dict[str, str]:
    """密钥编号到名称，给日志等处显示用；已删除的密钥不出现。"""
    ids = [k for k in key_ids if k]
    if not ids:
        return {}
    return dict(db.execute(select(ApiKey.id, ApiKey.name).where(ApiKey.id.in_(ids))).all())


def list_keys(db: Session, account_id: str) -> list[KeyOut]:
    keys = list(
        db.scalars(select(ApiKey).where(ApiKey.account_id == account_id).order_by(ApiKey.created_at.desc()))
    )
    return keys_out(db, keys)


def stored_scopes(db: Session, key_ids: list[str]) -> dict[str, Scopes]:
    """各密钥的范围记录：{密钥: {资源类型: [资源编号]}}。"""
    result: dict[str, Scopes] = {key_id: {} for key_id in key_ids}
    if key_ids:
        rows = db.execute(
            select(ApiKeyScope.key_id, ApiKeyScope.resource_type, ApiKeyScope.resource_id).where(
                ApiKeyScope.key_id.in_(key_ids)
            )
        )
        for key_id, resource_type, resource_id in rows:
            result[key_id].setdefault(resource_type, []).append(resource_id)
    return result


def _named(db: Session, scopes: Scopes) -> dict[str, list[ResourceBrief]]:
    """把范围里的编号换成名称。资源类型所属模块未启用时只显示编号；已删除的资源不显示。"""
    out: dict[str, list[ResourceBrief]] = {}
    for resource_type, ids in scopes.items():
        try:
            names = access.resource_names(db, resource_type, ids)
        except AppError:
            names = {i: i for i in ids}
        out[resource_type] = sorted(
            (ResourceBrief(id=i, name=names[i]) for i in ids if i in names), key=lambda b: b.name
        )
    return out


def keys_out(db: Session, keys: list[ApiKey]) -> list[KeyOut]:
    scopes = stored_scopes(db, [k.id for k in keys if k.scope_restricted])
    return [
        KeyOut.model_validate(k).model_copy(
            update={"scopes": _named(db, scopes[k.id]) if k.scope_restricted else None}
        )
        for k in keys
    ]


def _check_expiry(expires_at: datetime | None) -> None:
    if expires_at is None:
        return
    if expires_at.tzinfo is None:
        raise AppError(400, "INVALID_PARAM", "过期时间必须带时区，例如 2027-01-01T00:00:00+08:00")
    if expires_at <= datetime.now(UTC):
        raise AppError(400, "INVALID_PARAM", "过期时间必须晚于当前时间")


def _check_scope(db: Session, owner: Account, scopes: Scopes) -> Scopes:
    """限定的资源必须是所属账号本身能访问的。"""
    cleaned = {t: list(dict.fromkeys(ids)) for t, ids in scopes.items() if ids}
    total = sum(len(ids) for ids in cleaned.values())
    if not total:
        raise AppError(400, "INVALID_PARAM", "限定范围时至少选择一项；不想限定请不传 scopes")
    if total > MAX_SCOPE_ITEMS:
        raise AppError(400, "INVALID_PARAM", f"限定范围最多 {MAX_SCOPE_ITEMS} 项")
    for resource_type, ids in cleaned.items():
        levels = access.levels(db, owner, resource_type, ids)
        denied = [i for i in ids if i not in levels]
        if denied:
            raise AppError(
                400,
                "SCOPE_FORBIDDEN",
                "以下资源不存在，或密钥所属的账号没有权限",
                {"resource_type": resource_type, "ids": denied},
            )
    return cleaned


def _set_scope(db: Session, key: ApiKey, scopes: Scopes | None) -> None:
    db.execute(delete(ApiKeyScope).where(ApiKeyScope.key_id == key.id))
    key.scope_restricted = scopes is not None
    for resource_type, ids in (scopes or {}).items():
        for resource_id in ids:
            db.add(ApiKeyScope(key_id=key.id, resource_type=resource_type, resource_id=resource_id))


def _scope_summary(scopes: Scopes | None) -> object:
    if scopes is None:
        return "不限"
    return {t: len(ids) for t, ids in scopes.items()}


def create_key(db: Session, *, owner: Account, operator: Account, body: KeyCreateIn) -> KeyCreateOut:
    _check_expiry(body.expires_at)
    scopes = _check_scope(db, owner, body.scopes) if body.scopes is not None else None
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
    _set_scope(db, key, scopes)
    log_operation(
        db,
        operator.id,
        "key.create",
        "api_key",
        key.id,
        detail={
            "owner": owner.username,
            "name": key.name,
            "scope": _scope_summary(scopes),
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
    if "scopes" in fields:
        scopes = _check_scope(db, owner, body.scopes) if body.scopes is not None else None
        _set_scope(db, key, scopes)
        changes["scope"] = _scope_summary(scopes)
    if changes:
        log_operation(
            db, operator.id, "key.update", "api_key", key.id, detail={"owner": owner.username, **changes}
        )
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


def key_scopes(db: Session, key: ApiKey) -> Scopes | None:
    """密钥限定的资源；None 表示不限定。"""
    if not key.scope_restricted:
        return None
    return stored_scopes(db, [key.id])[key.id]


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
