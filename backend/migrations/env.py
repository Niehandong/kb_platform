"""Alembic 运行环境：连接信息取自应用配置，表结构取自模型。"""

import re
from logging.config import fileConfig

from alembic import context

from app import models  # noqa: F401  导入后所有表才会登记到 Base.metadata
from app.common.db import Base, engine

if context.config.config_file_name:
    fileConfig(context.config.config_file_name)

target_metadata = Base.metadata

# 检索记录各表的月分区和兜底分区（如 retrieval_log_p202612、retrieval_log_default）由迁移和每日维护建立，
# 不在模型里，比较模型与数据库时忽略
_PARTITION = re.compile(r"^retrieval_log(_detail|_hit)?_(p\d{6}|default)$")


def include_name(name, type_, parent_names):
    return not (type_ == "table" and name and _PARTITION.match(name))


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_name=include_name,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("不支持离线模式，请直接连接数据库执行迁移")
run_migrations_online()
