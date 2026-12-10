"""账号能力：例如「创建知识库」。能力由业务服务登记模块时声明（auth_app.auth.modules），管理员可以对单个账号设置开关。

平台管理员拥有全部能力；服务账号不能登录管理界面，没有任何能力；
个人账号取管理员设置的值，没有设置过时取模块声明的默认值。
"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auth_app.auth import modules
from auth_app.auth.models import ACCOUNT_PERSON, Account, AccountCapability
from auth_app.auth.schemas import AccountOut
from auth_app.common.db import deleted_values
from auth_app.common.errors import AppError


def capabilities_of(db: Session, account: Account) -> dict[str, bool]:
    declared = modules.capabilities(db)
    if account.is_admin:
        return {c.code: True for c in declared}
    if account.account_type != ACCOUNT_PERSON:
        return {c.code: False for c in declared}
    stored = dict(
        db.execute(
            select(AccountCapability.capability, AccountCapability.allowed).where(
                AccountCapability.account_id == account.id
            )
        ).all()
    )
    return {c.code: stored.get(c.code, c.default_for_person) for c in declared}


def has_capability(db: Session, account: Account, code: str) -> bool:
    return capabilities_of(db, account).get(code, False)


def require_capability(db: Session, account: Account, code: str, message: str) -> None:
    if not has_capability(db, account, code):
        raise AppError(403, "FORBIDDEN", message)


def set_capabilities(db: Session, account: Account, values: dict[str, bool]) -> dict[str, bool]:
    """设置个人账号的能力，只改给出的这些：旧记录标记删除，与默认值不同时再新增一条。返回实际改动。不提交。"""
    declared = {c.code: c for c in modules.capabilities(db)}
    unknown = [code for code in values if code not in declared]
    if unknown:
        raise AppError(400, "INVALID_PARAM", "以下能力不存在或所属模块未启用", {"capabilities": unknown})
    before = capabilities_of(db, account)
    changed: dict[str, bool] = {}
    for code, allowed in values.items():
        db.execute(
            update(AccountCapability)
            .where(
                AccountCapability.account_id == account.id,
                AccountCapability.capability == code,
                AccountCapability.deleted_at.is_(None),
            )
            .values(**deleted_values())
        )
        if allowed != declared[code].default_for_person:
            db.add(AccountCapability(account_id=account.id, capability=code, allowed=allowed))
        if before.get(code) != allowed:
            changed[code] = allowed
    db.flush()
    return changed


def account_out(db: Session, account: Account) -> AccountOut:
    """账号的完整信息，带上能力。"""
    return AccountOut.model_validate(account).model_copy(
        update={"capabilities": capabilities_of(db, account)}
    )
