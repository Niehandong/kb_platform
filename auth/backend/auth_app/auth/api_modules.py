"""已启用模块的说明，供管理界面生成菜单、能力开关和密钥范围的选项。

业务模块由各业务服务启动时登记（auth_app.auth.modules），配置 MODULES 决定启用哪些；认证模块总在最前。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from auth_app.auth import modules
from auth_app.auth.deps import CurrentAccount, Db

router = APIRouter(tags=["平台"])


class CapabilityOut(BaseModel):
    code: str
    label: str
    default_for_person: bool


class ResourceTypeOut(BaseModel):
    type: str
    label: str


class ModuleOut(BaseModel):
    name: str
    title: str


class ModulesOut(BaseModel):
    modules: list[ModuleOut]
    capabilities: list[CapabilityOut]
    resource_types: list[ResourceTypeOut]


@router.get("/modules", response_model=ModulesOut, summary="已启用的模块、模块声明的能力和资源类型")
def list_modules(_: CurrentAccount, db: Db) -> ModulesOut:
    name, title = modules.AUTH_MODULE
    return ModulesOut(
        modules=[ModuleOut(name=name, title=title)]
        + [ModuleOut(name=m.name, title=m.title) for m in modules.enabled_modules(db)],
        capabilities=[
            CapabilityOut(code=c.code, label=c.label, default_for_person=c.default_for_person)
            for c in modules.capabilities(db)
        ],
        resource_types=[ResourceTypeOut(type=r.type, label=r.label) for r in modules.resource_types(db)],
    )
