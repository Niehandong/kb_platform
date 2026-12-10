"""业务服务登记的资源（设计文档 20.4 节）：新建、改名、改公开时登记，删除时忘掉，启动时全量对账。"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auth_app.auth.models import ApiKeyScope, AuthResource, ResourceGrant
from auth_app.common.db import deleted_values


def put_resource(db: Session, resource_type: str, resource_id: str, name: str, is_public: bool) -> None:
    """登记或更新一个资源。不提交。"""
    resource = db.get(AuthResource, (resource_type, resource_id), execution_options={"include_deleted": True})
    if resource is None:
        db.add(
            AuthResource(resource_type=resource_type, resource_id=resource_id, name=name, is_public=is_public)
        )
    else:
        # 编号由业务服务生成、不会重复使用；已删除的又被登记，说明业务服务里它还在，恢复登记
        resource.name = name
        resource.is_public = is_public
        resource.deleted_at = None
    db.flush()


def forget_resource(db: Session, resource_type: str, resource_id: str) -> None:
    """资源被删除时调用：资源和它的授权、密钥范围记录都标记删除（逻辑删除）。
    限定了范围的密钥仍保持限定。不提交。"""
    for model in (AuthResource, ResourceGrant, ApiKeyScope):
        db.execute(
            update(model)
            .where(
                model.resource_type == resource_type,
                model.resource_id == resource_id,
                model.deleted_at.is_(None),
            )
            .values(**deleted_values())
        )


def sync_resources(db: Session, resource_type: str, items: list[tuple[str, str, bool]]) -> dict[str, int]:
    """全量对账：登记清单里的全部资源，忘掉清单里没有的。返回新增、更新、删除的个数。不提交。"""
    current = {
        r.resource_id: r
        for r in db.scalars(select(AuthResource).where(AuthResource.resource_type == resource_type))
    }
    wanted = {rid: (name, is_public) for rid, name, is_public in items}
    added = updated = 0
    for rid, (name, is_public) in wanted.items():
        resource = current.get(rid)
        if resource is None:
            db.add(AuthResource(resource_type=resource_type, resource_id=rid, name=name, is_public=is_public))
            added += 1
        elif (resource.name, resource.is_public) != (name, is_public):
            resource.name, resource.is_public = name, is_public
            updated += 1
    removed = [rid for rid in current if rid not in wanted]
    for rid in removed:
        forget_resource(db, resource_type, rid)
    db.flush()
    return {"added": added, "updated": updated, "removed": len(removed)}
