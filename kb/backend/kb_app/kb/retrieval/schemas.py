"""召回接口与召回测试的请求、响应结构。"""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kb_app.kb.ingest.vector_store import search_tokens

MAX_KBS = 20
MAX_TOP_K = 50
_ID = re.compile(r"^[0-9a-f]{32}$")
_TRACE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
# 标签名会拼进 Milvus 的过滤表达式，不允许出现引号、反斜杠和方括号
_TAG_KEY = re.compile(r'^[^"\\\[\]]{1,32}$')


class SearchFilter(BaseModel):
    doc_ids: list[str] | None = Field(default=None, max_length=100, description="只在这些文档内检索")
    tags: dict[str, str] | None = Field(default=None, description="文档的自定义标签必须全部相等")

    @field_validator("doc_ids")
    @classmethod
    def _check_doc_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and not all(_ID.match(v) for v in value):
            raise ValueError("文档 ID 格式不正确")
        return value

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is not None:
            if len(value) > 20 or not all(_TAG_KEY.match(k) and len(v) <= 128 for k, v in value.items()):
                raise ValueError("标签最多 20 个，名称不超过 32 个字且不能包含引号、反斜杠和方括号")
        return value


def _clean_query(value: str) -> str:
    if not search_tokens(value):
        raise ValueError("查询文本没有可检索的内容")
    return value.strip()


class OpenSearchIn(BaseModel):
    """召回接口的请求（设计文档第 21 章）：只有 query。查哪些知识库由密钥决定，怎么查、返回多少条由知识库设置决定。"""

    model_config = ConfigDict(json_schema_extra={"example": {"query": "划线机卡料怎么处理"}})

    query: str = Field(min_length=1, max_length=2000, description="要问的问题")

    @model_validator(mode="before")
    @classmethod
    def _only_query(cls, data: Any) -> Any:
        # 不悄悄忽略多余的字段：调用方以为在限定知识库，实际却查了全部，比报错更危险
        if isinstance(data, dict):
            extra = sorted(k for k in data if k != "query")
            if extra:
                raise ValueError(f"召回接口只接受 query 一个字段，不再支持：{'、'.join(extra)}")
        return data

    @field_validator("query")
    @classmethod
    def _check_query(cls, value: str) -> str:
        return _clean_query(value)


class SearchIn(BaseModel):
    """检索的完整参数：管理界面的召回测试使用；召回接口的请求换算成它（只有 query，其余取默认值）。"""

    query: str = Field(min_length=1, max_length=2000, description="查询文本")
    kb_ids: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_KBS,
        description="要检索的知识库，1 到 20 个。不传表示这把密钥能访问的全部知识库（超过 20 个时报错）",
    )
    mode: Literal["vector", "keyword", "hybrid"] = Field(
        default="hybrid", description="vector 向量检索，keyword 关键字检索，hybrid 两路融合"
    )
    top_k: int | None = Field(
        default=None,
        ge=1,
        le=MAX_TOP_K,
        deprecated=True,
        description="已废弃，会被忽略：返回多少条由各知识库的「召回数量」「返回数量」设置决定（2026-12-08 起）",
    )
    score_threshold: float | None = Field(
        default=None, ge=-1, le=1, description="只在 vector 模式下有效：丢弃余弦相似度低于该值的结果"
    )
    filter: SearchFilter | None = None
    rerank: bool = Field(
        default=True,
        description="知识库设置了重排序模型时，先召回候选再用它重新排序；传 false 跳过重排序",
    )
    trace_id: str | None = Field(
        default=None,
        description="调用方自己的追踪号（如对话 ID），1 到 128 个字符，只允许字母、数字和 _ . : -；"
        "平台原样保存在检索记录里，可按它搜索",
    )

    @field_validator("trace_id")
    @classmethod
    def _check_trace_id(cls, value: str | None) -> str | None:
        if value is not None and not _TRACE_ID.match(value):
            raise ValueError("trace_id 为 1 到 128 个字符，只允许字母、数字和 _ . : -")
        return value

    @field_validator("query")
    @classmethod
    def _check_query(cls, value: str) -> str:
        return _clean_query(value)

    @field_validator("kb_ids")
    @classmethod
    def _check_kb_ids(cls, value: list[str] | None) -> list[str] | None:
        # 格式不对的 ID 不在这里报错：它们会在权限判定时和「不存在」一样被拒绝
        return None if value is None else list(dict.fromkeys(value))


