"""业务服务登记的资源（设计文档 20.4 节）：新建、改名、改公开时登记，删除时忘掉，启动时全量对账。"""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from auth_app.auth.models import ApiKeyScope, AuthResource, ResourceGrant


def put_resource(db: Session, resource_type: str, resource_id: str, name: str, is_public: bool) -> None:
    """登记或更新一个资源。不提交。"""
    resource = db.get(AuthResource, (resource_type, resource_id))
    if resource is None:
        db.add(
            AuthResource(resource_type=resource_type, resource_id=resource_id, name=name, is_public=is_public)
        )
    else:
        resource.name = name
        resource.is_public = is_public
    db.flush()


def forget_resource(db: Session, resource_type: str, resource_id: str) -> None:
    """资源被删除时调用：忘掉资源，清掉它的授权和密钥范围记录。限定了范围的密钥仍保持限定。不提交。"""
    db.execute(
        delete(AuthResource).where(
            AuthResource.resource_type == resource_type, AuthResource.resource_id == resource_id
        )
    )
    db.execute(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type, ResourceGrant.resource_id == resource_id
        )
    )
    db.execute(
        delete(ApiKeyScope).where(
            ApiKeyScope.resource_type == resource_type, ApiKeyScope.resource_id == resource_id
        )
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
