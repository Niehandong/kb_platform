"""模型连接与向量模型的数据表。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.common.db import Base, TimestampMixin, new_id

MODEL_AVAILABLE = "available"
MODEL_OFFLINE = "offline"


class ModelProvider(Base, TimestampMixin):
    __tablename__ = "model_provider"
    __table_args__ = {"comment": "模型连接：一个 OpenAI 兼容接口的地址和密钥，平台从这里读取模型列表、调用向量模型"}

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(64), unique=True, comment="连接名称，由管理员填写")
    base_url: Mapped[str] = mapped_column(
        String(255), comment="接口地址，到 /v1 为止，例如 https://aigate.example.com/v1"
    )
    api_key_encrypted: Mapped[str] = mapped_column(Text, comment="接口密钥，用平台密钥加密后保存，不保存明文")
    api_key_hint: Mapped[str] = mapped_column(String(16), comment="密钥开头几位，用于在界面上辨认")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用；停用后其下的模型都不能调用")
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="最近一次检测模型列表的时间"
    )
    last_check_error: Mapped[str | None] = mapped_column(Text, comment="最近一次检测失败的原因；成功时为空")
    created_by: Mapped[str] = mapped_column(String(32), comment="创建者账号")


class EmbeddingModel(Base, TimestampMixin):
    __tablename__ = "embedding_model"
    __table_args__ = (
        UniqueConstraint("provider_id", "name"),
        {"comment": "向量模型：检测模型连接时识别出的、能返回向量的模型"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    provider_id: Mapped[str] = mapped_column(ForeignKey("model_provider.id"), index=True, comment="所属模型连接")
    name: Mapped[str] = mapped_column(String(128), comment="模型名，调用接口时原样传给 model 参数")
    dim: Mapped[int] = mapped_column(Integer, comment="向量维度，检测时试调得到")
    status: Mapped[str] = mapped_column(
        String(16),
        default=MODEL_AVAILABLE,
        comment="available 可用；offline 最近一次检测时连接里已没有这个模型",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="是否允许新建知识库选用；停用不影响已在使用的知识库"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否为新建知识库的默认选项；全平台最多一个"
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="最近一次检测到它的时间")
