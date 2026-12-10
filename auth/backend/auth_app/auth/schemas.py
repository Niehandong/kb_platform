"""账号、密钥、分组接口的请求与响应结构。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

USERNAME_PATTERN = r"^[A-Za-z0-9_.@-]{2,64}$"


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    account_type: str
    is_admin: bool
    capabilities: dict[str, bool] = Field(
        default_factory=dict, description='账号能力，如 {"kb.create": true}；能力由已启用的模块声明'
    )
    status: str
    must_change_password: bool
    last_login_at: datetime | None
    created_at: datetime


class AccountBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    account_type: str


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginOut(BaseModel):
    token: str
    expires_at: datetime
    account: AccountOut


class ChangePasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class AccountCreateIn(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN, description="登录名，2 到 64 位字母、数字或 _ . @ -")
    display_name: str = Field(min_length=1, max_length=64)
    account_type: Literal["person", "service"] = "person"
    password: str | None = Field(
        default=None, min_length=1, max_length=128, description="个人账号的初始密码；不填则自动生成"
    )
    is_admin: bool = False
    capabilities: dict[str, bool] | None = Field(
        default=None,
        description='个人账号的能力开关，如 {"kb.create": false}；不填取各能力的默认值，服务账号不适用',
    )


class AccountCreateOut(BaseModel):
    account: AccountOut
    initial_password: str | None = Field(description="初始密码，只在此处返回一次；服务账号为空")


class AccountUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    is_admin: bool | None = None
    capabilities: dict[str, bool] | None = Field(default=None, description="只修改给出的能力")
    status: Literal["active", "disabled"] | None = None


class ResetPasswordOut(BaseModel):
    new_password: str = Field(description="新密码，只在此处返回一次")


class AccountPage(BaseModel):
    total: int
    items: list[AccountOut]


class ImportedAccount(BaseModel):
    row: int
    username: str
    display_name: str
    initial_password: str


class ImportFailure(BaseModel):
    row: int
    username: str
    reason: str


class ImportOut(BaseModel):
    created: list[ImportedAccount]
    failed: list[ImportFailure]


MAX_RATE_LIMIT = 100000


class KeyCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    expires_at: datetime | None = Field(default=None, description="过期时间，不填表示不过期")
    scopes: dict[str, list[str]] | None = Field(
        default=None,
        description='限定这把密钥能访问的资源，按资源类型分组，如 {"kb": ["知识库编号"]}；'
        "不填表示不限定，等同所属账号的全部权限。限定后，未列出的资源类型一律不能访问",
    )
    rate_limit_per_minute: int | None = Field(
        default=None, ge=1, le=MAX_RATE_LIMIT, description="每分钟最多调用次数，不填表示不限"
    )


class KeyUpdateIn(BaseModel):
    """只修改请求里出现的字段。scopes、rate_limit_per_minute、expires_at 传 null 表示取消该项限制。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    expires_at: datetime | None = None
    scopes: dict[str, list[str]] | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=MAX_RATE_LIMIT)


class ResourceBrief(BaseModel):
    id: str
    name: str


class KeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    key_prefix: str
    copyable: bool = Field(default=False, description="能否取回完整密钥复制；2026-12-09 之前创建的密钥不能")
    expires_at: datetime | None
    revoked_at: datetime | None = Field(description="删除时间；列表只返回未删除的密钥，这里总是空")
    last_used_at: datetime | None
    scopes: dict[str, list[ResourceBrief]] | None = Field(
        default=None, description="限定的资源，按资源类型分组；为空表示不限定，等同所属账号的全部权限"
    )
    rate_limit_per_minute: int | None = None
    created_at: datetime


class KeySecretOut(BaseModel):
    key: str = Field(description="完整密钥")


class KeyCreateOut(BaseModel):
    key: str = Field(description="密钥明文，只在此处返回一次，请立即保存")
    info: KeyOut


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)


class GroupUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)


class GroupOut(BaseModel):
    id: str
    name: str
    description: str
    member_count: int
    created_at: datetime


class GroupBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str


class MembersIn(BaseModel):
    account_ids: list[str] = Field(min_length=1, max_length=500)


class DirectoryOut(BaseModel):
    accounts: list[AccountBrief]
    groups: list[GroupBrief]
