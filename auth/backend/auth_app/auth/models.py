"""认证服务的数据表：账号、账号能力、分组、密钥及其范围、资源授权，以及业务服务登记的模块和资源。

这里不引用任何业务服务的表。资源用（资源类型，资源编号）表示，例如（kb，知识库编号）；
业务服务把自己的资源登记到 auth_resource，认证服务据此判定权限（设计文档 20.4 节）。
"""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from auth_app.common.db import NOT_DELETED, Base, SoftDeleteMixin, TimestampMixin, new_id

ACCOUNT_PERSON = "person"
ACCOUNT_SERVICE = "service"
STATUS_ACTIVE = "active"
STATUS_DISABLED = "disabled"

SUBJECT_GROUP = "group"
SUBJECT_ACCOUNT = "account"

LEVEL_READ = "read"
LEVEL_EDIT = "edit"
LEVEL_MANAGE = "manage"
# 档位从低到高，高档包含低档
LEVEL_RANK = {LEVEL_READ: 1, LEVEL_EDIT: 2, LEVEL_MANAGE: 3}


class Account(Base, TimestampMixin):
    __tablename__ = "account"
    __table_args__ = {"comment": "账号：个人账号可登录管理界面，服务账号只有密钥、供应用调用"}

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    username: Mapped[str] = mapped_column(
        String(64), unique=True, comment="登录名，建议使用工号；服务账号为应用标识"
    )
    display_name: Mapped[str] = mapped_column(String(64), comment="显示名称")
    account_type: Mapped[str] = mapped_column(
        String(16), comment="账号类型：person 个人账号，service 服务账号"
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), comment="密码哈希；服务账号为空")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否平台管理员")
    status: Mapped[str] = mapped_column(
        String(16), default=STATUS_ACTIVE, comment="状态：active 正常，disabled 停用"
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="下次登录是否必须修改密码"
    )
    token_valid_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="已不再使用：登录会话改存 Redis，由删除会话让凭证失效（设计文档 24.5 节）"
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="最近一次登录时间"
    )


class ApiKey(Base, TimestampMixin):
    __tablename__ = "api_key"
    __table_args__ = {"comment": "密钥：属于某个账号，代表该账号本人调用接口"}

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    account_id: Mapped[str] = mapped_column(ForeignKey("account.id"), index=True, comment="所属账号")
    name: Mapped[str] = mapped_column(String(64), comment="密钥名称，由创建者填写，用于区分用途")
    key_prefix: Mapped[str] = mapped_column(
        String(12), comment="密钥前 12 位，用于在界面上辨认，不能用于鉴权"
    )
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, comment="完整密钥的 SHA-256，鉴权时比对")
    key_encrypted: Mapped[str | None] = mapped_column(
        Text,
        comment="完整密钥用平台密钥加密后的密文，用于在列表里复制；2026-12-09 之前创建的密钥为空，不能复制",
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="过期时间，空表示不过期"
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="删除时间（逻辑删除）：非空表示已删除，不能再调用，也不在列表里显示"
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="最近一次使用时间，精确到分钟级"
    )
    scope_restricted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        comment="是否限定了范围：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_scope 中列出的资源",
    )
    rate_limit_per_minute: Mapped[int | None] = mapped_column(
        Integer, comment="每分钟最多调用次数，空表示不限"
    )
    created_by: Mapped[str] = mapped_column(String(32), comment="创建者账号")


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间"
    )


