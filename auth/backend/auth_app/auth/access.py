"""资源权限判定（设计文档 20.4 节）：所有服务都通过认证服务判断账号在某个资源上的权限。

资源由业务服务登记在 auth_resource，只对登记过的资源计算，没登记的视为不存在。
有效档位取以下各项中最高的一档，对所有资源类型通用：
1. 平台管理员：管理
2. 账号本人或所在分组被授予的档位（auth_app.auth.grants）
3. 资源公开：只读
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from auth_app.auth import modules
from auth_app.auth.grants import granted_levels, higher
from auth_app.auth.models import LEVEL_MANAGE, LEVEL_RANK, LEVEL_READ, Account, AuthResource
from auth_app.common.errors import AppError

LEVEL_NAMES = {"read": "只读", "edit": "编辑", "manage": "管理"}


def _resource_type(db: Session, resource_type: str) -> modules.ResourceType:
    rt = modules.resource_type(db, resource_type)
    if rt is None:
        raise AppError(400, "INVALID_PARAM", f"资源类型 {resource_type} 不存在或所属模块未启用")
    return rt


def levels(
    db: Session, account: Account, resource_type: str, resource_ids: Iterable[str] | None = None
) -> dict[str, str]:
    """账号在这类资源上的有效档位。无权限或不存在的资源不出现。resource_ids 为 None 时计算全部。"""
    wanted = None if resource_ids is None else list(dict.fromkeys(resource_ids))
    if wanted is not None and not wanted:
        return {}
    _resource_type(db, resource_type)
    query = select(AuthResource.resource_id, AuthResource.is_public).where(
        AuthResource.resource_type == resource_type
    )
    if wanted is not None:
        query = query.where(AuthResource.resource_id.in_(wanted))
    resources = db.execute(query).all()
    if account.is_admin:
        return {rid: LEVEL_MANAGE for rid, _ in resources}
    existing = {rid for rid, _ in resources}
    result: dict[str, str] = {rid: LEVEL_READ for rid, is_public in resources if is_public}
    for rid, level in granted_levels(db, account, resource_type, existing).items():
        result[rid] = higher(result.get(rid), level)
    return result


def has_level(actual: str | None, required: str) -> bool:
    return actual is not None and LEVEL_RANK[actual] >= LEVEL_RANK[required]


def require_level(db: Session, account: Account, resource_type: str, resource_id: str, required: str) -> str:
    """要求账号在资源上至少有 required 档位，返回实际档位。

    完全无权限时按「不存在」处理，不泄露资源是否存在；有权限但档位不够时返回 403。
    """
    rt = _resource_type(db, resource_type)
    actual = levels(db, account, resource_type, [resource_id]).get(resource_id)
    if actual is None:
        raise AppError(404, "NOT_FOUND", f"{rt.label}不存在")
    if not has_level(actual, required):
        raise AppError(
            403, "FORBIDDEN", f"需要「{LEVEL_NAMES[required]}」权限", {"required": required, "actual": actual}
        )
    return actual


def resource_names(db: Session, resource_type: str, resource_ids: list[str]) -> dict[str, str]:
    """资源编号到名称；已不存在的不出现。"""
    if not resource_ids:
        return {}
    _resource_type(db, resource_type)
    return dict(
        db.execute(
            select(AuthResource.resource_id, AuthResource.name).where(
                AuthResource.resource_type == resource_type, AuthResource.resource_id.in_(resource_ids)
            )
        ).all()
    )
