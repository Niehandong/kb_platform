"""知识库服务的运行配置：全部来自环境变量，单独启动时从 kb/backend/.env 读取。"""

import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 接口进程
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8210

    # 启用的业务模块，逗号分隔；认证服务总是启用。目前可选：kb（知识库）
    MODULES: str = "kb,portal"

    # 认证服务（设计文档第 20 章）。知识库服务通过它校验凭证和权限；本地开发默认 8211，容器里是 http://auth:8000
    AUTH_URL: str = "http://127.0.0.1:8211"
    AUTH_TIMEOUT_SECONDS: float = 10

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

    # Redis（任务队列）
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 8202
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0

    # MinIO（原始文件）
    MINIO_ENDPOINT: str = "127.0.0.1:8203"
    MINIO_ACCESS_KEY: str = ""
    MINIO_SECRET_KEY: str = ""
    MINIO_BUCKET: str = "kb-platform"
    MINIO_SECURE: bool = False

    # Milvus
    MILVUS_URI: str = "http://127.0.0.1:8205"
    MILVUS_TOKEN: str = ""
    MILVUS_DB: str = "default"

    # 向量模型（OpenAI 兼容接口）
    EMBEDDING_URL: str = ""
    EMBEDDING_MODEL: str = "bge-m3"
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_DIM: int = 1024
    EMBEDDING_BATCH_SIZE: int = 32
    EMBEDDING_MAX_RETRIES: int = 5

    # 签名密钥：用于服务间内部凭证和敏感字段加密。各服务共用同一个文件，单独启动时默认在仓库根目录的 run/ 下
    SECRET_KEY: str = ""
    SECRET_KEY_FILE: str = "../../run/secret_key"

    # 业务限制
    UPLOAD_MAX_SIZE_MB: int = 50
    # 检索记录保留天数；留空表示永久保存。有值时每日维护删除整个月份都已过期的分区
    RETRIEVAL_LOG_KEEP_DAYS: int | None = None

    @field_validator("RETRIEVAL_LOG_KEEP_DAYS", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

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
