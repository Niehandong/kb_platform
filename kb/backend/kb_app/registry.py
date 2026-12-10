"""模块注册表。

业务服务（目前是知识库 kb，以后是聊天等）里的模块按配置 MODULES 启用。认证是独立的服务（设计文档第 20 章），
不在这里。每个业务模块在自己目录下的 module.py 里定义一个 MODULE，声明它的接口、能力、资源类型，
以及需要平台配合的回调。能力和资源类型在服务启动时登记到认证服务；平台公共部分（运行状态、中断恢复、
每日维护、模型占用）只通过这里调用业务模块，不直接导入业务模块的代码。

新增一个模块：建目录、写 module.py、在 MODULES 里加上名字，前端在 src/modules 下加对应目录。
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from fastapi import APIRouter
from sqlalchemy.orm import Session

from kb_app.config import get_settings


@dataclass(frozen=True)
class Capability:
    """账号层面的能力，例如「创建知识库」。管理员在账号页勾选；没有设置过时取默认值。"""

    code: str
    label: str
    default_for_person: bool = True


@dataclass(frozen=True)
class ResourceType:
    """可以授权、可以被密钥限定范围的一类资源，例如知识库。权限由认证服务判定（设计文档 20.4 节）。

    list_all(db)：这类资源的完整清单 [(编号, 名称, 是否公开)]，服务启动时用来与认证服务全量对账。
    资源新建、改名、改公开、删除时，由模块自己调用 kb_app.authclient 立即同步。
    """

    type: str
    label: str
    list_all: Callable[[Session], list[tuple[str, str, bool]]]


@dataclass(frozen=True)
class StatusItem:
    label: str
    value: int


@dataclass
class Module:
    name: str
    title: str
    # (路由, 前缀)，前缀是 /api/v1（管理界面，登录凭证）或 /open/v1（对外，密钥）
    routers: list[tuple[APIRouter, str]] = field(default_factory=list)
    capabilities: list[Capability] = field(default_factory=list)
    resource_types: list[ResourceType] = field(default_factory=list)
    # 接口进程启动时执行（建表之后），例如补齐历史数据
    on_startup: Callable[[], None] | None = None
    # 把中断的后台任务重新入队，返回 {任务名: [对象编号]}
    recover: Callable[[], dict[str, list[str]]] | None = None
    # 系统状态页的计数与告警：返回（计数列表，告警文字列表）
    status: Callable[[Session], tuple[list[StatusItem], list[str]]] | None = None
    # 每日维护，返回一句结果说明
    daily: Callable[[], str] | None = None
    # 模型占用：{向量模型编号: 使用它的对象个数}，用于阻止删除仍在使用的模型
    model_usage: Callable[[Session, list[str]], dict[str, int]] | None = None
    # 任务名到中文名，供系统状态页显示
    job_names: dict[str, str] = field(default_factory=dict)


# 由其他服务提供的模块：写在 MODULES 里（认证服务据此启用它们），知识库服务不加载
OTHER_SERVICES = {"auth", "portal"}


def enabled_names() -> list[str]:
    configured = [n.strip() for n in get_settings().MODULES.split(",") if n.strip()]
    return [n for n in dict.fromkeys(configured) if n not in OTHER_SERVICES]


@lru_cache
def _load(name: str) -> Module:
    try:
        module = importlib.import_module(f"kb_app.{name}.module").MODULE
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"MODULES 里的模块 {name} 不存在") from exc
    if module.name != name:
        raise RuntimeError(f"模块目录 {name} 声明的名字是 {module.name}")
    return module


def modules() -> list[Module]:
    """已启用的业务模块。"""
    return [_load(n) for n in enabled_names()]


def is_enabled(name: str) -> bool:
    return name in enabled_names()


def capabilities() -> list[Capability]:
    return [c for m in modules() for c in m.capabilities]


def resource_type(type_: str) -> ResourceType | None:
    for m in modules():
        for r in m.resource_types:
            if r.type == type_:
                return r
    return None


def resource_types() -> list[ResourceType]:
    return [r for m in modules() for r in m.resource_types]
