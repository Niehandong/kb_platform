"""认证服务能力的本地封装：身份依赖、权限、能力、授权、资源登记、名称查询。实际判定都在认证服务里。"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from kb_app import registry
from kb_app.authclient.client import call
from kb_app.common.db import get_db
from kb_app.common.errors import AppError

LEVEL_READ = "read"
LEVEL_EDIT = "edit"
LEVEL_MANAGE = "manage"
LEVEL_RANK = {LEVEL_READ: 1, LEVEL_EDIT: 2, LEVEL_MANAGE: 3}
LEVEL_NAMES = {"read": "只读", "edit": "编辑", "manage": "管理"}
SUBJECT_GROUP = "group"
SUBJECT_ACCOUNT = "account"

_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
Db = Annotated[Session, Depends(get_db)]


# ---------- 身份 ----------


@dataclass(frozen=True)
class Account:
    """认证服务返回的账号信息。字段与认证服务的账号表同名。"""

    id: str
    username: str
    display_name: str
    account_type: str
    is_admin: bool
    must_change_password: bool


def _account(data: dict[str, Any]) -> Account:
    return Account(**{name: data[name] for name in Account.__dataclass_fields__})


def login_account(cred: Credentials) -> Account:
    """已登录的账号，交给认证服务校验登录凭证。"""
    if cred is None:
        raise AppError(401, "NOT_LOGGED_IN", "请先登录")
    return _account(call("POST", "/verify/token", json={"token": cred.credentials}))


def current_account(account: Annotated[Account, Depends(login_account)]) -> Account:
    """已登录且不处于「必须修改密码」状态的账号。"""
    if account.must_change_password:
        raise AppError(403, "PASSWORD_CHANGE_REQUIRED", "请先修改初始密码")
    return account


def require_admin(account: Annotated[Account, Depends(current_account)]) -> Account:
    if not account.is_admin:
        raise AppError(403, "FORBIDDEN", "需要平台管理员权限")
    return account


@dataclass(frozen=True)
class KeyCaller:
    """用密钥调用的一方：所属账号、密钥，以及密钥限定的范围（None 表示不限定）。"""

    account: Account
    key_id: str
    key_name: str
    scopes: dict[str, list[str]] | None

    def allowed(self, resource_type: str) -> set[str] | None:
        """这把密钥在这类资源上限定的编号；None 表示不限定。"""
        if self.scopes is None:
            return None
        return set(self.scopes.get(resource_type, []))

    def levels(
        self, db: Session, resource_type: str, resource_ids: Iterable[str] | None = None
    ) -> dict[str, str]:
        """这把密钥在这类资源上的有效档位：所属账号的档位与限定范围的交集，由认证服务计算。"""
        return _levels(self.account.id, resource_type, resource_ids, key_id=self.key_id)


def key_caller(cred: Credentials) -> KeyCaller:
    """用密钥调用的一方，交给认证服务校验密钥（同时做频率限制）。"""
    if cred is None:
        raise AppError(401, "INVALID_KEY", "密钥无效")
    data = call("POST", "/verify/key", json={"key": cred.credentials})
    return KeyCaller(
        account=_account(data["account"]),
        key_id=data["key"]["id"],
        key_name=data["key"]["name"],
        scopes=data["scopes"],
    )


LoginAccount = Annotated[Account, Depends(login_account)]
CurrentAccount = Annotated[Account, Depends(current_account)]
AdminAccount = Annotated[Account, Depends(require_admin)]
Caller = Annotated[KeyCaller, Depends(key_caller)]


# ---------- 权限与能力 ----------


def _levels(
    account_id: str, resource_type: str, resource_ids: Iterable[str] | None, key_id: str | None = None
) -> dict[str, str]:
    ids = None if resource_ids is None else list(dict.fromkeys(resource_ids))
    if ids is not None and not ids:
        return {}
    body = {"account_id": account_id, "resource_type": resource_type, "resource_ids": ids, "key_id": key_id}
    return call("POST", "/levels", json=body)["levels"]


def levels(
    db: Session, account: Account, resource_type: str, resource_ids: Iterable[str] | None = None
) -> dict[str, str]:
    """账号在这类资源上的有效档位。无权限或不存在的资源不出现。resource_ids 为 None 时计算全部。"""
    return _levels(account.id, resource_type, resource_ids)


def has_level(actual: str | None, required: str) -> bool:
    return actual is not None and LEVEL_RANK[actual] >= LEVEL_RANK[required]


def require_level(db: Session, account: Account, resource_type: str, resource_id: str, required: str) -> str:
    """要求账号在资源上至少有 required 档位，返回实际档位。

    完全无权限时按「不存在」处理，不泄露资源是否存在；有权限但档位不够时返回 403。
    """
    actual = _levels(account.id, resource_type, [resource_id]).get(resource_id)
    if actual is None:
        rt = registry.resource_type(resource_type)
        raise AppError(404, "NOT_FOUND", f"{rt.label if rt else '资源'}不存在")
    if not has_level(actual, required):
        raise AppError(
            403, "FORBIDDEN", f"需要「{LEVEL_NAMES[required]}」权限", {"required": required, "actual": actual}
        )
    return actual


def has_capability(db: Session, account: Account, code: str) -> bool:
    return bool(call("POST", "/capability", json={"account_id": account.id, "code": code})["allowed"])


def require_capability(db: Session, account: Account, code: str, message: str) -> None:
    if not has_capability(db, account, code):
        raise AppError(403, "FORBIDDEN", message)


# ---------- 授权 ----------


@dataclass(frozen=True)
class Grant:
    id: str
    subject_type: str
    subject_id: str
    subject_name: str | None
    level: str
    created_at: datetime


def _grant(data: dict[str, Any]) -> Grant:
    return Grant(
        id=data["id"],
        subject_type=data["subject_type"],
        subject_id=data["subject_id"],
        subject_name=data["subject_name"],
        level=data["level"],
        created_at=datetime.fromisoformat(data["created_at"]),
    )


def list_grants(resource_type: str, resource_id: str) -> list[Grant]:
    items = call("GET", "/grants", params={"resource_type": resource_type, "resource_id": resource_id})
    return [_grant(g) for g in items]


def put_grant(
    *,
    resource_type: str,
    resource_id: str,
    subject_type: str,
    subject_id: str,
    level: str,
    operator_id: str,
    check_subject: bool = True,
) -> tuple[Grant, str | None]:
    """授权；对象已有授权时改为新的档位。返回（授权，原来的档位）。认证服务里立即生效。"""
    data = call(
        "PUT",
        "/grants",
        json={
            "resource_type": resource_type,
            "resource_id": resource_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "level": level,
            "operator_id": operator_id,
            "check_subject": check_subject,
        },
    )
    return _grant(data["grant"]), data["before"]


def remove_grant(resource_type: str, resource_id: str, grant_id: str) -> Grant:
    """取消授权，返回被取消的授权。"""
    data = call(
        "DELETE", f"/grants/{grant_id}", params={"resource_type": resource_type, "resource_id": resource_id}
    )
    return _grant(data)


# ---------- 资源与模块的登记 ----------


def put_resource(resource_type: str, resource_id: str, name: str, is_public: bool) -> None:
    """资源新建、改名、改公开时调用。"""
    call("PUT", f"/resources/{resource_type}/{resource_id}", json={"name": name, "is_public": is_public})


def forget_resource(resource_type: str, resource_id: str) -> None:
    """资源删除后调用：认证服务忘掉它，并清掉它的授权和密钥范围。"""
    call("DELETE", f"/resources/{resource_type}/{resource_id}")


def sync_resources(resource_type: str, items: list[tuple[str, str, bool]]) -> dict[str, int]:
    """全量对账，items 为 [(编号, 名称, 是否公开)]。"""
    body = {"items": [{"id": i, "name": n, "is_public": p} for i, n, p in items]}
    return call("PUT", f"/resources/{resource_type}", json=body)


def register_module(module: registry.Module) -> None:
    """登记模块的标题、能力和资源类型。"""
    call(
        "PUT",
        f"/modules/{module.name}",
        json={
            "title": module.title,
            "capabilities": [
                {"code": c.code, "label": c.label, "default_for_person": c.default_for_person}
                for c in module.capabilities
            ],
            "resource_types": [{"type": r.type, "label": r.label} for r in module.resource_types],
        },
    )


# ---------- 显示 ----------


def account_names(account_ids: Iterable[str | None]) -> dict[str, str]:
    """账号编号到「显示名称（登录名）」；已不存在的不出现。"""
    ids = sorted({a for a in account_ids if a})
    if not ids:
        return {}
    return call("POST", "/names", json={"account_ids": ids})["accounts"]


def key_names(key_ids: Iterable[str | None]) -> dict[str, str]:
    """密钥编号到名称；已删除的不出现。"""
    ids = sorted({k for k in key_ids if k})
    if not ids:
        return {}
    return call("POST", "/names", json={"key_ids": ids})["keys"]