class UserSearchIn(BaseModel):
    """用户凭证检索的请求（设计文档 25.5 节）：门户的助手用用户本人的登录凭证在指定的知识库里检索。"""

    query: str = Field(min_length=1, max_length=2000, description="查询文本")
    kb_ids: list[str] = Field(
        min_length=1,
        max_length=MAX_KBS,
        description="要检索的知识库，1 到 20 个。没有只读权限或不存在的会被剔除并在 skipped 中说明，不报错；"
        "一个可查的都没有时返回 403 KB_FORBIDDEN",
    )
    source: str | None = Field(
        default=None, max_length=32, pattern=r"^[a-z][a-z0-9_-]*$", description="调用来源，如 portal"
    )
    assistant_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="门户的助手编号")
    conversation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="门户的会话编号")

    @field_validator("query")
    @classmethod
    def _check_query(cls, value: str) -> str:
        return _clean_query(value)

    @field_validator("kb_ids")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class MatchedChild(BaseModel):
    chunk_id: str
    seq: int = Field(description="子段在所属父段内的序号")
    content: str
    score: float


class SearchHit(BaseModel):
    chunk_id: str
    kb_id: str
    kb_name: str
    doc_id: str
    doc_name: str
    seq: int = Field(description="切片在文档中的序号，可用于取相邻切片")
    content: str
    score: float
    metadata: dict[str, Any] = Field(
        description="自定义标签 tags；旧版本切分的切片还可能有 heading_path、page"
    )
    matched_children: list[MatchedChild] = Field(
        default_factory=list,
        description="父子分段的库：这条结果是父段，这里是本次命中的子段，按分数从高到低。通用切片为空",
    )


class SkippedKb(BaseModel):
    kb_id: str
    kb_name: str
    reason: str


class SearchOut(BaseModel):
    retrieval_id: str = Field(default="", description="这次检索的记录编号，可在管理界面查看检索过程")
    mode: str
    score_type: Literal["cosine", "bm25", "rrf", "rerank"] = Field(
        description="score 的含义：cosine 余弦相似度；bm25 关键字相关度；rrf 按名次融合的分数；"
        "rerank 重排序模型给出的相关度。cosine 和 rerank 可以跨请求比较"
    )
    reranked: bool = Field(default=False, description="这次结果是否经过了重排序")
    took_ms: int
    results: list[SearchHit]
    kb_ids: list[str] = Field(default_factory=list, description="实际检索了哪些知识库")
    skipped: list[SkippedKb] = Field(
        default_factory=list,
        description="未指定知识库时（或门户检索时）跳过的知识库及原因：暂时不能检索、不存在或没有权限",
    )
    warnings: list[str] = Field(
        default_factory=list, description="不影响返回结果的问题，例如重排序模型暂时不可用、本次没有重排序"
    )


class OpenKbOut(BaseModel):
    id: str
    name: str
    description: str
    my_level: str
    document_count: int


class OpenChunkOut(BaseModel):
    chunk_id: str
    parent_id: str | None = Field(default=None, description="子段所属的父段；父段和通用切片为空")
    kb_id: str
    doc_id: str
    doc_name: str
    seq: int
    content: str
    metadata: dict[str, Any]


class NeighborsOut(BaseModel):
    before: list[OpenChunkOut]
    chunk: OpenChunkOut
    after: list[OpenChunkOut]
