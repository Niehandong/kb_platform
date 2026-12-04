"""模型连接接口的请求与响应结构。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


def normalize_base_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ValueError("接口地址要以 http:// 或 https:// 开头")
    # 常见的误填：把 /embeddings 或 /models 也写进来
    for suffix in ("/embeddings", "/models"):
        value = value.removesuffix(suffix)
    return value


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(min_length=1, max_length=255, description="到 /v1 为止，例如 https://aigate.example.com/v1")
    api_key: str = Field(min_length=1, max_length=512)

    @field_validator("base_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        return normalize_base_url(value)


class ProviderUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, min_length=1, max_length=255)
    api_key: str | None = Field(default=None, min_length=1, max_length=512, description="不传表示不修改")
    enabled: bool | None = None

    @field_validator("base_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return None if value is None else normalize_base_url(value)


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider_id: str
    name: str
    dim: int
    status: str
    enabled: bool
    is_default: bool
    checked_at: datetime | None
    usage_count: int = Field(default=0, description="正在使用这个模型的对象数（如知识库）")


class ProviderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    base_url: str
    api_key_hint: str
    enabled: bool
    last_checked_at: datetime | None
    last_check_error: str | None
    models: list[ModelOut] = []
    created_at: datetime


class DetectOut(BaseModel):
    total_models: int = Field(description="连接里共有多少个模型")
    embedding_models: list[str] = Field(description="识别为向量模型的")
    added: list[str]
    dim_changed: list[str]
    offline: list[str] = Field(description="这次检测时连接里已没有的")
    provider: ProviderOut


class ModelUpdateIn(BaseModel):
    enabled: bool | None = None
    is_default: bool | None = Field(default=None, description="只能设为 true；设为默认后其他模型自动取消默认")


class SelectableModel(BaseModel):
    id: str
    name: str
    dim: int
    provider_name: str
    is_default: bool
