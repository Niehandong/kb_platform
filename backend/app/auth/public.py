"""认证模块对其他模块公开的全部内容。其他模块只从这里导入，不直接导入认证模块的其他文件。

- 身份：CurrentAccount（登录的人）、AdminAccount（平台管理员）、Caller（用密钥调用的一方）
- 权限：levels / require_level 判断账号在某个资源上的档位；Caller.levels 判断密钥的档位
- 授权记录：granted_levels 给模块实现自己的权限规则用；put_grant / remove_grant / list_grants 管理授权
- 能力：require_capability 判断账号能不能做某类事（例如创建知识库）
- 资源删除时调用 forget_resource
- 显示：key_names 查密钥名称
"""

from app.auth.access import LEVEL_NAMES, has_level, levels, require_level, resource_names
from app.auth.capabilities import has_capability, require_capability
from app.auth.deps import AdminAccount, Caller, CurrentAccount, Db, KeyCaller
from app.auth.grants import (
    forget_resource,
    get_grant,
    granted_levels,
    higher,
    list_grants,
    put_grant,
    remove_grant,
    subject_names,
)
from app.auth.keys import key_names
from app.auth.models import (
    LEVEL_EDIT,
    LEVEL_MANAGE,
    LEVEL_RANK,
    LEVEL_READ,
    SUBJECT_ACCOUNT,
    SUBJECT_GROUP,
    Account,
    ResourceGrant,
)

__all__ = [
    "LEVEL_EDIT",
    "LEVEL_MANAGE",
    "LEVEL_NAMES",
    "LEVEL_RANK",
    "LEVEL_READ",
    "SUBJECT_ACCOUNT",
    "SUBJECT_GROUP",
    "Account",
    "AdminAccount",
    "Caller",
    "CurrentAccount",
    "Db",
    "KeyCaller",
    "ResourceGrant",
    "forget_resource",
    "get_grant",
    "granted_levels",
    "has_capability",
    "has_level",
    "higher",
    "key_names",
    "levels",
    "list_grants",
    "put_grant",
    "remove_grant",
    "require_capability",
    "require_level",
    "resource_names",
    "subject_names",
]
