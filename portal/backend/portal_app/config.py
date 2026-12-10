"""门户服务的运行配置：全部来自环境变量，单独启动时从 portal/backend/.env 读取。"""

import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 接口进程
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8212

    # 认证服务：校验登录凭证、判定助手和知识库的权限、登记助手资源。本地开发默认 8211，容器里是 http://auth:8000
    AUTH_URL: str = "http://127.0.0.1:8211"
    AUTH_TIMEOUT_SECONDS: float = 10
    # 知识库服务：助手检索时把用户的登录凭证原样转过去（设计文档 25.5 节）。容器里是 http://kb:8000
    KB_URL: str = "http://127.0.0.1:8210"
    KB_TIMEOUT_SECONDS: float = 60

    # 日志
    LOG_DIR: str = "logs"
    LOG_LEVEL: str = "INFO"
    LOG_KEEP_DAYS: int = 30

    # PostgreSQL（与其他服务同一个库，表各管各的）
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 8201
    DB_USER: str = "kb_platform"
    DB_PASSWORD: str = ""
    DB_NAME: str = "kb_platform"

    # Redis（健康检查；生成中的回答登记在进程内，见 portal_app.chat.runs）
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 8202
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0

    # 首次启动时生成的默认对话模型连接（之后在门户管理界面维护）。地址到 /v1 为止
    CHAT_BASE_URL: str = ""
    CHAT_API_KEY: str = ""
    # 首次启动时添加的模型，逗号分隔；第一个是默认模型
    CHAT_MODELS: str = "qwen3.8-27b,deepseek-v4-flash,glm-5.3-flash"
    # 其中属于本地部署的模型（界面上标「本地」，测试只用这些）
    CHAT_LOCAL_MODELS: str = "qwen3.8-27b"

    # 智能体的上限（设计文档 25.9 节）
    AGENT_MAX_STEPS: int = 6
    AGENT_CALL_TIMEOUT_SECONDS: float = 120
    AGENT_HISTORY_MAX_CHARS: int = 12000
    AGENT_QUEUE_TIMEOUT_SECONDS: float = 120

    # 签名密钥：用于服务间内部凭证和对话模型密钥的加密。各服务共用同一个文件
    SECRET_KEY: str = ""
    SECRET_KEY_FILE: str = "../../run/secret_key"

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
