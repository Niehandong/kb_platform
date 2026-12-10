"""汇总导入认证服务的所有数据表模型，供数据库迁移识别。

认证服务的表：账号、分组、密钥、授权、能力、模块与资源登记，以及操作日志。
操作日志表归认证服务所有（由这里的迁移建立和维护），其他服务只追加记录（设计文档 24.2 节第 4 条）。
"""

from auth_app.audit import models as audit_models  # noqa: F401
from auth_app.auth import models as auth_models  # noqa: F401
