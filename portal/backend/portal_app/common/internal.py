"""服务之间调用内部接口的凭证（设计文档 20.5 节）。

值为 HMAC-SHA256(SECRET_KEY, "internal-api")。各服务读取同一个签名密钥，不需要额外配置；
内部接口不经 nginx 转发，外部访问不到，这个凭证是第二道防线。
"""

import hashlib
import hmac

from portal_app.config import get_settings

HEADER = "X-Internal-Token"


def internal_token() -> str:
    key = get_settings().resolve_secret_key().encode()
    return hmac.new(key, b"internal-api", hashlib.sha256).hexdigest()


def is_valid(token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(token or "", internal_token())
