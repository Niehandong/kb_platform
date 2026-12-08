"""把文件转出来的文字切成切片。两种方式，与 Dify 一致（设计文档第 22 章）：

- 通用分段 general：按分隔符切开，一段一片，不合并；超长的段在句子边界细切，相邻片段重叠。
- 父子分段 parent_child：按父段分隔符切出父段，再在父段内按子段分隔符切出子段；都不重叠。
  检索时用子段匹配，返回父段。
"""

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

# 任何切片都不超过这个字数（Milvus 字段长度与向量模型输入长度的共同上限）
HARD_MAX_CHARS = 4000
# 一份文档的切片总数上限，父段和子段都算
MAX_CHUNKS_PER_DOCUMENT = 20000

GENERAL = "general"
PARENT_CHILD = "parent_child"

# 句子边界：中文句末标点或换行之后；英文句末标点后跟空白时，在空白之后断开（空白留在前一句末尾，不丢字）
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？；\n])|(?<=[.!?;]\s)")
_HAS_CONTENT = re.compile(r"[0-9A-Za-z一-鿿]")
# 看不见的字符：零宽字符、BOM，以及除换行、制表符以外的控制字符
_INVISIBLE = re.compile(r"[​-‍⁠﻿\x00-\x08\x0b-\x1f\x7f]")
# 连续两个以上的空格、制表符、全角空格
_SPACES = re.compile(r"[ \t　]{2,}")

# 各方式下参数的默认值
_DEFAULTS: dict[str, dict[str, Any]] = {
    GENERAL: {"separator": "\n\n", "max_length": 500, "overlap": 50},
    PARENT_CHILD: {"separator": "\n\n", "max_length": 1000, "child_separator": "\n", "child_max_length": 200},
}


class ChunkConfig(BaseModel):
    """切分设置。知识库保存一份默认值；上传、重新切分时可以改参数，但不能换方式。"""

    mode: Literal["general", "parent_child"] = Field(
        default=GENERAL, description="general 通用分段；parent_child 父子分段。建库时选定，之后不能改"
    )
    separator: str = Field(
        default="\n\n", min_length=1, max_length=100, description="分隔符（父子分段时是父段分隔符）；可写 \\n 表示换行"
    )
    max_length: int = Field(
        default=500, ge=100, le=HARD_MAX_CHARS, description="每片最大字数（父子分段时是父段最大字数）"
    )
    overlap: int = Field(default=50, ge=0, le=1000, description="通用分段细切超长段时，相邻片段重叠的字数")
    child_separator: str = Field(default="\n", min_length=1, max_length=100, description="父子分段的子段分隔符")
    child_max_length: int = Field(default=200, ge=50, le=HARD_MAX_CHARS, description="父子分段的子段最大字数")

    @model_validator(mode="before")
    @classmethod
    def _fill_defaults(cls, data: Any) -> Any:
        """指定了方式时，没给的参数按这种方式取默认值：父子分段的父段默认 1000 字，通用分段默认 500 字。

        没指定方式时不填，留给 with_mode 按知识库的方式补齐。
        """
        if isinstance(data, dict) and "mode" in data:
            return {**_DEFAULTS.get(data["mode"], {}), **data}
        return data

    @model_validator(mode="after")
    def _check(self) -> "ChunkConfig":
        if self.mode == GENERAL and self.overlap > self.max_length // 2:
            raise ValueError("重叠字数不能超过最大长度的一半")
        if self.mode == PARENT_CHILD and self.child_max_length > self.max_length:
            raise ValueError("子段最大长度不能超过父段最大长度")
        return self

    def stored(self) -> dict[str, Any]:
        """存进数据库的样子：只保留这种方式用得到的参数。"""
        keys = ["mode", *_DEFAULTS[self.mode]]
        return {k: v for k, v in self.model_dump().items() if k in keys}


class ChunkModeLocked(ValueError):
    """切分方式在建库时选定，之后不能改。"""


