"""登录会话（设计文档 24.5 节）：会话和用户信息存在 Redis 里，只有认证服务读写。

- 登录时签发 JWT（sub 账号编号、sid 会话编号），同时写入 auth:session:<sid>，值是用户信息，
  过期时间与 JWT 相同；auth:account_sessions:<账号编号> 记下这个账号的全部会话。
- 校验凭证：先验 JWT 签名，再读 Redis。读不到就是未登录（已退出、已被踢下线或已过期）。
- 退出登录删当前会话；停用账号、重置密码、修改密码时删这个账号的全部会话；
  改显示名、管理员身份时更新会话里的用户信息。
- Redis 不可用时登录和校验都失败（503）。
"""

import json
import logging
import secrets
from datetime import datetime
from typing import Any

from redis.exceptions import RedisError

from auth_app.auth.models import Account
from auth_app.auth.security import create_token
from auth_app.common.clients import get_redis
from auth_app.common.errors import AppError
from auth_app.config import get_settings

logger = logging.getLogger(__name__)

SESSION_KEY = "auth:session:{}"
ACCOUNT_KEY = "auth:account_sessions:{}"


def _unavailable(exc: Exception) -> AppError:
    logger.warning("读写登录会话失败：%s", exc)
    return AppError(503, "SESSION_UNAVAILABLE", "登录服务暂时不可用，请稍后再试")


def user_info(account: Account) -> dict[str, Any]:
    """存进会话、返回给其他服务的用户信息。"""
    return {
        "id": account.id,
        "username": account.username,
        "display_name": account.display_name,
        "account_type": account.account_type,
        "is_admin": account.is_admin,
        "must_change_password": account.must_change_password,
    }


def create(account: Account) -> tuple[str, datetime]:
    """新建会话并签发登录凭证，返回（凭证，过期时间）。"""
    sid = secrets.token_hex(16)
    ttl = get_settings().TOKEN_EXPIRE_HOURS * 3600
    token, expires_at = create_token(account.id, sid)
    try:
        pipe = get_redis().pipeline()
        pipe.set(SESSION_KEY.format(sid), json.dumps(user_info(account), ensure_ascii=False), ex=ttl)
        pipe.sadd(ACCOUNT_KEY.format(account.id), sid)
        pipe.expire(ACCOUNT_KEY.format(account.id), ttl)
        pipe.execute()
    except RedisError as exc:
        raise _unavailable(exc) from exc
    return token, expires_at


def read(sid: str) -> dict[str, Any] | None:
    """会话里的用户信息；会话不存在时返回 None。"""
    try:
        raw = get_redis().get(SESSION_KEY.format(sid))
    except RedisError as exc:
        raise _unavailable(exc) from exc
    return json.loads(raw) if raw else None


def revoke(account_id: str, sid: str) -> None:
    """删除一个会话（退出登录）。"""
    try:
        pipe = get_redis().pipeline()
        pipe.delete(SESSION_KEY.format(sid))
        pipe.srem(ACCOUNT_KEY.format(account_id), sid)
        pipe.execute()
    except RedisError as exc:
        raise _unavailable(exc) from exc


def revoke_account(account_id: str) -> int:
    """删除这个账号的全部会话（停用、重置密码、修改密码），返回删除的个数。"""
    try:
        redis = get_redis()
        sids = [
            s.decode() if isinstance(s, bytes) else s for s in redis.smembers(ACCOUNT_KEY.format(account_id))
        ]
        pipe = redis.pipeline()
        for sid in sids:
            pipe.delete(SESSION_KEY.format(sid))
        pipe.delete(ACCOUNT_KEY.format(account_id))
        results = pipe.execute()
    except RedisError as exc:
        raise _unavailable(exc) from exc
    return sum(int(r) for r in results[: len(sids)])


def refresh_account(account: Account) -> None:
    """账号信息变了（显示名、管理员身份），更新这个账号所有会话里的用户信息，过期时间不变。"""
    try:
        redis = get_redis()
        key = ACCOUNT_KEY.format(account.id)
        value = json.dumps(user_info(account), ensure_ascii=False)
        for raw in redis.smembers(key):
            sid = raw.decode() if isinstance(raw, bytes) else raw
            # XX：只更新还存在的会话；KEEPTTL：保持原来的过期时间
            if not redis.set(SESSION_KEY.format(sid), value, xx=True, keepttl=True):
                redis.srem(key, sid)
    except RedisError as exc:
        raise _unavailable(exc) from exc
