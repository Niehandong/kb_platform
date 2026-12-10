"""门户的数据表（设计文档 25.6 节）。全部逻辑删除；表和字段都有注释。"""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from portal_app.common.db import NOT_DELETED, Base, SoftDeleteMixin, TimestampMixin, new_id

# 助手执行方式（设计文档 25.4 节「约定的退路」）
MODE_AGENT = "agent"
MODE_FIXED = "fixed"

# 消息
ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"
STATUS_GENERATING = "generating"
STATUS_DONE = "done"
STATUS_STOPPED = "stopped"
STATUS_ERROR = "error"

# 回答的过程
STEP_DISPATCH = "dispatch"
STEP_SEARCH = "search"
STEP_ANSWER = "answer"
STEP_SUMMARIZE = "summarize"
STEP_CLARIFY = "clarify"

RATING_UP = "up"
RATING_DOWN = "down"


class ChatProvider(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "chat_provider"
    __table_args__ = (
        Index("uq_chat_provider_name_active", "name", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "对话模型连接（OpenAI 兼容接口）。与知识库服务的向量、重排序模型连接互不相干"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(64), comment="连接名称；只在未删除的连接中唯一")
    base_url: Mapped[str] = mapped_column(String(500), comment="接口地址，到 /v1 为止")
    api_key_encrypted: Mapped[str] = mapped_column(
        Text, default="", comment="API Key，用平台密钥加密保存；可以为空"
    )


class ChatModel(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "chat_model"
    __table_args__ = (
        Index("uq_chat_model_active", "provider_id", "name", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "对话模型：用户在聊天界面选择，主智能体和助手都用它"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    provider_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("chat_provider.id"), index=True, comment="所属连接"
    )
    name: Mapped[str] = mapped_column(String(128), comment="调用时的模型名，如 qwen3.8-27b")
    display_name: Mapped[str] = mapped_column(String(128), comment="界面上显示的名称")
    is_local: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否本地部署的模型；测试、评测只用本地模型"
    )
    supports_tools: Mapped[bool | None] = mapped_column(
        Boolean, comment="是否支持工具调用：添加或检测时试调得出；空表示还没检测"
    )
    assistant_mode: Mapped[str] = mapped_column(
        String(16),
        default=MODE_AGENT,
        comment="助手的执行方式：agent 自主检索，fixed 固定流程（改写、检索一次、回答）",
    )
    visible: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否在聊天界面对用户可见")
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否默认模型；新建会话都用它，只能有一个"
    )
    max_concurrency: Mapped[int] = mapped_column(Integer, default=4, comment="同时调用数上限，超出的排队")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, comment="排序，小的在前")


class Assistant(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "assistant"
    __table_args__ = (
        Index("uq_assistant_name_active", "name", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "助手：由管理员配置的子智能体，绑定若干知识库；在认证服务登记为资源（类型 assistant）"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(64), comment="助手名称；只在未删除的助手中唯一")
    expertise: Mapped[str] = mapped_column(Text, comment="擅长什么，必填；主智能体靠它分派")
    prompt: Mapped[str] = mapped_column(Text, default="", comment="补充提示词，附加在内置规则之后；可以为空")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用；停用后用户不可用")
    is_public: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否公开：公开时所有登录的人都有只读权限"
    )
    max_searches: Mapped[int] = mapped_column(Integer, default=4, comment="一次回答最多检索几次")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, comment="排序，小的在前")
    created_by: Mapped[str | None] = mapped_column(String(32), comment="创建者账号")


class AssistantKb(SoftDeleteMixin, Base):
    __tablename__ = "assistant_kb"
    __table_args__ = (
        Index("uq_assistant_kb_active", "assistant_id", "kb_id", unique=True, postgresql_where=NOT_DELETED),
        {"comment": "助手绑定的知识库。用户可检索的范围 = 绑定的库 ∩ 用户本人有只读权限的库"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    assistant_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("assistant.id"), index=True, comment="助手"
    )
    kb_id: Mapped[str] = mapped_column(String(32), comment="知识库编号（知识库服务的）")
    kb_name: Mapped[str] = mapped_column(String(128), comment="绑定时的知识库名称，知识库被删除后仍可显示")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="绑定时间"
    )


class Conversation(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "conversation"
    __table_args__ = (
        Index("ix_conversation_account_id_last_active_at", "account_id", "last_active_at"),
        {"comment": "会话：一个用户的一段对话"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    account_id: Mapped[str] = mapped_column(String(32), comment="所属账号")
    title: Mapped[str] = mapped_column(
        String(200), default="新对话", comment="标题；第一轮回答后自动生成，用户可改"
    )
    title_edited: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="标题是否被用户改过；改过就不再自动生成"
    )
    assistant_id: Mapped[str | None] = mapped_column(
        String(32), comment="指定的助手；空表示自动（主智能体分派）"
    )
    model_id: Mapped[str | None] = mapped_column(String(32), comment="最近使用的对话模型")
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="最后活动时间，会话列表按它排序"
    )
    next_ref: Mapped[int] = mapped_column(Integer, default=1, comment="下一个引用编号；引用编号在会话内连续")


class Message(SoftDeleteMixin, Base):
    __tablename__ = "message"
    __table_args__ = (
        Index("ix_message_conversation_id_seq", "conversation_id", "seq"),
        {"comment": "消息：用户的问题和回答。一条消息有多段内容，以后加图片不用改表"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    conversation_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("conversation.id"), comment="所属会话"
    )
    seq: Mapped[int] = mapped_column(Integer, comment="在会话中的序号，从 1 开始")
    role: Mapped[str] = mapped_column(String(16), comment="角色：user 用户，assistant 回答")
    content: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, comment='内容，多段：[{"type": "text", "text": "..."}]；目前只有 text'
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=STATUS_DONE,
        comment="状态：generating 生成中，done 完成，stopped 被停止，error 出错",
    )
    error_code: Mapped[str | None] = mapped_column(String(64), comment="出错时的错误码")
    error_message: Mapped[str | None] = mapped_column(Text, comment="出错时给用户看的说明")
    model_id: Mapped[str | None] = mapped_column(String(32), comment="回答使用的对话模型")
    model_name: Mapped[str | None] = mapped_column(
        String(128), comment="回答使用的模型名（模型被删后仍可显示）"
    )
    assistant_id: Mapped[str | None] = mapped_column(String(32), comment="指定助手的会话里，回答的助手")
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, comment="是否当前有效：重新生成后旧回答置为无效，但保留"
    )
    took_ms: Mapped[int | None] = mapped_column(Integer, comment="回答耗时，毫秒")
    usage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, comment="用量：调用次数、输入输出 token（模型返回时）、检索次数、参考资料段数"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间"
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="回答结束时间")


