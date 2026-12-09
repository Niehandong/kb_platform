"""密钥列表可复制、改为删除（设计文档第 23 章）

- api_key 增加 key_encrypted：完整密钥的密文，列表里可以复制；已有的密钥为空
- revoked_at 的含义改为删除时间（逻辑删除），只改注释

版本：e6b1c4d8f027
上一版本：d4e9a2b7c613
创建时间：2026-12-09 10:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "e6b1c4d8f027"
down_revision = "d4e9a2b7c613"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_key",
        sa.Column(
            "key_encrypted",
            sa.Text(),
            nullable=True,
            comment="完整密钥用平台密钥加密后的密文，用于在列表里复制；2026-12-09 之前创建的密钥为空，不能复制",
        ),
    )
    op.alter_column(
        "api_key",
        "key_hash",
        comment="完整密钥的 SHA-256，鉴权时比对",
        existing_type=sa.String(64),
        existing_nullable=False,
    )
    op.alter_column(
        "api_key",
        "revoked_at",
        comment="删除时间（逻辑删除）：非空表示已删除，不能再调用，也不在列表里显示",
        existing_type=sa.DateTime(timezone=True),
    )


def downgrade() -> None:
    op.drop_column("api_key", "key_encrypted")
