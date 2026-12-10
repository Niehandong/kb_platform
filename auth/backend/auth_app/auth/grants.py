"""资源授权：在某个资源上授给分组或账号一个档位。

授权记录对所有资源类型通用，资源本身由各业务服务管理并登记到认证服务。有效权限还要结合资源的
「公开」等规则，见 auth_app.auth.access。
"""

from collections.abc import Iterable

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from auth_app.auth.models import (
    LEVEL_MANAGE,
    LEVEL_RANK,
    SUBJECT_ACCOUNT,
    SUBJECT_GROUP,
    Account,
    GroupMember,
    ResourceGrant,
    UserGroup,
)
from auth_app.common.db import deleted_values, mark_deleted
from auth_app.common.errors import AppError


def higher(a: str | None, b: str) -> str:
    """两个档位中较高的一个；a 可以为空。"""
    return b if a is None or LEVEL_RANK[b] > LEVEL_RANK[a] else a


def granted_levels(
    db: Session, account: Account, resource_type: str, resource_ids: Iterable[str] | None = None
) -> dict[str, str]:
    """账号本人及其所在分组在这类资源上被授予的最高档位。不含管理员、公开等规则。"""
    wanted = None if resource_ids is None else list(set(resource_ids))
    if wanted is not None and not wanted:
        return {}
    my_groups = select(GroupMember.group_id).where(GroupMember.account_id == account.id)
    query = select(ResourceGrant.resource_id, ResourceGrant.level).where(
        ResourceGrant.resource_type == resource_type,
        or_(
            and_(ResourceGrant.subject_type == SUBJECT_ACCOUNT, ResourceGrant.subject_id == account.id),
            and_(ResourceGrant.subject_type == SUBJECT_GROUP, ResourceGrant.subject_id.in_(my_groups)),
        ),
    )
    if wanted is not None:
        query = query.where(ResourceGrant.resource_id.in_(wanted))
    levels: dict[str, str] = {}
    for resource_id, level in db.execute(query):
        levels[resource_id] = higher(levels.get(resource_id), level)
    return levels


def subject_names(db: Session, grants: list[ResourceGrant]) -> dict[tuple[str, str], str]:
    account_ids = [g.subject_id for g in grants if g.subject_type == SUBJECT_ACCOUNT]
    group_ids = [g.subject_id for g in grants if g.subject_type == SUBJECT_GROUP]
    names: dict[tuple[str, str], str] = {}
    if account_ids:
        for a in db.scalars(select(Account).where(Account.id.in_(account_ids))):
            names[(SUBJECT_ACCOUNT, a.id)] = f"{a.display_name}（{a.username}）"
    if group_ids:
        for g in db.scalars(select(UserGroup).where(UserGroup.id.in_(group_ids))):
            names[(SUBJECT_GROUP, g.id)] = g.name
    return names


def list_grants(db: Session, resource_type: str, resource_id: str) -> list[ResourceGrant]:
    return list(
        db.scalars(
            select(ResourceGrant)
            .where(ResourceGrant.resource_type == resource_type, ResourceGrant.resource_id == resource_id)
            .order_by(ResourceGrant.created_at)
        )
    )


def get_grant(db: Session, resource_type: str, resource_id: str, grant_id: str) -> ResourceGrant:
    grant = db.get(ResourceGrant, grant_id)
    if grant is None or grant.resource_type != resource_type or grant.resource_id != resource_id:
        raise AppError(404, "NOT_FOUND", "授权不存在")
    return grant


def _ensure_manager_remains(db: Session, grant: ResourceGrant) -> None:
    """除了要改动的这一条之外，必须还有别的「管理」授权，否则资源会变成无人可管。"""
    others = db.scalar(
        select(func.count())
        .select_from(ResourceGrant)
        .where(
            ResourceGrant.resource_type == grant.resource_type,
            ResourceGrant.resource_id == grant.resource_id,
            ResourceGrant.level == LEVEL_MANAGE,
            ResourceGrant.id != grant.id,
        )
    )
    if not others:
        raise AppError(
            400, "LAST_MANAGER", "这是最后一个「管理」授权，不能取消或降级；请先把管理权限授给其他人"
        )


def put_grant(
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    subject_type: str,
    subject_id: str,
    level: str,
    operator_id: str,
    check_subject: bool = True,
) -> tuple[ResourceGrant, str | None]:
    """授权；对象已有授权时改为新的档位。返回（授权，原来的档位）。不提交。"""
    if check_subject:
        subject = db.get(UserGroup if subject_type == SUBJECT_GROUP else Account, subject_id)
        if subject is None:
            raise AppError(400, "INVALID_PARAM", "授权对象不存在")
    grant = db.scalar(
        select(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.resource_id == resource_id,
            ResourceGrant.subject_type == subject_type,
            ResourceGrant.subject_id == subject_id,
        )
    )
    before = grant.level if grant else None
    if grant is None:
        grant = ResourceGrant(
            resource_type=resource_type,
            resource_id=resource_id,
            subject_type=subject_type,
            subject_id=subject_id,
            level=level,
            granted_by=operator_id,
        )
        db.add(grant)
    elif grant.level != level:
        if grant.level == LEVEL_MANAGE:
            _ensure_manager_remains(db, grant)
        grant.level = level
        grant.granted_by = operator_id
    db.flush()
    return grant, before


def remove_grant(db: Session, grant: ResourceGrant) -> None:
    """取消授权。不提交。"""
    if grant.level == LEVEL_MANAGE:
        _ensure_manager_remains(db, grant)
    mark_deleted(grant)
    db.flush()


def forget_subject(db: Session, subject_type: str, subject_id: str) -> int:
    """分组被删除时调用：授给它的所有授权标记删除，返回条数。不提交。"""
    return db.execute(
        update(ResourceGrant)
        .where(
            ResourceGrant.subject_type == subject_type,
            ResourceGrant.subject_id == subject_id,
            ResourceGrant.deleted_at.is_(None),
        )
        .values(**deleted_values())
    ).rowcount
