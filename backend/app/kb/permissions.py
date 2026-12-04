"""知识库的权限规则，登记到注册表后由认证模块统一调用（app.auth.access）。

有效权限取以下各项中最高的一档：
1. 平台管理员：管理
2. 账号被单独授予的档位
3. 账号所在各分组被授予的档位
4. 知识库公开：只读

正在删除的知识库也会出现在结果里，由各接口自己按「不存在」处理。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.public import LEVEL_MANAGE, LEVEL_READ, Account, granted_levels, higher
from app.kb.models import KnowledgeBase

RESOURCE_TYPE = "kb"
CAPABILITY_CREATE = "kb.create"


def kb_levels(db: Session, account: Account, kb_ids: list[str] | None) -> dict[str, str]:
    query = select(KnowledgeBase.id, KnowledgeBase.is_public)
    if kb_ids is not None:
        query = query.where(KnowledgeBase.id.in_(kb_ids))
    kbs = db.execute(query).all()
    if account.is_admin:
        return {kb_id: LEVEL_MANAGE for kb_id, _ in kbs}
    existing = {kb_id for kb_id, _ in kbs}
    levels: dict[str, str] = {kb_id: LEVEL_READ for kb_id, is_public in kbs if is_public}
    for kb_id, level in granted_levels(
        db, account, RESOURCE_TYPE, kb_ids if kb_ids is not None else existing
    ).items():
        if kb_id in existing:
            levels[kb_id] = higher(levels.get(kb_id), level)
    return levels


def kb_names(db: Session, kb_ids: list[str]) -> dict[str, str]:
    return dict(
        db.execute(select(KnowledgeBase.id, KnowledgeBase.name).where(KnowledgeBase.id.in_(kb_ids))).all()
    )
