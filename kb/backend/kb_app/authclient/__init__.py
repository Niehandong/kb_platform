"""业务服务（知识库等）使用认证服务的唯一入口（设计文档 20.7 节）。业务代码只从这里导入，不导入 auth_app.auth。

名称与拆分前的 auth_app.auth.public 保持一致：
- 身份：CurrentAccount（登录的人）、AdminAccount（平台管理员）、Caller（用密钥调用的一方）。
  账号是认证服务返回的账号信息（Account），不是数据库对象。
- 权限：levels / require_level / has_level；Caller.levels 已处理密钥的限定范围。
- 能力：require_capability。
- 授权：list_grants / put_grant / remove_grant。
- 资源：put_resource / forget_resource / sync_resources；模块：register_module。
- 显示：account_names / key_names。
"""

from kb_app.authclient.api import (
    LEVEL_EDIT,
    LEVEL_MANAGE,
    LEVEL_NAMES,
    LEVEL_RANK,
    LEVEL_READ,
    SUBJECT_ACCOUNT,
    SUBJECT_GROUP,
    Account,
    AdminAccount,
    Caller,
    CurrentAccount,
    Db,
    Grant,
    KeyCaller,
    account_names,
    forget_resource,
    has_capability,
    has_level,
    key_names,
    levels,
    list_grants,
    put_grant,
    put_resource,
    register_module,
    remove_grant,
    require_capability,
    require_level,
    sync_resources,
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
    "Grant",
    "KeyCaller",
    "account_names",
    "forget_resource",
    "has_capability",
    "has_level",
    "key_names",
    "levels",
    "list_grants",
    "put_grant",
    "put_resource",
    "register_module",
    "remove_grant",
    "require_capability",
    "require_level",
    "sync_resources",
]