class ApiKeyScope(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "api_key_scope"
    __table_args__ = (
        Index("ix_api_key_scope_resource", "resource_type", "resource_id"),
        Index("ix_api_key_scope_key_id", "key_id"),
        Index(
            "uq_api_key_scope_active",
            "key_id",
            "resource_type",
            "resource_id",
            unique=True,
            postgresql_where=NOT_DELETED,
        ),
        {"comment": "密钥限定的资源：限定了范围的密钥只能访问这里列出的资源（还要所属账号本身有权限）"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    key_id: Mapped[str] = mapped_column(ForeignKey("api_key.id", ondelete="CASCADE"), comment="密钥")
    resource_type: Mapped[str] = mapped_column(String(32), comment="资源类型，如 kb 知识库")
    resource_id: Mapped[str] = mapped_column(String(32), comment="资源编号")


class AccountCapability(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "account_capability"
    __table_args__ = (
        Index("ix_account_capability_account_id", "account_id"),
        Index(
            "uq_account_capability_active",
            "account_id",
            "capability",
            unique=True,
            postgresql_where=NOT_DELETED,
        ),
        {"comment": "账号能力：管理员对某个账号单独设置的能力开关；没有记录时取模块声明的默认值"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    account_id: Mapped[str] = mapped_column(ForeignKey("account.id", ondelete="CASCADE"), comment="账号")
    capability: Mapped[str] = mapped_column(String(64), comment="能力代码，如 kb.create 创建知识库")
    allowed: Mapped[bool] = mapped_column(Boolean, comment="是否允许")


class UserGroup(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "user_group"
    __table_args__ = (
        Index("uq_user_group_name_active", "name", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "分组：一批账号的集合，只用于批量授权，本身不带角色"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(64), comment="分组名称；只在未删除的分组中唯一")
    description: Mapped[str] = mapped_column(Text, default="", comment="分组说明")


class GroupMember(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "group_member"
    __table_args__ = (
        Index("ix_group_member_account_id", "account_id"),
        Index("uq_group_member_active", "group_id", "account_id", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "分组成员：账号属于分组"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    group_id: Mapped[str] = mapped_column(ForeignKey("user_group.id", ondelete="CASCADE"), comment="分组")
    account_id: Mapped[str] = mapped_column(ForeignKey("account.id"), comment="账号")


class ResourceGrant(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "resource_grant"
    __table_args__ = (
        Index(
            "uq_resource_grant_active",
            "resource_type",
            "resource_id",
            "subject_type",
            "subject_id",
            unique=True,
            postgresql_where=NOT_DELETED,
        ),
        Index("ix_resource_grant_subject", "subject_type", "subject_id"),
        {"comment": "资源授权：在某个资源（如知识库）上授给分组或账号一个权限档位"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    resource_type: Mapped[str] = mapped_column(String(32), comment="资源类型，如 kb 知识库")
    resource_id: Mapped[str] = mapped_column(String(32), comment="资源编号；资源删除时对应授权一并标记删除")
    subject_type: Mapped[str] = mapped_column(String(16), comment="授权对象类型：group 分组，account 账号")
    subject_id: Mapped[str] = mapped_column(String(32), comment="分组或账号的主键")
    level: Mapped[str] = mapped_column(String(16), comment="权限档位：read 只读，edit 编辑，manage 管理")
    granted_by: Mapped[str] = mapped_column(String(32), comment="授权人账号")


class AuthModule(Base, TimestampMixin):
    __tablename__ = "auth_module"
    __table_args__ = {
        "comment": "业务服务登记的模块：服务启动时登记标题、声明的能力和资源类型（设计文档 20.4 节）"
    }

    name: Mapped[str] = mapped_column(String(32), primary_key=True, comment="模块名，如 kb")
    title: Mapped[str] = mapped_column(String(64), comment="模块标题，如 知识库")
    capabilities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        comment="声明的账号能力：[{code 能力代码, label 名称, default_for_person 个人账号默认值}]",
    )
    resource_types: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, comment="声明的资源类型：[{type 类型代码, label 名称}]"
    )


class AuthResource(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "auth_resource"
    __table_args__ = {
        "comment": "业务服务登记的资源（如知识库）：认证服务据此判定权限、显示名称（设计文档 20.4 节）"
    }

    resource_type: Mapped[str] = mapped_column(String(32), primary_key=True, comment="资源类型，如 kb 知识库")
    resource_id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="资源编号，由业务服务生成")
    name: Mapped[str] = mapped_column(String(128), comment="资源名称，用于授权、密钥范围等界面显示")
    is_public: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否公开：公开的资源所有账号可读"
    )
