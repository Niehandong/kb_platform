"""逻辑删除（设计文档 24.3 节）：分组、分组成员、授权、密钥范围、账号能力、资源登记加删除时间。

- 原来以组合主键区分的关系表（分组成员、密钥范围、账号能力）改为单独的主键，
  组合唯一改为「只对未删除的记录唯一」的部分唯一索引，同样的关系删除后可以再次建立。
- 分组名称、授权的唯一要求同样改为只对未删除的记录生效。

版本：auth0002
上一版本：auth0001
"""

import sqlalchemy as sa
from alembic import op

revision = "auth0002"
down_revision = "auth0001"
branch_labels = None
depends_on = None

DELETED_COMMENT = "删除时间；空表示未删除"
NOT_DELETED = sa.text("deleted_at IS NULL")
# 关系表：表名、原组合主键的字段、新的部分唯一索引名
RELATIONS = (
    ("group_member", ("group_id", "account_id"), "uq_group_member_active"),
    ("api_key_scope", ("key_id", "resource_type", "resource_id"), "uq_api_key_scope_active"),
    ("account_capability", ("account_id", "capability"), "uq_account_capability_active"),
)


def _add_deleted_at(table: str) -> None:
    op.add_column(
        table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True, comment=DELETED_COMMENT)
    )


def upgrade() -> None:
    for table, columns, unique_name in RELATIONS:
        op.add_column(table, sa.Column("id", sa.String(length=32), nullable=True, comment="主键"))
        op.execute(f"UPDATE {table} SET id = replace(gen_random_uuid()::text, '-', '')")
        op.alter_column(
            table, "id", nullable=False, existing_type=sa.String(length=32), existing_comment="主键"
        )
        op.add_column(
            table,
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
                comment="创建时间",
            ),
        )
        _add_deleted_at(table)
        op.drop_constraint(f"pk_{table}", table, type_="primary")
        op.create_primary_key(f"pk_{table}", table, ["id"])
        op.create_index(unique_name, table, list(columns), unique=True, postgresql_where=NOT_DELETED)
    op.create_index("ix_api_key_scope_key_id", "api_key_scope", ["key_id"])
    op.create_index("ix_account_capability_account_id", "account_capability", ["account_id"])
    # 分组成员的组合主键原本兼作 group_id 的索引；单独的 account_id 索引一直都有

    _add_deleted_at("user_group")
    op.drop_constraint("uq_user_group_name", "user_group", type_="unique")
    op.create_index(
        "uq_user_group_name_active", "user_group", ["name"], unique=True, postgresql_where=NOT_DELETED
    )
    op.alter_column(
        "user_group",
        "name",
        existing_type=sa.String(length=64),
        comment="分组名称；只在未删除的分组中唯一",
        existing_comment="分组名称",
    )

    _add_deleted_at("resource_grant")
    op.drop_constraint(
        "uq_resource_grant_resource_type_resource_id_subject_typ_f24d", "resource_grant", type_="unique"
    )
    op.create_index(
        "uq_resource_grant_active",
        "resource_grant",
        ["resource_type", "resource_id", "subject_type", "subject_id"],
        unique=True,
        postgresql_where=NOT_DELETED,
    )
    op.alter_column(
        "resource_grant",
        "resource_id",
        existing_type=sa.String(length=32),
        comment="资源编号；资源删除时对应授权一并标记删除",
        existing_comment="资源编号；资源删除时由所属模块清掉对应授权",
    )

    _add_deleted_at("auth_resource")


def downgrade() -> None:
    # 降级时已标记删除的记录直接移除，恢复原来的物理删除语义
    op.drop_column("auth_resource", "deleted_at")

    op.execute("DELETE FROM resource_grant WHERE deleted_at IS NOT NULL")
    op.drop_index("uq_resource_grant_active", table_name="resource_grant")
    op.create_unique_constraint(
        "uq_resource_grant_resource_type_resource_id_subject_typ_f24d",
        "resource_grant",
        ["resource_type", "resource_id", "subject_type", "subject_id"],
    )
    op.drop_column("resource_grant", "deleted_at")
    op.alter_column(
        "resource_grant",
        "resource_id",
        existing_type=sa.String(length=32),
        comment="资源编号；资源删除时由所属模块清掉对应授权",
        existing_comment="资源编号；资源删除时对应授权一并标记删除",
    )

    op.execute("DELETE FROM group_member WHERE deleted_at IS NOT NULL")
    op.execute(
        "DELETE FROM group_member WHERE group_id IN (SELECT id FROM user_group WHERE deleted_at IS NOT NULL)"
    )
    op.execute("DELETE FROM user_group WHERE deleted_at IS NOT NULL")
    op.drop_index("uq_user_group_name_active", table_name="user_group")
    op.create_unique_constraint("uq_user_group_name", "user_group", ["name"])
    op.drop_column("user_group", "deleted_at")
    op.alter_column(
        "user_group",
        "name",
        existing_type=sa.String(length=64),
        comment="分组名称",
        existing_comment="分组名称；只在未删除的分组中唯一",
    )

    op.drop_index("ix_account_capability_account_id", table_name="account_capability")
    op.drop_index("ix_api_key_scope_key_id", table_name="api_key_scope")
    for table, columns, unique_name in RELATIONS:
        op.execute(f"DELETE FROM {table} WHERE deleted_at IS NOT NULL")
        op.drop_index(unique_name, table_name=table)
        op.drop_constraint(f"pk_{table}", table, type_="primary")
        op.create_primary_key(f"pk_{table}", table, list(columns))
        op.drop_column(table, "deleted_at")
        op.drop_column(table, "created_at")
        op.drop_column(table, "id")
