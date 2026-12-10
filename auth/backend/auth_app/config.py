"""认证服务的运行配置：全部来自环境变量，单独启动时从 auth/backend/.env 读取。"""

import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 监听地址
    API_HOST: str = "127.0.0.1"
    AUTH_PORT: int = 8211

    # 界面上启用的业务模块，逗号分隔。业务服务启动时会向认证服务登记自己；没写在这里的模块，
    # 它的能力开关和资源类型不在界面上显示
    MODULES: str = "kb,portal"

    # 日志
    LOG_DIR: str = "logs"
    LOG_LEVEL: str = "INFO"
    LOG_KEEP_DAYS: int = 30

    # PostgreSQL
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 8201
    DB_USER: str = "kb_platform"
    DB_PASSWORD: str = ""
    DB_NAME: str = "kb_platform"

    # Redis（密钥的频率限制）
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 8202
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0

    # 登录凭证。签名密钥各服务共用同一个文件：单独启动时默认在仓库根目录的 run/ 下
    SECRET_KEY: str = ""
    SECRET_KEY_FILE: str = "../../run/secret_key"
    TOKEN_EXPIRE_HOURS: int = 12

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{quote(self.DB_USER)}:{quote(self.DB_PASSWORD)}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    def resolve_secret_key(self) -> str:
        """返回签名密钥；未配置时首次启动自动生成并保存到文件，之后复用。"""
        if self.SECRET_KEY:
            return self.SECRET_KEY
        path = Path(self.SECRET_KEY_FILE)
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_urlsafe(48)
        path.write_text(key, encoding="utf-8")
        path.chmod(0o600)
        return key


@lru_cache
def get_settings() -> Settings:
    return Settings()
