"""认证服务的基线：账号、分组、密钥、授权、能力、模块与资源登记、操作日志。

由拆分服务之前的 15 个迁移合并而成（设计文档 24.2 节第 2 条）。

版本：auth0001
上一版本：
创建时间：2026-12-10 19:00:52.281599
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "auth0001"
down_revision = None
branch_labels = None
depends_on = None

# 拆分服务之前，各服务共用一套迁移，版本记在 alembic_version 表里，最后一版是 e6b1c4d8f027（20261209_1000）。
LEGACY_TABLE = "alembic_version"
LEGACY_HEAD = "e6b1c4d8f027"


def _tables_already_exist(marker_table: str) -> bool:
    """旧库升级过来时表已经存在：不再建表，只登记版本。旧库没有升到最后一版时报错。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(marker_table):
        return False
    if inspector.has_table(LEGACY_TABLE):
        current = bind.execute(sa.text(f"select version_num from {LEGACY_TABLE}")).scalar()
        if current != LEGACY_HEAD:
            raise RuntimeError(
                f"数据库是拆分服务之前的旧版本（{current}），请先用旧版本的代码执行 alembic upgrade head "
                f"升到 {LEGACY_HEAD}，再升级到本版本"
            )
    return True


def upgrade() -> None:
    if _tables_already_exist("account"):
        return
    op.create_table(
        "account",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column(
            "username",
            sa.String(length=64),
            nullable=False,
            comment="登录名，建议使用工号；服务账号为应用标识",
        ),
        sa.Column("display_name", sa.String(length=64), nullable=False, comment="显示名称"),
        sa.Column(
            "account_type",
            sa.String(length=16),
            nullable=False,
            comment="账号类型：person 个人账号，service 服务账号",
        ),
        sa.Column("password_hash", sa.String(length=255), nullable=True, comment="密码哈希；服务账号为空"),
        sa.Column("is_admin", sa.Boolean(), nullable=False, comment="是否平台管理员"),
        sa.Column("status", sa.String(length=16), nullable=False, comment="状态：active 正常，disabled 停用"),
        sa.Column("must_change_password", sa.Boolean(), nullable=False, comment="下次登录是否必须修改密码"),
        sa.Column(
            "token_valid_after",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="此时间之前签发的登录凭证一律失效；修改或重置密码时更新",
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True, comment="最近一次登录时间"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account")),
        sa.UniqueConstraint("username", name=op.f("uq_account_username")),
        comment="账号：个人账号可登录管理界面，服务账号只有密钥、供应用调用",
    )
    op.create_table(
        "auth_module",
        sa.Column("name", sa.String(length=32), nullable=False, comment="模块名，如 kb"),
        sa.Column("title", sa.String(length=64), nullable=False, comment="模块标题，如 知识库"),
        sa.Column(
            "capabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="声明的账号能力：[{code 能力代码, label 名称, default_for_person 个人账号默认值}]",
        ),
        sa.Column(
            "resource_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="声明的资源类型：[{type 类型代码, label 名称}]",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_auth_module")),
        comment="业务服务登记的模块：服务启动时登记标题、声明的能力和资源类型（设计文档 20.4 节）",
    )
    op.create_table(
        "auth_resource",
        sa.Column("resource_type", sa.String(length=32), nullable=False, comment="资源类型，如 kb 知识库"),
        sa.Column("resource_id", sa.String(length=32), nullable=False, comment="资源编号，由业务服务生成"),
        sa.Column(
            "name", sa.String(length=128), nullable=False, comment="资源名称，用于授权、密钥范围等界面显示"
        ),
        sa.Column("is_public", sa.Boolean(), nullable=False, comment="是否公开：公开的资源所有账号可读"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("resource_type", "resource_id", name=op.f("pk_auth_resource")),
        comment="业务服务登记的资源（如知识库）：认证服务据此判定权限、显示名称（设计文档 20.4 节）",
    )
    op.create_table(
        "operation_log",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="操作时间",
        ),
        sa.Column(
            "account_id", sa.String(length=32), nullable=True, comment="操作者账号；系统自动执行时为空"
        ),
        sa.Column(
            "action", sa.String(length=64), nullable=False, comment="操作类型，如 account.create、kb.grant"
        ),
        sa.Column("kb_id", sa.String(length=32), nullable=True, comment="涉及的知识库，没有则为空"),
        sa.Column(
            "target_type",
            sa.String(length=32),
            nullable=False,
            comment="操作对象的类型，如 account、group、api_key",
        ),
        sa.Column("target_id", sa.String(length=32), nullable=False, comment="操作对象的主键"),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="操作的关键内容；不记录密码和密钥",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operation_log")),
        comment="操作日志：谁在何时对哪个对象做了什么",
    )
    op.create_index("ix_operation_log_created_at", "operation_log", ["created_at"], unique=False)
    op.create_index("ix_operation_log_kb_id", "operation_log", ["kb_id"], unique=False)
    op.create_table(
        "resource_grant",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("resource_type", sa.String(length=32), nullable=False, comment="资源类型，如 kb 知识库"),
        sa.Column(
            "resource_id",
            sa.String(length=32),
            nullable=False,
            comment="资源编号；资源删除时由所属模块清掉对应授权",
        ),
        sa.Column(
            "subject_type",
            sa.String(length=16),
            nullable=False,
            comment="授权对象类型：group 分组，account 账号",
        ),
        sa.Column("subject_id", sa.String(length=32), nullable=False, comment="分组或账号的主键"),
        sa.Column(
            "level",
            sa.String(length=16),
            nullable=False,
            comment="权限档位：read 只读，edit 编辑，manage 管理",
        ),
        sa.Column("granted_by", sa.String(length=32), nullable=False, comment="授权人账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resource_grant")),
        sa.UniqueConstraint(
            "resource_type",
            "resource_id",
            "subject_type",
            "subject_id",
            name=op.f("uq_resource_grant_resource_type_resource_id_subject_type_subject_id"),
        ),
        comment="资源授权：在某个资源（如知识库）上授给分组或账号一个权限档位",
    )
    op.create_index(
        "ix_resource_grant_subject", "resource_grant", ["subject_type", "subject_id"], unique=False
    )
    op.create_table(
        "user_group",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("name", sa.String(length=64), nullable=False, comment="分组名称"),
        sa.Column("description", sa.Text(), nullable=False, comment="分组说明"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_group")),
        sa.UniqueConstraint("name", name=op.f("uq_user_group_name")),
        comment="分组：一批账号的集合，只用于批量授权，本身不带角色",
    )
    op.create_table(
        "account_capability",
        sa.Column("account_id", sa.String(length=32), nullable=False, comment="账号"),
        sa.Column(
            "capability", sa.String(length=64), nullable=False, comment="能力代码，如 kb.create 创建知识库"
        ),
        sa.Column("allowed", sa.Boolean(), nullable=False, comment="是否允许"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["account.id"],
            name=op.f("fk_account_capability_account_id_account"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "capability", name=op.f("pk_account_capability")),
        comment="账号能力：管理员对某个账号单独设置的能力开关；没有记录时取模块声明的默认值",
    )
    op.create_table(
        "api_key",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("account_id", sa.String(length=32), nullable=False, comment="所属账号"),
        sa.Column(
            "name", sa.String(length=64), nullable=False, comment="密钥名称，由创建者填写，用于区分用途"
        ),
        sa.Column(
            "key_prefix",
            sa.String(length=12),
            nullable=False,
            comment="密钥前 12 位，用于在界面上辨认，不能用于鉴权",
        ),
        sa.Column("key_hash", sa.String(length=64), nullable=False, comment="完整密钥的 SHA-256，鉴权时比对"),
        sa.Column(
            "key_encrypted",
            sa.Text(),
            nullable=True,
            comment="完整密钥用平台密钥加密后的密文，用于在列表里复制；2026-12-09 之前创建的密钥为空，不能复制",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True, comment="过期时间，空表示不过期"),
        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="删除时间（逻辑删除）：非空表示已删除，不能再调用，也不在列表里显示",
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="最近一次使用时间，精确到分钟级",
        ),
        sa.Column(
            "scope_restricted",
            sa.Boolean(),
            server_default="false",
            nullable=False,
            comment="是否限定了范围：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_scope 中列出的资源",
        ),
        sa.Column(
            "rate_limit_per_minute", sa.Integer(), nullable=True, comment="每分钟最多调用次数，空表示不限"
        ),
        sa.Column("created_by", sa.String(length=32), nullable=False, comment="创建者账号"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="最后修改时间",
        ),
        sa.ForeignKeyConstraint(["account_id"], ["account.id"], name=op.f("fk_api_key_account_id_account")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_key")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_key_key_hash")),
        comment="密钥：属于某个账号，代表该账号本人调用接口",
    )
    op.create_index(op.f("ix_api_key_account_id"), "api_key", ["account_id"], unique=False)
    op.create_table(
        "group_member",
        sa.Column("group_id", sa.String(length=32), nullable=False, comment="分组"),
        sa.Column("account_id", sa.String(length=32), nullable=False, comment="账号"),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_group_member_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["user_group.id"],
            name=op.f("fk_group_member_group_id_user_group"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "account_id", name=op.f("pk_group_member")),
        comment="分组成员：账号属于分组",
    )
    op.create_index("ix_group_member_account_id", "group_member", ["account_id"], unique=False)
    op.create_table(
        "api_key_scope",
        sa.Column("key_id", sa.String(length=32), nullable=False, comment="密钥"),
        sa.Column("resource_type", sa.String(length=32), nullable=False, comment="资源类型，如 kb 知识库"),
        sa.Column("resource_id", sa.String(length=32), nullable=False, comment="资源编号"),
        sa.ForeignKeyConstraint(
            ["key_id"], ["api_key.id"], name=op.f("fk_api_key_scope_key_id_api_key"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("key_id", "resource_type", "resource_id", name=op.f("pk_api_key_scope")),
        comment="密钥限定的资源：限定了范围的密钥只能访问这里列出的资源（还要所属账号本身有权限）",
    )
    op.create_index(
        "ix_api_key_scope_resource", "api_key_scope", ["resource_type", "resource_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_api_key_scope_resource", table_name="api_key_scope")
    op.drop_table("api_key_scope")
    op.drop_index("ix_group_member_account_id", table_name="group_member")
    op.drop_table("group_member")
    op.drop_index(op.f("ix_api_key_account_id"), table_name="api_key")
    op.drop_table("api_key")
    op.drop_table("account_capability")
    op.drop_table("user_group")
    op.drop_index("ix_resource_grant_subject", table_name="resource_grant")
    op.drop_table("resource_grant")
    op.drop_index("ix_operation_log_kb_id", table_name="operation_log")
    op.drop_index("ix_operation_log_created_at", table_name="operation_log")
    op.drop_table("operation_log")
    op.drop_table("auth_resource")
    op.drop_table("auth_module")
    op.drop_table("account")
