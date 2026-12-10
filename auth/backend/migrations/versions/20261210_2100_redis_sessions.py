"""登录会话改存 Redis（设计文档 24.5 节）：账号表的凭证分界点字段保留，不再使用。

版本：auth0003
上一版本：auth0002
"""

import sqlalchemy as sa
from alembic import op

revision = "auth0003"
down_revision = "auth0002"
branch_labels = None
depends_on = None

OLD = "此时间之前签发的登录凭证一律失效；修改或重置密码时更新"
NEW = "已不再使用：登录会话改存 Redis，由删除会话让凭证失效（设计文档 24.5 节）"


def upgrade() -> None:
    op.alter_column(
        "account",
        "token_valid_after",
        existing_type=sa.DateTime(timezone=True),
        comment=NEW,
        existing_comment=OLD,
    )


def downgrade() -> None:
    op.alter_column(
        "account",
        "token_valid_after",
        existing_type=sa.DateTime(timezone=True),
        comment=OLD,
        existing_comment=NEW,
    )
