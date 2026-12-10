"""知识库、授权、文档、切片接口的请求与响应结构。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kb_app.kb.ingest.chunking import ChunkConfig
from kb_app.kb.models import DEFAULT_RECALL_TOP_K, DEFAULT_RERANK_TOP_N, MAX_RECALL_TOP_K, MAX_RERANK_TOP_N

RECALL_TOP_K_DESC = "召回数量：每次检索从这个知识库取出、送去排序的候选数。越大越不容易漏，重排序也越慢"
RERANK_TOP_N_DESC = "返回数量：这个知识库最多保留的结果数（有重排序时为重排序后保留数），不大于召回数量"

Level = Literal["read", "edit", "manage"]


class KbCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    is_public: bool = False
    chunk_config: ChunkConfig = Field(default_factory=ChunkConfig, description="默认切分设置")
    embedding_model_id: str | None = Field(
        default=None,
        description="这个知识库使用的向量模型，从 GET /embedding-models 中选；不传则用平台的默认模型",
    )
    rerank_model_id: str | None = Field(
        default=None, description="检索时用来重排序的模型，从 GET /rerank-models 中选；不传表示不重排序"
    )
    recall_top_k: int = Field(
        default=DEFAULT_RECALL_TOP_K, ge=1, le=MAX_RECALL_TOP_K, description=RECALL_TOP_K_DESC
    )
    rerank_top_n: int = Field(
        default=DEFAULT_RERANK_TOP_N, ge=1, le=MAX_RERANK_TOP_N, description=RERANK_TOP_N_DESC
    )

    @model_validator(mode="after")
    def _check_counts(self) -> "KbCreateIn":
        if self.rerank_top_n > self.recall_top_k:
            raise ValueError("返回数量不能大于召回数量")
        return self


class KbUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    is_public: bool | None = None
    chunk_config: ChunkConfig | None = None
    rerank_model_id: str | None = Field(
        default=None, description="传 null 表示不再重排序；不传表示不修改。修改需要「管理」权限，立即生效"
    )
    recall_top_k: int | None = Field(
        default=None,
        ge=1,
        le=MAX_RECALL_TOP_K,
        description=RECALL_TOP_K_DESC + "。修改需要「管理」权限，立即生效",
    )
    rerank_top_n: int | None = Field(
        default=None,
        ge=1,
        le=MAX_RERANK_TOP_N,
        description=RERANK_TOP_N_DESC + "。修改需要「管理」权限，立即生效",
    )


class KbOut(BaseModel):
    id: str
    name: str
    description: str
    is_public: bool
    status: str
    embedding_model_id: str | None
    embedding_model: str = Field(description="向量模型名")
    embedding_dim: int
    embedding_provider: str | None = Field(description="向量模型所在的模型连接名称")
    model_problem: str | None = Field(
        description="向量模型暂时不能调用的原因；能用时为空。不能用时无法入库和做向量检索"
    )
    rerank_model_id: str | None = Field(description="重排序模型；为空表示不重排序")
    rerank_model: str | None = Field(description="重排序模型名")
    rerank_provider: str | None = Field(description="重排序模型所在的模型连接名称")
    rerank_problem: str | None = Field(description="设置了重排序模型但暂时不能调用的原因；此时检索不重排序")
    recall_top_k: int = Field(description=RECALL_TOP_K_DESC)
    rerank_top_n: int = Field(description=RERANK_TOP_N_DESC)
    chunk_config: dict[str, Any]
    my_level: Level = Field(description="当前账号在这个知识库上的权限档位")
    document_count: int
    rebuild_error: str | None = Field(description="最近一次重建索引失败的原因")
    created_at: datetime


class SwitchModelIn(BaseModel):
    embedding_model_id: str = Field(min_length=1, max_length=32)


class GrantIn(BaseModel):
    subject_type: Literal["group", "account"]
    subject_id: str = Field(min_length=32, max_length=32)
    level: Level


class GrantOut(BaseModel):
    id: str
    subject_type: str
    subject_id: str
    subject_name: str = Field(description="分组名称，或账号的「显示名称（登录名）」")
    level: Level
    created_at: datetime


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kb_id: str
    name: str
    file_type: str
    file_size: int
    status: str
    failed_stage: str | None
    error_message: str | None
    auto_confirm: bool
    enabled: bool
    searchable: bool = Field(description="当前是否有已入库的版本可被检索")
    replacing: bool = Field(description="已有入库的版本，同时正在准备新版本（替换文件或重新切分）")
    edited_chunks: int = Field(description="已入库版本中手工修改或手工新增的切片数；替换或重新切分会丢失它们")
    pending_file: dict[str, Any] | None = Field(
        default=None, description="替换文件期间新文件的文件名、类型、大小；不在替换中时为空"
    )
    chunk_config: dict[str, Any]
    chunk_count: int
    tags: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class DocumentPage(BaseModel):
    total: int
    items: list[DocumentOut]


class ChunkOut(BaseModel):
    id: str
    kind: str = Field(description="chunk 通用分段的切片；parent 父段；child 子段")
    parent_id: str | None = Field(default=None, description="子段所属的父段")
    children: list["ChunkOut"] | None = Field(
        default=None, description="父段下的子段，按序号排列；通用切片和子段为空"
    )
    seq: int
    content: str
    char_count: int
    enabled: bool
    origin: str
    is_edited: bool
    metadata: dict[str, Any]
    sync_status: str


class ChunkPage(BaseModel):
    total: int = Field(description="通用切片或父段的总数，分页按它计")
    child_total: int = Field(default=0, description="子段总数；通用分段的文档为 0")
    view: Literal["pending", "active"] = Field(
        description="pending 正在准备、尚未入库的版本；active 已入库的版本"
    )
    items: list[ChunkOut]


class RechunkIn(BaseModel):
    chunk_config: ChunkConfig
    discard_edits: bool = Field(default=False, description="确认丢弃已入库版本中手工修改过的切片")


class DocumentUpdateIn(BaseModel):
    enabled: bool | None = Field(default=None, description="停用后文档的切片不参与检索，但不删除")
    tags: dict[str, str] | None = Field(default=None, description="整体替换文档的自定义标签")


class ChunkUpdateIn(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    enabled: bool | None = None
    regenerate_children: bool = Field(
        default=True, description="只对父段有效：改正文后按新正文重新生成子段，旧子段整体替换"
    )
    discard_edits: bool = Field(default=False, description="重新生成子段时，确认覆盖手工修改或新增的子段")


class ChunkCreateIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    parent_id: str | None = Field(
        default=None, description="父子分段：填了在这个父段下新增子段；不填则新增父段并自动切出子段"
    )
    position: int | None = Field(
        default=None, ge=0, description="插入到这个序号的位置，其后的切片顺延；不填则加在最后"
    )
