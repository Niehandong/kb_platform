"""汇总导入知识库服务的所有数据表模型，供数据库迁移识别。

平台公共部分的表在这里列出；各业务模块（带 module.py 的目录）的 models.py 自动导入。
不论模块是否启用，它的表都会建好，这样启用、停用模块不需要改数据库。
操作日志表（operation_log）归认证服务所有，这里只为了追加记录而声明同样的模型，不由本服务的迁移管理
（设计文档 24.2 节第 4 条）。
"""

import importlib
from pathlib import Path

from kb_app.audit import models as audit_models  # noqa: F401
from kb_app.modelhub import models as modelhub_models  # noqa: F401

for _dir in sorted(Path(__file__).parent.iterdir()):
    if (_dir / "module.py").exists() and (_dir / "models.py").exists():
        importlib.import_module(f"kb_app.{_dir.name}.models")
