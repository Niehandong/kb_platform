"""哪些助手对当前用户可用（设计文档 25.2 节第 2、3 条，25.10 节）。

- 用户对助手有只读及以上权限，并且助手已启用；
- 检索范围 = 助手绑定的知识库 ∩ 用户本人有只读权限的库；一个都没有时助手对他不可用；
- 部分没有权限时照常使用，不提示缺了哪些。
"""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from portal_app import authclient
from portal_app.models import Assistant, AssistantKb

RESOURCE_ASSISTANT = "assistant"
RESOURCE_KB = "kb"
NO_KB_REASON = "暂无可用的知识库，请联系管理员"


@dataclass(frozen=True)
class UsableAssistant:
    assistant: Assistant
    kb_ids: list[str]

    @property
    def available(self) -> bool:
        return bool(self.kb_ids)


def bound_kbs(db: Session, assistant_ids: list[str]) -> dict[str, list[AssistantKb]]:
    rows = db.scalars(
        select(AssistantKb)
        .where(AssistantKb.assistant_id.in_(assistant_ids))
        .order_by(AssistantKb.created_at)
    )
    out: dict[str, list[AssistantKb]] = defaultdict(list)
    for row in rows:
        out[row.assistant_id].append(row)
    return out


def assistants_for(db: Session, account_id: str) -> list[UsableAssistant]:
    """用户有权限的已启用助手，附带各自对他可检索的知识库（可能为空，即不可用）。"""
    enabled = db.scalars(
        select(Assistant)
        .where(Assistant.enabled.is_(True))
        .order_by(Assistant.sort_order, Assistant.created_at)
    ).all()
    if not enabled:
        return []
    granted = authclient.levels(account_id, RESOURCE_ASSISTANT, [a.id for a in enabled])
    mine = [a for a in enabled if a.id in granted]
    if not mine:
        return []
    bindings = bound_kbs(db, [a.id for a in mine])
    all_kbs = {b.kb_id for rows in bindings.values() for b in rows}
    readable = set(authclient.levels(account_id, RESOURCE_KB, all_kbs)) if all_kbs else set()
    return [
        UsableAssistant(a, [b.kb_id for b in bindings.get(a.id, []) if b.kb_id in readable]) for a in mine
    ]


def usable(db: Session, account_id: str) -> list[UsableAssistant]:
    """可以实际使用的助手（至少有一个可检索的知识库）。"""
    return [u for u in assistants_for(db, account_id) if u.available]
