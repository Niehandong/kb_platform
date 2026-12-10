"""业务服务登记的模块（设计文档 20.4 节）。

业务服务启动时把模块名、标题、声明的能力和资源类型登记到 auth_module。配置 MODULES 决定哪些模块启用：
只有启用了的模块，它的能力、资源类型才出现在界面上，也才参与权限判定。认证模块自己总是启用。
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from auth_app.auth.models import AuthModule
from auth_app.config import get_settings

AUTH_MODULE = ("auth", "认证")


@dataclass(frozen=True)
class Capability:
    code: str
    label: str
    default_for_person: bool = True


@dataclass(frozen=True)
class ResourceType:
    type: str
    label: str


def enabled_names() -> list[str]:
    configured = [n.strip() for n in get_settings().MODULES.split(",") if n.strip()]
    return [n for n in dict.fromkeys(configured) if n != AUTH_MODULE[0]]


def enabled_modules(db: Session) -> list[AuthModule]:
    """已启用且已登记的业务模块，按配置里的顺序。"""
    names = enabled_names()
    found = {m.name: m for m in db.scalars(select(AuthModule).where(AuthModule.name.in_(names)))}
    return [found[n] for n in names if n in found]


def capabilities(db: Session) -> list[Capability]:
    return [
        Capability(c["code"], c["label"], bool(c.get("default_for_person", True)))
        for m in enabled_modules(db)
        for c in m.capabilities or []
    ]


def resource_types(db: Session) -> list[ResourceType]:
    return [ResourceType(r["type"], r["label"]) for m in enabled_modules(db) for r in m.resource_types or []]


def resource_type(db: Session, type_: str) -> ResourceType | None:
    return next((r for r in resource_types(db) if r.type == type_), None)


def register(
    db: Session, name: str, title: str, caps: list[dict[str, Any]], types: list[dict[str, Any]]
) -> None:
    """登记或更新一个模块。不提交。"""
    module = db.get(AuthModule, name)
    if module is None:
        module = AuthModule(name=name)
        db.add(module)
    module.title = title
    module.capabilities = caps
    module.resource_types = types
    db.flush()
