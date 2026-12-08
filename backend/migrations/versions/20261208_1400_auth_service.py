"""拆分为认证服务和知识库服务（设计文档第 20 章）

- 新增 auth_module：业务服务登记的模块（标题、声明的能力和资源类型）
- 新增 auth_resource：业务服务登记的资源，认证服务据此判定权限；把现有知识库登记进来

版本：c7a3f1e9d250
上一版本：b5d2e8c4a913
创建时间：2026-12-08 14:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c7a3f1e9d250"
down_revision = "b5d2e8c4a913"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_module",
        sa.Column("name", sa.String(32), primary_key=True, comment="模块名，如 kb"),
        sa.Column("title", sa.String(64), nullable=False, comment="模块标题，如 知识库"),
        sa.Column(
            "capabilities",
            postgresql.JSONB(),
            nullable=False,
            comment="声明的账号能力：[{code 能力代码, label 名称, default_for_person 个人账号默认值}]",
        ),
        sa.Column(
            "resource_types",
            postgresql.JSONB(),
            nullable=False,
            comment="声明的资源类型：[{type 类型代码, label 名称}]",
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="创建时间"
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="最后修改时间",
        ),
        comment="业务服务登记的模块：服务启动时登记标题、声明的能力和资源类型（设计文档 20.4 节）",
    )
    op.create_table(
        "auth_resource",
        sa.Column("resource_type", sa.String(32), primary_key=True, comment="资源类型，如 kb 知识库"),
        sa.Column("resource_id", sa.String(32), primary_key=True, comment="资源编号，由业务服务生成"),
        sa.Column("name", sa.String(128), nullable=False, comment="资源名称，用于授权、密钥范围等界面显示"),
        sa.Column("is_public", sa.Boolean(), nullable=False, comment="是否公开：公开的资源所有账号可读"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="创建时间"
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="最后修改时间",
        ),
        comment="业务服务登记的资源（如知识库）：认证服务据此判定权限、显示名称（设计文档 20.4 节）",
    )
    # 现有知识库登记进来（包括正在删除的，删除任务结束时会忘掉）；知识库服务启动时还会全量对账一次
    op.execute(
        "INSERT INTO auth_resource (resource_type, resource_id, name, is_public) "
        "SELECT 'kb', id, name, is_public FROM knowledge_base"
    )
    op.execute(
        "INSERT INTO auth_module (name, title, capabilities, resource_types) VALUES ('kb', '知识库', "
        """'[{"code": "kb.create", "label": "创建知识库", "default_for_person": true}]', """
        """'[{"type": "kb", "label": "知识库"}]')"""
    )


def downgrade() -> None:
    op.drop_table("auth_resource")
    op.drop_table("auth_module")