def with_mode(config: ChunkConfig, mode: str) -> ChunkConfig:
    """按知识库的切分方式确定最终设置：没写方式的补上知识库的方式，写了不同方式的拒绝。"""
    if "mode" not in config.model_fields_set:
        return ChunkConfig.model_validate({**config.model_dump(exclude_unset=True), "mode": mode})
    if config.mode != mode:
        raise ChunkModeLocked(f"知识库的切分方式是「{MODE_LABELS[mode]}」，建库后不能改")
    return config


MODE_LABELS = {GENERAL: "通用分段", PARENT_CHILD: "父子分段"}


@dataclass
class Draft:
    """切分结果。通用分段时 children 为空；父子分段时 content 是父段，children 是它的子段。"""

    content: str
    children: list[str] = field(default_factory=list)


class ChunkingError(Exception):
    """切分失败。message 会原样显示给操作者。"""


def real_separator(separator: str) -> str:
    return separator.replace("\\n", "\n").replace("\\t", "\t")


def clean_text(text: str) -> str:
    """去掉看不见的字符，连续空格压成一个。换行不动。"""
    return _SPACES.sub(" ", _INVISIBLE.sub("", text))


def chunk_text(text: str, config: ChunkConfig) -> list[Draft]:
    text = clean_text(text)
    if config.mode == GENERAL:
        drafts = [Draft(p) for p in split_text(text, config.separator, config.max_length, config.overlap)]
    else:
        drafts = []
        for parent in split_text(text, config.separator, config.max_length):
            children = split_text(parent, config.child_separator, config.child_max_length)
            if children:
                drafts.append(Draft(parent, children))
    if not drafts:
        raise ChunkingError("切分后没有得到任何有内容的切片")
    total = sum(1 + len(d.children) for d in drafts)
    if total > MAX_CHUNKS_PER_DOCUMENT:
        raise ChunkingError(f"切片数量超过上限 {MAX_CHUNKS_PER_DOCUMENT}，请调大最大长度或拆分文件")
    return drafts


def split_text(text: str, separator: str, max_length: int, overlap: int = 0) -> list[str]:
    """按分隔符切开，一段一片；超长的段在句子边界细切。

    分隔符不是纯空白时（如「## query」）保留在它后面那一片的开头；纯空白的分隔符不保留。
    """
    separator = real_separator(separator)
    parts = text.split(separator)
    keep = separator if separator.strip() else ""
    pieces = [parts[0]] + [keep + p for p in parts[1:]]
    result: list[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece or piece == keep.strip():
            continue
        for p in split_long(piece, max_length, overlap):
            if _HAS_CONTENT.search(p):
                result.append(p)
    return result


def split_long(text: str, size: int, overlap: int = 0) -> list[str]:
    """把过长的文字切成不超过 size 的若干段。

    以整行为单位打包，表格行、列表项不会被切开；一行本身超长时才在这行里按句子切，
    一句也超长时只能硬切。相邻两段的重叠只取前一段末尾的整行或整句，不从词语中间开始。
    """
    if len(text) <= size:
        return [text]
    units: list[str] = []
    for line in text.splitlines(keepends=True):
        if len(line) <= size:
            units.append(line)
            continue
        for sentence in (x for x in _SENTENCE_SPLIT.split(line) if x):
            units.extend(sentence[i : i + size] for i in range(0, len(sentence), size))

    pieces: list[list[str]] = []
    current: list[str] = []
    length = 0
    for unit in units:
        if current and length + len(unit) > size:
            pieces.append(current)
            current = _tail_units(current, overlap, size - len(unit))
            length = sum(len(u) for u in current)
        current.append(unit)
        length += len(unit)
    if current:
        pieces.append(current)
    return [p for p in ("".join(units).strip() for units in pieces) if p]


def _tail_units(units: list[str], overlap: int, room: int) -> list[str]:
    """前一段末尾不超过 overlap 字的整行或整句，作为下一段的开头；还要给下一个单元留出 room 的空间。"""
    tail: list[str] = []
    length = 0
    for unit in reversed(units):
        if length + len(unit) > min(overlap, room) or not unit.strip():
            break
        tail.insert(0, unit)
        length += len(unit)
    return tail
