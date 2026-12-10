"""门户服务使用认证服务的唯一入口（设计文档 20.7、25.10 节）。身份、权限、授权、资源登记都由认证服务判定。

- 身份：CurrentAccount（登录的人，附带原始登录凭证，助手检索时原样转给知识库服务）、AdminAccount。
- 权限：levels；助手的授权：list_grants / put_grant / remove_grant。
- 资源：put_resource / forget_resource / sync_resources；模块：register_module。
- 显示：account_names。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from portal_app.authclient.client import call
from portal_app.common.errors import AppError

LEVEL_READ = "read"
LEVEL_EDIT = "edit"
LEVEL_MANAGE = "manage"
LEVEL_RANK = {LEVEL_READ: 1, LEVEL_EDIT: 2, LEVEL_MANAGE: 3}
LEVEL_NAMES = {"read": "只读", "edit": "编辑", "manage": "管理"}
SUBJECT_ACCOUNT = "account"
SUBJECT_GROUP = "group"

_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


@dataclass(frozen=True)
class Account:
    """认证服务返回的账号信息（取自 Redis 里的登录会话），加上这次请求的登录凭证。"""

    id: str
    username: str
    display_name: str
    account_type: str
    is_admin: bool
    must_change_password: bool
    token: str


def login_account(cred: Credentials) -> Account:
    if cred is None:
        raise AppError(401, "NOT_LOGGED_IN", "请先登录")
    data = call("POST", "/verify/token", json={"token": cred.credentials})
    fields = {name: data[name] for name in Account.__dataclass_fields__ if name != "token"}
    return Account(**fields, token=cred.credentials)


def current_account(account: Annotated[Account, Depends(login_account)]) -> Account:
    """已登录、已改过初始密码的个人账号。门户只给人用（设计文档 25.10 节）。"""
    if account.must_change_password:
        raise AppError(403, "PASSWORD_CHANGE_REQUIRED", "请先修改初始密码")
    if account.account_type != "person":
        raise AppError(403, "FORBIDDEN", "服务账号不能使用门户")
    return account


def require_admin(account: Annotated[Account, Depends(current_account)]) -> Account:
    if not account.is_admin:
        raise AppError(403, "FORBIDDEN", "需要平台管理员权限")
    return account


CurrentAccount = Annotated[Account, Depends(current_account)]
AdminAccount = Annotated[Account, Depends(require_admin)]


def levels(account_id: str, resource_type: str, resource_ids: Iterable[str] | None = None) -> dict[str, str]:
    """账号在这类资源上的有效档位。无权限或不存在的资源不出现。"""
    ids = None if resource_ids is None else list(dict.fromkeys(resource_ids))
    if ids is not None and not ids:
        return {}
    body = {"account_id": account_id, "resource_type": resource_type, "resource_ids": ids, "key_id": None}
    return call("POST", "/levels", json=body)["levels"]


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
    *, resource_type: str, resource_id: str, subject_type: str, subject_id: str, level: str, operator_id: str
) -> tuple[Grant, str | None]:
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
            "check_subject": True,
        },
    )
    return _grant(data["grant"]), data["before"]


def remove_grant(resource_type: str, resource_id: str, grant_id: str) -> Grant:
    data = call(
        "DELETE", f"/grants/{grant_id}", params={"resource_type": resource_type, "resource_id": resource_id}
    )
    return _grant(data)


def put_resource(resource_type: str, resource_id: str, name: str, is_public: bool) -> None:
    call("PUT", f"/resources/{resource_type}/{resource_id}", json={"name": name, "is_public": is_public})


def forget_resource(resource_type: str, resource_id: str) -> None:
    call("DELETE", f"/resources/{resource_type}/{resource_id}")


def sync_resources(resource_type: str, items: list[tuple[str, str, bool]]) -> dict[str, int]:
    body = {"items": [{"id": i, "name": n, "is_public": p} for i, n, p in items]}
    return call("PUT", f"/resources/{resource_type}", json=body)


def register_module(name: str, title: str, resource_types: list[tuple[str, str]]) -> None:
    call(
        "PUT",
        f"/modules/{name}",
        json={
            "title": title,
            "capabilities": [],
            "resource_types": [{"type": t, "label": label} for t, label in resource_types],
        },
    )


def account_names(account_ids: Iterable[str | None]) -> dict[str, str]:
    ids = sorted({a for a in account_ids if a})
    if not ids:
        return {}
    return call("POST", "/names", json={"account_ids": ids})["accounts"]
