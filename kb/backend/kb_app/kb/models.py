"""知识库、文档、切片、检索记录的数据表。"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kb_app.common.db import Base, SoftDeleteMixin, TimestampMixin, new_id

# 知识库召回数量的默认值（设计文档第 18 章）
DEFAULT_RECALL_TOP_K = 30
DEFAULT_RERANK_TOP_N = 10
MAX_RECALL_TOP_K = 100
MAX_RERANK_TOP_N = 50

KB_ACTIVE = "active"
KB_REBUILDING = "rebuilding"
KB_DELETING = "deleting"


class KnowledgeBase(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "knowledge_base"
    __table_args__ = (
        CheckConstraint(
            "recall_top_k BETWEEN 1 AND 100 AND rerank_top_n BETWEEN 1 AND 50 AND rerank_top_n <= recall_top_k",
            name="recall_counts",
        ),
        {"comment": "知识库：一个知识库对应 Milvus 中的一个集合"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    name: Mapped[str] = mapped_column(String(128), comment="知识库名称")
    description: Mapped[str] = mapped_column(Text, default="", comment="描述")
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否公开；公开时所有账号可只读")
    collection_name: Mapped[str] = mapped_column(
        String(64), unique=True, comment="对应的 Milvus 集合名，格式 kb_<主键>"
    )
    embedding_model_id: Mapped[str | None] = mapped_column(
        ForeignKey("provider_model.id"),
        index=True,
        comment="这个知识库使用的向量模型；入库、切片修改、检索都用它。更换后需重建索引",
    )
    rerank_model_id: Mapped[str | None] = mapped_column(
        ForeignKey("provider_model.id"),
        index=True,
        comment="检索时用来重排序的 rerank 模型；为空表示不重排序。修改后立即生效，不需要重建索引",
    )
    recall_top_k: Mapped[int] = mapped_column(
        Integer,
        default=DEFAULT_RECALL_TOP_K,
        server_default=str(DEFAULT_RECALL_TOP_K),
        comment="召回数量：每次检索从这个知识库取出、送去排序的候选数，1~100",
    )
    rerank_top_n: Mapped[int] = mapped_column(
        Integer,
        default=DEFAULT_RERANK_TOP_N,
        server_default=str(DEFAULT_RERANK_TOP_N),
        comment="返回数量：这个知识库最多保留的结果数（有重排序时为重排序后保留数），1~50，不大于召回数量",
    )
    embedding_model: Mapped[str] = mapped_column(
        String(128), comment="向量模型名（冗余保存，便于显示和排查）"
    )
    embedding_dim: Mapped[int] = mapped_column(Integer, comment="向量维度，与集合的向量字段一致")
    chunk_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        comment="默认切分设置：切分方式（general 通用分段 / parent_child 父子分段，建库后不能改）、分隔符、最大长度、重叠、子段分隔符、子段最大长度",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=KB_ACTIVE,
        comment="状态：active 正常，rebuilding 正在重建索引，deleting 正在删除",
    )
    rebuild_error: Mapped[str | None] = mapped_column(Text, comment="最近一次重建索引失败的原因；成功后清空")
    created_by: Mapped[str] = mapped_column(String(32), comment="创建者账号")


DOC_PARSING = "parsing"
DOC_PENDING_CONFIRM = "pending_confirm"
DOC_EMBEDDING = "embedding"
DOC_READY = "ready"
DOC_FAILED = "failed"

STAGE_PARSE = "parse"
STAGE_EMBED = "embed"

SYNC_PENDING = "pending"
SYNC_SYNCED = "synced"
SYNC_FAILED = "failed"

ORIGIN_AUTO = "auto"
ORIGIN_MANUAL = "manual"

# 切片的种类（设计文档 22.5 节）
KIND_CHUNK = "chunk"  # 通用分段的切片
KIND_PARENT = "parent"  # 父段：只在 PG，不进 Milvus
KIND_CHILD = "child"  # 子段：进 Milvus，用于匹配


class Document(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "document"
    __table_args__ = (
        Index("ix_document_kb_id_created_at", "kb_id", "created_at"),
        Index("ix_document_kb_id_sha256", "kb_id", "sha256"),
        {"comment": "文档：上传到知识库的一个文件"},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id, comment="主键")
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_base.id"), comment="所属知识库")
    name: Mapped[str] = mapped_column(String(255), comment="文件名")
    file_type: Mapped[str] = mapped_column(String(16), comment="文件类型：txt、md、docx、pdf、xlsx、csv")
    file_size: Mapped[int] = mapped_column(BigInteger, comment="文件大小，字节")
    storage_key: Mapped[str] = mapped_column(String(255), comment="当前生效版本在 MinIO 中的位置")
    sha256: Mapped[str] = mapped_column(String(64), comment="当前生效文件的内容哈希，用于识别重复上传")
    generation: Mapped[int] = mapped_column(
        Integer, default=0, comment="当前生效的版本号；0 表示还没有任何版本可检索，每次入库成功后加一"
    )
    pending_storage_key: Mapped[str | None] = mapped_column(
        String(255), comment="替换过程中新文件在 MinIO 中的位置，替换完成后清空"
    )
    pending_info: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, comment="替换过程中新文件的文件名、类型、大小、内容哈希；替换完成后写入正式字段并清空"
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=DOC_PARSING,
        comment="处理状态：parsing 解析中，pending_confirm 待确认，embedding 向量化中，ready 可用，failed 失败",
    )
    failed_stage: Mapped[str | None] = mapped_column(
        String(16), comment="失败发生在哪一步：parse 解析与切分，embed 向量化与入库；重试时从这一步继续"
    )
    error_message: Mapped[str | None] = mapped_column(Text, comment="处理失败的原因")
    auto_confirm: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否跳过人工确认：解析完成后直接向量化入库"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用；停用后其切片不参与检索")
    chunk_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, comment="本文档使用的切分设置，方式与所属知识库相同，参数可以不同"
    )
    active_chunk_config: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="准备新版本（替换或重新切分）期间，保存已入库版本的切分设置；放弃新版本时据此恢复，新版本入库后清空",
    )
    chunk_count: Mapped[int] = mapped_column(
        Integer, default=0, comment="最近一次切分得到的切片数；父子分段时是父段数，不含子段"
    )
    tags: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, comment="上传时填写的自定义标签（键值对），会复制到每个切片的元数据"
    )
    created_by: Mapped[str] = mapped_column(String(32), comment="上传者账号")


class Chunk(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "chunk"
    __table_args__ = (
        Index("ix_chunk_doc_id_generation_seq", "doc_id", "generation", "seq"),
        Index("ix_chunk_kb_id", "kb_id"),
        Index("ix_chunk_parent_id", "parent_id"),
        {"comment": "切片：文档切分后的一段文字，是检索的基本单位；父子分段时分父段和子段两层"},
    )

    id: Mapped[str] = mapped_column(
        String(32), primary_key=True, default=new_id, comment="主键，同时是 Milvus 中的主键"
    )
    kb_id: Mapped[str] = mapped_column(String(32), comment="所属知识库")
    doc_id: Mapped[str] = mapped_column(ForeignKey("document.id", ondelete="CASCADE"), comment="所属文档")
    generation: Mapped[int] = mapped_column(
        Integer, comment="所属的文档版本号；等于文档的 generation 时已生效，大一号时是正在准备的新版本"
    )
    kind: Mapped[str] = mapped_column(
        String(16),
        default=KIND_CHUNK,
        comment="种类：chunk 通用分段的切片，parent 父段（只在 PG），child 子段（进 Milvus，用于匹配）",
    )
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("chunk.id", ondelete="CASCADE"), comment="子段所属的父段；通用切片和父段为空"
    )
    seq: Mapped[int] = mapped_column(
        Integer, comment="序号，从 0 开始：通用切片和父段是在文档中的顺序，子段是在所属父段内的顺序"
    )
    content: Mapped[str] = mapped_column(Text, comment="切片正文")
    char_count: Mapped[int] = mapped_column(Integer, comment="正文字数")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用")
    origin: Mapped[str] = mapped_column(
        String(16), default=ORIGIN_AUTO, comment="来源：auto 自动切分，manual 手工新增"
    )
    is_edited: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否被手工修改过")
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        default=dict,
        comment="元数据：自定义标签 tags；2026-12-08 前切分的切片还可能带章节标题路径 heading_path、页码 page",
    )
    sync_status: Mapped[str] = mapped_column(
        String(16),
        default=SYNC_PENDING,
        comment="与 Milvus 的同步状态：pending 待同步，synced 已同步，failed 失败",
    )
    updated_by: Mapped[str | None] = mapped_column(String(32), comment="最后修改者账号")


# 检索记录三张表都是按 created_at 每月一个分区的分区表（见 app/kb/partitions.py 和设计文档 17.3 节）。
# 分区表的主键必须包含分区键，所以主键里都带 created_at。
RETRIEVAL_PARTITIONED = {"postgresql_partition_by": "RANGE (created_at)"}

DETAIL_SAVED = "saved"
DETAIL_MISSING = "missing"
DETAIL_NONE = "none"

# 检索失败时停在哪一步
STAGE_RESOLVE = "resolve"
STAGE_EMBEDDING = "embedding"
STAGE_VECTOR_STORE = "vector_store"
STAGE_INTERNAL = "internal"


def _now() -> datetime:
    return datetime.now(UTC)


class RetrievalLog(Base):
    __tablename__ = "retrieval_log"
    __table_args__ = (
        Index("ix_retrieval_log_created_at", "created_at"),
        Index("ix_retrieval_log_account_id_created_at", "account_id", "created_at"),
        Index("ix_retrieval_log_id", "id"),
        Index(
            "ix_retrieval_log_trace_id_created_at",
            "trace_id",
            "created_at",
            postgresql_where=text("trace_id IS NOT NULL"),
        ),
        Index("ix_retrieval_log_kb_ids", "kb_ids", postgresql_using="gin"),
        Index(
            "ix_retrieval_log_conversation_id_created_at",
            "conversation_id",
            "created_at",
            postgresql_where=text("conversation_id IS NOT NULL"),
        ),
        {
            "comment": "检索记录：每次调用召回接口、召回测试或门户检索的汇总情况；按月分区，默认永久保存",
            **RETRIEVAL_PARTITIONED,
        },
    )

    id: Mapped[str] = mapped_column(
        String(32), primary_key=True, default=new_id, comment="主键，即对外的 retrieval_id，检索开始时生成"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
        default=_now,
        comment="检索开始的时间，由应用赋值；同时是分区键，详情和切片摘要用同一个值",
    )
    account_id: Mapped[str] = mapped_column(String(32), comment="调用者账号")
    api_key_id: Mapped[str | None] = mapped_column(
        String(32), comment="使用的密钥；在管理界面做召回测试时为空"
    )
    trace_id: Mapped[str | None] = mapped_column(
        String(128), comment="调用方自己的追踪号（如对话 ID），平台原样保存，可按它搜索"
    )
    kb_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, comment="本次请求检索的知识库")
    query: Mapped[str] = mapped_column(Text, comment="查询文本")
    mode: Mapped[str] = mapped_column(
        String(16), comment="检索方式：vector 向量，keyword 关键字，hybrid 融合"
    )
    top_k: Mapped[int] = mapped_column(
        Integer,
        comment="本次检索的返回上限：参与检索的各知识库返回数量中的最大值（2026-12-08 前为请求的 top_k）",
    )
    result_count: Mapped[int] = mapped_column(Integer, default=0, comment="实际返回的条数")
    took_ms: Mapped[int] = mapped_column(Integer, default=0, comment="耗时，毫秒")
    status: Mapped[str] = mapped_column(
        String(16), comment="结果：ok 成功，forbidden 无权限被拒绝，error 出错"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), comment="未成功时的错误码")
    detail_status: Mapped[str] = mapped_column(
        String(16),
        default=DETAIL_SAVED,
        comment="检索过程详情：saved 已保存，missing 写入失败，none 功能上线前的旧记录",
    )
    failed_stage: Mapped[str | None] = mapped_column(
        String(16),
        comment="失败时停在哪一步：resolve 权限与知识库判定，embedding 查询向量化，"
        "vector_store 向量库检索，internal 其他",
    )
    source: Mapped[str | None] = mapped_column(
        String(32), comment="调用来源，如 portal（门户）；召回接口和召回测试为空"
    )
    assistant_id: Mapped[str | None] = mapped_column(String(32), comment="门户检索时的助手编号")
    conversation_id: Mapped[str | None] = mapped_column(
        String(32), comment="门户检索时的会话编号，可按它从对话追到召回明细"
    )


class RetrievalLogDetail(Base):
    __tablename__ = "retrieval_log_detail"
    __table_args__ = (
        {
            "comment": "检索过程详情：一次检索一行，保存当时的检索条件和各步骤的名次、分数；按月分区",
            **RETRIEVAL_PARTITIONED,
        },
    )

    retrieval_id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="对应的检索记录")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, comment="与检索记录的 created_at 相同，分区键"
    )
    conditions: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        comment="当时的检索条件：请求、分词结果、过滤表达式、各集合的模型与召回数量、被跳过的库、各步骤耗时",
    )
    stages: Mapped[dict[str, Any]] = mapped_column(
        JSONB, comment="各步骤的结果：各集合两路召回、粗排、精排、最终结果；只有切片 ID、名次和分数"
    )
    error: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, comment="检索失败时的 stage、code、message；成功时为空"
    )


class RetrievalLogHit(Base):
    __tablename__ = "retrieval_log_hit"
    __table_args__ = (
        Index("ix_retrieval_log_hit_doc_id_created_at", "doc_id", "created_at"),
        Index("ix_retrieval_log_hit_chunk_id_created_at", "chunk_id", "created_at"),
        Index("ix_retrieval_log_hit_kb_id_created_at", "kb_id", "created_at"),
        {
            "comment": "检索涉及的切片快照：一次检索中出现在任何一步的每个不同切片一行；按月分区",
            **RETRIEVAL_PARTITIONED,
        },
    )

    retrieval_id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="对应的检索记录")
    chunk_id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="切片")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, comment="与检索记录的 created_at 相同，分区键"
    )
    kb_id: Mapped[str] = mapped_column(String(32), comment="切片所属的知识库")
    doc_id: Mapped[str] = mapped_column(String(32), comment="切片所属的文档")
    seq: Mapped[int] = mapped_column(Integer, comment="当时切片在文档中的序号")
    doc_name: Mapped[str | None] = mapped_column(String(255), comment="当时的文档名；彻底清除后为空")
    snippet: Mapped[str | None] = mapped_column(Text, comment="当时切片内容的前 200 字；彻底清除后为空")
    final_rank: Mapped[int | None] = mapped_column(
        Integer, comment="在最终返回结果中的名次，从 1 开始；没有返回为空"
    )
    purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="彻底清除摘要和文档名的时间；没有清除为空"
    )


def _add_default_partition(table: Any, connection: Any, **_: Any) -> None:
    """用 metadata.create_all 建表时（测试环境）同时建 DEFAULT 分区，否则分区表无法写入。
    正式环境的表和分区由迁移建立。"""
    from kb_app.kb.partitions import create_default

    create_default(connection, table.name)


for _table in (RetrievalLog.__table__, RetrievalLogDetail.__table__, RetrievalLogHit.__table__):
    event.listen(_table, "after_create", _add_default_partition)