class MessageStep(Base):
    __tablename__ = "message_step"
    __table_args__ = (
        Index("ix_message_step_message_id_seq", "message_id", "seq"),
        {
            "comment": "回答的过程：分派、检索、助手回答、汇总。界面显示摘要，管理员可查完整内容。随消息保留，不单独删除"
        },
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    message_id: Mapped[str] = mapped_column(String(32), ForeignKey("message.id"), comment="所属回答")
    seq: Mapped[int] = mapped_column(Integer, comment="在这条回答中的序号")
    step_type: Mapped[str] = mapped_column(
        String(16),
        comment="类型：dispatch 分派，search 检索，answer 助手回答，summarize 汇总，clarify 直接回答或追问",
    )
    assistant_id: Mapped[str | None] = mapped_column(String(32), comment="相关的助手")
    assistant_name: Mapped[str | None] = mapped_column(String(64), comment="助手当时的名称")
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, comment="输入：分派的任务、检索词等")
    output: Mapped[str] = mapped_column(Text, default="", comment="输出：助手的回答、检索结果摘要等")
    hits: Mapped[int | None] = mapped_column(Integer, comment="检索命中的条数")
    retrieval_id: Mapped[str | None] = mapped_column(String(32), comment="知识库服务的检索记录编号")
    error: Mapped[str | None] = mapped_column(Text, comment="这一步出错时的说明")
    took_ms: Mapped[int | None] = mapped_column(Integer, comment="耗时，毫秒")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间"
    )


class MessageSource(Base):
    __tablename__ = "message_source"
    __table_args__ = (
        Index("ix_message_source_conversation_id_ref_no", "conversation_id", "ref_no"),
        Index("ix_message_source_message_id", "message_id"),
        {"comment": "回答引用的资料。引用编号在会话内连续；随消息保留，不单独删除"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    conversation_id: Mapped[str] = mapped_column(String(32), comment="所属会话")
    ref_no: Mapped[int] = mapped_column(Integer, comment="会话内的引用编号，回答里写作 [编号]")
    message_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("message.id"), comment="首次检索到它的回答"
    )
    assistant_id: Mapped[str | None] = mapped_column(String(32), comment="检索到它的助手")
    kb_id: Mapped[str] = mapped_column(String(32), comment="知识库编号")
    kb_name: Mapped[str] = mapped_column(String(128), comment="知识库名称（检索时）")
    doc_id: Mapped[str] = mapped_column(String(32), comment="文档编号")
    doc_name: Mapped[str] = mapped_column(String(255), comment="文档名称（检索时）")
    chunk_id: Mapped[str] = mapped_column(String(32), comment="切片编号")
    content: Mapped[str] = mapped_column(Text, comment="原文片段（检索时）")
    score: Mapped[float] = mapped_column(Float, comment="检索分数")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="创建时间"
    )


class MessageFeedback(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "message_feedback"
    __table_args__ = (
        Index(
            "uq_message_feedback_active",
            "message_id",
            "account_id",
            unique=True,
            postgresql_where=NOT_DELETED,
        ),
        {"comment": "回答的反馈：点赞、点踩（可选原因并填写说明）"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    message_id: Mapped[str] = mapped_column(String(32), ForeignKey("message.id"), comment="回答")
    account_id: Mapped[str] = mapped_column(String(32), comment="反馈的人")
    rating: Mapped[str] = mapped_column(String(8), comment="up 赞，down 踩")
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list, comment="点踩的原因，多选")
    comment: Mapped[str] = mapped_column(Text, default="", comment="说明")
