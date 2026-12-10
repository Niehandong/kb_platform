"""接口的身份校验。

管理接口（/api/v1）用登录凭证，召回接口（/open/v1）用密钥。两者都放在请求头：
    Authorization: Bearer <登录凭证或密钥>
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth_app.auth import access, sessions
from auth_app.auth.keys import Scopes, check_rate_limit, key_scopes
from auth_app.auth.models import ACCOUNT_PERSON, STATUS_ACTIVE, Account, ApiKey
from auth_app.auth.security import API_KEY_PREFIX, decode_token, hash_api_key
from auth_app.common.db import get_db
from auth_app.common.errors import AppError

_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
Db = Annotated[Session, Depends(get_db)]

_LAST_USED_INTERVAL = timedelta(minutes=1)


def session_of(token: str | None) -> tuple[str, dict]:
    """校验登录凭证（设计文档 24.5 节）：验签名，再从 Redis 读会话。返回（会话编号，会话里的用户信息）。"""
    if not token:
        raise AppError(401, "NOT_LOGGED_IN", "请先登录")
    payload = decode_token(token)
    if payload is None:
        raise AppError(401, "INVALID_TOKEN", "登录已失效，请重新登录")
    info = sessions.read(payload["sid"])
    if info is None or info.get("id") != payload["sub"]:
        raise AppError(401, "INVALID_TOKEN", "登录已失效，请重新登录")
    return payload["sid"], info


def current_sid(cred: Credentials) -> str:
    return session_of(cred.credentials if cred else None)[0]


def login_account(cred: Credentials, db: Db) -> Account:
    """已登录的账号。允许「必须修改密码」的账号通过，只用于查看自己和修改密码。

    会话由 Redis 判定；认证服务自己的接口还要改数据，所以再取一次数据库里的账号。
    """
    _, info = session_of(cred.credentials if cred else None)
    account = db.get(Account, info["id"])
    if account is None or account.status != STATUS_ACTIVE or account.account_type != ACCOUNT_PERSON:
        raise AppError(401, "INVALID_TOKEN", "登录已失效，请重新登录")
    return account


def current_account(account: Annotated[Account, Depends(login_account)]) -> Account:
    """已登录且不处于「必须修改密码」状态的账号。绝大多数管理接口使用这个。"""
    if account.must_change_password:
        raise AppError(403, "PASSWORD_CHANGE_REQUIRED", "请先修改初始密码")
    return account


def require_admin(account: Annotated[Account, Depends(current_account)]) -> Account:
    if not account.is_admin:
        raise AppError(403, "FORBIDDEN", "需要平台管理员权限")
    return account


@dataclass
class KeyCaller:
    """用密钥调用的一方：密钥、所属账号，以及密钥限定的范围。

    不限定范围的密钥等同所属账号的全部权限；限定了的密钥，实际权限是所属账号的权限与范围的交集，
    范围里没有列出的资源类型一律不能访问。
    """

    account: Account
    key: ApiKey
    scopes: Scopes | None

    @property
    def key_id(self) -> str:
        return self.key.id

    def allowed(self, resource_type: str) -> set[str] | None:
        """这把密钥在这类资源上限定的编号；None 表示不限定。"""
        if self.scopes is None:
            return None
        return set(self.scopes.get(resource_type, []))

    def levels(
        self, db: Session, resource_type: str, resource_ids: Iterable[str] | None = None
    ) -> dict[str, str]:
        """这把密钥在这类资源上的有效档位。"""
        allowed = self.allowed(resource_type)
        if allowed is not None:
            resource_ids = allowed if resource_ids is None else allowed.intersection(resource_ids)
            if not resource_ids:
                return {}
        return access.levels(db, self.account, resource_type, resource_ids)


def key_caller(cred: Credentials, db: Db) -> KeyCaller:
    """用密钥调用的一方。密钥不存在、过期、已删除，或所属账号停用时一律返回同样的错误。"""
    invalid = AppError(401, "INVALID_KEY", "密钥无效")
    if cred is None or not cred.credentials.startswith(API_KEY_PREFIX):
        raise invalid
    key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(cred.credentials)))
    now = datetime.now(UTC)
    if key is None or key.revoked_at is not None or (key.expires_at and key.expires_at <= now):
        raise invalid
    account = db.get(Account, key.account_id)
    if account is None or account.status != STATUS_ACTIVE:
        raise invalid
    check_rate_limit(key)
    # 最近使用时间只精确到分钟级，避免每次调用都写库
    if key.last_used_at is None or now - key.last_used_at > _LAST_USED_INTERVAL:
        key.last_used_at = now
        db.commit()
    return KeyCaller(account=account, key=key, scopes=key_scopes(db, key))


LoginAccount = Annotated[Account, Depends(login_account)]
CurrentAccount = Annotated[Account, Depends(current_account)]
AdminAccount = Annotated[Account, Depends(require_admin)]
Caller = Annotated[KeyCaller, Depends(key_caller)]
SessionId = Annotated[str, Depends(current_sid)]
