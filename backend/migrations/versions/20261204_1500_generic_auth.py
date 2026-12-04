"""认证模块通用化：授权、密钥范围、账号能力不再依赖知识库的表

- kb_grant -> resource_grant（资源类型 kb）
- api_key_kb -> api_key_scope（资源类型 kb），api_key.kb_restricted -> scope_restricted
- account.can_create_kb -> account_capability（能力 kb.create，默认允许，只记录被取消的账号）

版本：3c5e0a7d9b21
上一版本：d1df2d8846a6
创建时间：2026-12-04 15:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "3c5e0a7d9b21"
down_revision = "d1df2d8846a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
        sa.Column("subject_type", sa.String(length=16), nullable=False, comment="授权对象类型：group 分组，account 账号"),
        sa.Column("subject_id", sa.String(length=32), nullable=False, comment="分组或账号的主键"),
        sa.Column("level", sa.String(length=16), nullable=False, comment="权限档位：read 只读，edit 编辑，manage 管理"),
        sa.Column("granted_by", sa.String(length=32), nullable=False, comment="授权人账号"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="创建时间"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="最后修改时间"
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
    op.create_index("ix_resource_grant_subject", "resource_grant", ["subject_type", "subject_id"], unique=False)
    op.execute(
        "INSERT INTO resource_grant (id, resource_type, resource_id, subject_type, subject_id, level, granted_by,"
        " created_at, updated_at)"
        " SELECT id, 'kb', kb_id, subject_type, subject_id, level, granted_by, created_at, updated_at FROM kb_grant"
    )
    op.drop_index("ix_kb_grant_subject", table_name="kb_grant")
    op.drop_table("kb_grant")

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
    op.create_index("ix_api_key_scope_resource", "api_key_scope", ["resource_type", "resource_id"], unique=False)
    op.execute("INSERT INTO api_key_scope (key_id, resource_type, resource_id) SELECT key_id, 'kb', kb_id FROM api_key_kb")
    op.drop_index("ix_api_key_kb_kb_id", table_name="api_key_kb")
    op.drop_table("api_key_kb")
    op.alter_column(
        "api_key",
        "kb_restricted",
        new_column_name="scope_restricted",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        existing_server_default=sa.text("false"),
        comment="是否限定了范围：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_scope 中列出的资源",
        existing_comment="是否限定了知识库：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_kb 中列出的知识库",
    )

    op.create_table(
        "account_capability",
        sa.Column("account_id", sa.String(length=32), nullable=False, comment="账号"),
        sa.Column("capability", sa.String(length=64), nullable=False, comment="能力代码，如 kb.create 创建知识库"),
        sa.Column("allowed", sa.Boolean(), nullable=False, comment="是否允许"),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_account_capability_account_id_account"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("account_id", "capability", name=op.f("pk_account_capability")),
        comment="账号能力：管理员对某个账号单独设置的能力开关；没有记录时取模块声明的默认值",
    )
    # 默认允许建库，只需要记下被取消的个人账号；服务账号本来就没有能力，不用记
    op.execute(
        "INSERT INTO account_capability (account_id, capability, allowed)"
        " SELECT id, 'kb.create', false FROM account WHERE can_create_kb = false AND account_type = 'person'"
    )
    op.drop_column("account", "can_create_kb")


def downgrade() -> None:
    op.add_column(
        "account",
        sa.Column(
            "can_create_kb",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
            comment="是否允许创建知识库；个人账号默认允许，管理员可以取消",
        ),
    )
    op.execute(
        "UPDATE account SET can_create_kb = false WHERE account_type <> 'person' OR id IN"
        " (SELECT account_id FROM account_capability WHERE capability = 'kb.create' AND allowed = false)"
    )
    op.drop_table("account_capability")

    op.alter_column(
        "api_key",
        "scope_restricted",
        new_column_name="kb_restricted",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        existing_server_default=sa.text("false"),
        comment="是否限定了知识库：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_kb 中列出的知识库",
        existing_comment="是否限定了范围：false 表示等同所属账号的全部权限；true 表示只能访问 api_key_scope 中列出的资源",
    )
    op.create_table(
        "api_key_kb",
        sa.Column("key_id", sa.String(length=32), nullable=False, comment="密钥"),
        sa.Column("kb_id", sa.String(length=32), nullable=False, comment="知识库"),
        sa.ForeignKeyConstraint(
            ["kb_id"], ["knowledge_base.id"], name=op.f("fk_api_key_kb_kb_id_knowledge_base"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["key_id"], ["api_key.id"], name=op.f("fk_api_key_kb_key_id_api_key"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("key_id", "kb_id", name=op.f("pk_api_key_kb")),
        comment="密钥限定的知识库：限定了范围的密钥只能访问这里列出的知识库（还要所属账号本身有权限）",
    )
    op.create_index("ix_api_key_kb_kb_id", "api_key_kb", ["kb_id"], unique=False)
    op.execute(
        "INSERT INTO api_key_kb (key_id, kb_id) SELECT s.key_id, s.resource_id FROM api_key_scope s"
        " JOIN knowledge_base k ON k.id = s.resource_id WHERE s.resource_type = 'kb'"
    )
    op.drop_index("ix_api_key_scope_resource", table_name="api_key_scope")
    op.drop_table("api_key_scope")

    op.create_table(
        "kb_grant",
        sa.Column("id", sa.String(length=32), nullable=False, comment="主键"),
        sa.Column("kb_id", sa.String(length=32), nullable=False, comment="知识库"),
        sa.Column("subject_type", sa.String(length=16), nullable=False, comment="授权对象类型：group 分组，account 账号"),
        sa.Column("subject_id", sa.String(length=32), nullable=False, comment="分组或账号的主键"),
        sa.Column("level", sa.String(length=16), nullable=False, comment="权限档位：read 只读，edit 编辑，manage 管理"),
        sa.Column("granted_by", sa.String(length=32), nullable=False, comment="授权人账号"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="创建时间"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="最后修改时间"
        ),
        sa.ForeignKeyConstraint(
            ["kb_id"], ["knowledge_base.id"], name=op.f("fk_kb_grant_kb_id_knowledge_base"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_grant")),
        sa.UniqueConstraint("kb_id", "subject_type", "subject_id", name=op.f("uq_kb_grant_kb_id_subject_type_subject_id")),
        comment="知识库授权：在某个知识库上授给分组或账号一个权限档位",
    )
    op.create_index("ix_kb_grant_subject", "kb_grant", ["subject_type", "subject_id"], unique=False)
    op.execute(
        "INSERT INTO kb_grant (id, kb_id, subject_type, subject_id, level, granted_by, created_at, updated_at)"
        " SELECT g.id, g.resource_id, g.subject_type, g.subject_id, g.level, g.granted_by, g.created_at, g.updated_at"
        " FROM resource_grant g JOIN knowledge_base k ON k.id = g.resource_id WHERE g.resource_type = 'kb'"
    )
    op.drop_index("ix_resource_grant_subject", table_name="resource_grant")
    op.drop_table("resource_grant")
