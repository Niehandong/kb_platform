"""资源权限判定：所有接口都通过这里判断账号在某个资源上的权限，不在别处自己写判断。

具体规则由资源所属的模块在注册表里登记（app.registry.ResourceType.levels），通常是：
平台管理员为管理；账号及所在分组被授予的档位（app.auth.grants）；资源自己的规则（如知识库公开时只读）。
"""

from collections.abc import Iterable

from sqlalchemy.orm import Session

from app import registry
from app.auth.models import LEVEL_RANK, Account
from app.common.errors import AppError

LEVEL_NAMES = {"read": "只读", "edit": "编辑", "manage": "管理"}


def _resource_type(resource_type: str) -> registry.ResourceType:
    rt = registry.resource_type(resource_type)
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
    return _resource_type(resource_type).levels(db, account, wanted)


def has_level(actual: str | None, required: str) -> bool:
    return actual is not None and LEVEL_RANK[actual] >= LEVEL_RANK[required]


def require_level(db: Session, account: Account, resource_type: str, resource_id: str, required: str) -> str:
    """要求账号在资源上至少有 required 档位，返回实际档位。

    完全无权限时按「不存在」处理，不泄露资源是否存在；有权限但档位不够时返回 403。
    """
    rt = _resource_type(resource_type)
    actual = rt.levels(db, account, [resource_id]).get(resource_id)
    if actual is None:
        raise AppError(404, "NOT_FOUND", f"{rt.label}不存在")
    if not has_level(actual, required):
        raise AppError(
            403, "FORBIDDEN", f"需要「{LEVEL_NAMES[required]}」权限", {"required": required, "actual": actual}
        )
    return actual


def resource_names(db: Session, resource_type: str, resource_ids: list[str]) -> dict[str, str]:
    if not resource_ids:
        return {}
    return _resource_type(resource_type).names(db, resource_ids)
