"""知识库服务的 Alembic 运行环境：连接信息取自应用配置，表结构取自模型。

各服务共用一个数据库，但各有一套迁移和各自的版本表（设计文档 24.2 节第 2 条）。
这里只管知识库服务自己的表，数据库里其他服务的表一律忽略。
"""

from logging.config import fileConfig

from alembic import context
from kb_app import models  # noqa: F401  导入后所有表才会登记到 Base.metadata
from kb_app.common.db import Base, engine

if context.config.config_file_name:
    fileConfig(context.config.config_file_name)

target_metadata = Base.metadata
VERSION_TABLE = "alembic_version_kb"
# 操作日志表归认证服务所有，本服务只追加记录，不由这里的迁移管理
FOREIGN_TABLES = {"operation_log"}


def include_name(name, type_, parent_names):
    # 只比较本服务模型里有的表。检索记录的月分区和兜底分区（如 retrieval_log_p202612、retrieval_log_default）
    # 由迁移和每日维护建立，不在模型里，自然被排除
    if type_ != "table":
        return True
    return name in target_metadata.tables and name not in FOREIGN_TABLES


def include_object(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in FOREIGN_TABLES)


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table=VERSION_TABLE,
            compare_type=True,
            compare_server_default=True,
            include_name=include_name,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("不支持离线模式，请直接连接数据库执行迁移")
run_migrations_online()
