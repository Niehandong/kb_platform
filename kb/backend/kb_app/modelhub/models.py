"""模型连接与连接下添加的模型（embedding、rerank）的数据表。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from kb_app.common.db import NOT_DELETED, Base, SoftDeleteMixin, TimestampMixin, new_id

MODEL_AVAILABLE = "available"
MODEL_OFFLINE = "offline"

TYPE_EMBEDDING = "embedding"
TYPE_RERANK = "rerank"
MODEL_TYPES = (TYPE_EMBEDDING, TYPE_RERANK)


class ModelProvider(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "model_provider"
    __table_args__ = (
        Index("uq_model_provider_name_active", "name", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "模型连接：一个 OpenAI 兼容接口的地址和密钥，平台从这里读取模型列表、调用模型"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(64), comment="连接名称，由管理员填写；只在未删除的连接中唯一")
    base_url: Mapped[str] = mapped_column(
        String(255), comment="接口地址，到 /v1 为止，例如 https://aigate.example.com/v1"
    )
    api_key_encrypted: Mapped[str] = mapped_column(Text, comment="接口密钥，用平台密钥加密后保存，不保存明文")
    api_key_hint: Mapped[str] = mapped_column(String(16), comment="密钥开头几位，用于在界面上辨认")
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="是否启用；停用后其下的模型都不能调用"
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="最近一次获取模型列表的时间"
    )
    last_check_error: Mapped[str | None] = mapped_column(
        Text, comment="最近一次获取模型列表失败的原因；成功时为空"
    )
    created_by: Mapped[str] = mapped_column(String(32), comment="创建者账号")


class ProviderModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "provider_model"
    __table_args__ = (
        Index("uq_provider_model_active", "provider_id", "name", unique=True, postgresql_where=NOT_DELETED),
        {
            "comment": "连接下的模型：管理员从连接的模型列表中选择添加，分 embedding（向量）和 rerank（重排序）两类"
        },
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    provider_id: Mapped[str] = mapped_column(
        ForeignKey("model_provider.id"), index=True, comment="所属模型连接"
    )
    name: Mapped[str] = mapped_column(String(128), comment="模型名，调用接口时原样传给 model 参数")
    model_type: Mapped[str] = mapped_column(
        String(16), default=TYPE_EMBEDDING, comment="模型类型：embedding 向量模型，rerank 重排序模型"
    )
    dim: Mapped[int | None] = mapped_column(Integer, comment="向量维度，添加时试调得到；rerank 模型为空")
    status: Mapped[str] = mapped_column(
        String(16),
        default=MODEL_AVAILABLE,
        comment="available 可用；offline 最近一次获取模型列表时连接里已没有这个模型",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="是否允许知识库选用；停用不影响已在使用的知识库"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        comment="是否为新建知识库默认选用的向量模型；只对 embedding 有效，全平台最多一个",
    )
    checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="最近一次在连接的模型列表中看到它的时间"
    )
