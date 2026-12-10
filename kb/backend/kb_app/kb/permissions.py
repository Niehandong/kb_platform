"""知识库的权限：由认证服务判定（设计文档 20.4 节），这里只负责把知识库登记给认证服务。

有效权限取以下各项中最高的一档（规则在认证服务里，对所有资源类型通用）：
1. 平台管理员：管理
2. 账号被单独授予的档位
3. 账号所在各分组被授予的档位
4. 知识库公开：只读

正在删除的知识库也会出现在结果里（删除任务结束时才从认证服务里忘掉），由各接口自己按「不存在」处理。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from kb_app import authclient
from kb_app.kb.models import KnowledgeBase

RESOURCE_TYPE = "kb"
CAPABILITY_CREATE = "kb.create"


def all_kbs(db: Session) -> list[tuple[str, str, bool]]:
    """全部知识库 [(编号, 名称, 是否公开)]，服务启动时与认证服务全量对账。"""
    return [
        tuple(row)
        for row in db.execute(select(KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.is_public))
    ]  # type: ignore[misc]


def sync_kb(kb: KnowledgeBase) -> None:
    """知识库新建、改名、改公开后调用，立即登记到认证服务。"""
    authclient.put_resource(RESOURCE_TYPE, kb.id, kb.name, kb.is_public)
