"""模型连接接口的请求与响应结构。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def normalize_base_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ValueError("接口地址要以 http:// 或 https:// 开头")
    # 常见的误填：把 /embeddings、/rerank 或 /models 也写进来
    for suffix in ("/embeddings", "/rerank", "/models"):
        value = value.removesuffix(suffix)
    return value


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(
        min_length=1, max_length=255, description="到 /v1 为止，例如 https://aigate.example.com/v1"
    )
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
    model_type: Literal["embedding", "rerank"]
    dim: int | None = Field(description="向量维度；rerank 模型为空")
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


class TestIn(BaseModel):
    """测试还没保存的连接。"""

    base_url: str = Field(min_length=1, max_length=255)
    api_key: str = Field(min_length=1, max_length=512)

    @field_validator("base_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        return normalize_base_url(value)


class ModelCheck(BaseModel):
    model_id: str
    name: str
    model_type: Literal["embedding", "rerank"]
    ok: bool
    took_ms: int
    dim: int | None = Field(description="向量模型试调得到的维度")
    error: str | None = Field(description="不能调用或有变化时的说明")


class TestSavedIn(BaseModel):
    """测试已保存的连接时，可以先试一个新地址（修改弹窗里还没保存），密钥用已保存的。"""

    base_url: str | None = Field(default=None, max_length=255)

    @field_validator("base_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return normalize_base_url(value) if value else None


class TestOut(BaseModel):
    ok: bool
    took_ms: int
    model_count: int = Field(description="接口返回的模型数")
    error: str | None = Field(description="不通时的原因")
    models: list[ModelCheck] = Field(
        default_factory=list,
        description="测试已保存的连接时，逐个试调它下面已添加的模型的结果；连接不通时为空",
    )


class DiscoveredModel(BaseModel):
    name: str
    detected_type: Literal["embedding", "rerank"] | None = Field(
        description="试调识别出的类型；都调不通（如对话模型）时为空"
    )
    dim: int | None = Field(description="识别为 embedding 时的向量维度")
    added_model_id: str | None = Field(description="已经添加过时，对应的模型编号")
    added_type: Literal["embedding", "rerank"] | None = None


class DiscoverOut(BaseModel):
    models: list[DiscoveredModel]
    provider: ProviderOut


class AddModelItem(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    model_type: Literal["embedding", "rerank"]


class AddModelsIn(BaseModel):
    models: list[AddModelItem] = Field(min_length=1, max_length=100)


class AddFailure(BaseModel):
    name: str
    reason: str


class AddModelsOut(BaseModel):
    added: list[str]
    failed: list[AddFailure]
    provider: ProviderOut


class ModelUpdateIn(BaseModel):
    enabled: bool | None = None
    is_default: bool | None = Field(
        default=None, description="只能设为 true，且只对 embedding 模型有效；设为默认后其他模型自动取消默认"
    )


class SelectableModel(BaseModel):
    id: str
    name: str
    dim: int | None
    provider_name: str
    is_default: bool
