"""汇总导入所有数据表模型，供数据库迁移识别。

平台公共部分和认证服务的表在这里列出；各业务模块（带 module.py 的目录）的 models.py 自动导入。
不论模块是否启用，它的表都会建好，这样启用、停用模块不需要改数据库。
各服务共用一个数据库、一套迁移，但每张表只由一个服务读写（设计文档 20.3 节）。
"""

import importlib
from pathlib import Path

from app.audit import models as audit_models  # noqa: F401
from app.auth import models as auth_models  # noqa: F401
from app.modelhub import models as modelhub_models  # noqa: F401

for _dir in sorted(Path(__file__).parent.iterdir()):
    if (_dir / "module.py").exists() and (_dir / "models.py").exists():
        importlib.import_module(f"app.{_dir.name}.models")
