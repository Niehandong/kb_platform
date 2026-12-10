"""认证服务的内部接口（设计文档 20.5 节），只给其他服务调用。

nginx 不转发 /internal/，外部访问不到；请求还必须带 X-Internal-Token。
业务服务通过 kb_app.authclient 调用这些接口，自己不读认证服务的数据表。
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import select

from auth_app.auth import access, capabilities, grants, modules, resources
from auth_app.auth.deps import Db, key_caller, login_account
from auth_app.auth.keys import key_scopes
from auth_app.auth.models import Account, ApiKey, ResourceGrant
from auth_app.common import internal
from auth_app.common.errors import AppError


def _require_internal(token: Annotated[str | None, Header(alias=internal.HEADER)] = None) -> None:
    if not internal.is_valid(token):
        raise AppError(401, "INVALID_INTERNAL_TOKEN", "内部接口凭证无效")


router = APIRouter(prefix="/internal/auth", tags=["内部接口"], dependencies=[Depends(_require_internal)])


class Identity(BaseModel):
    id: str
    username: str
    display_name: str
    account_type: str
    is_admin: bool
    must_change_password: bool


def _identity(account: Account) -> Identity:
    return Identity(
        id=account.id,
        username=account.username,
        display_name=account.display_name,
        account_type=account.account_type,
        is_admin=account.is_admin,
        must_change_password=account.must_change_password,
    )


def _account(db: Db, account_id: str) -> Account:
    account = db.get(Account, account_id)
    if account is None:
        raise AppError(404, "NOT_FOUND", "账号不存在")
    return account


# ---------- 身份 ----------


class TokenIn(BaseModel):
    token: str


@router.post("/verify/token", response_model=Identity, summary="校验登录凭证")
def verify_token(body: TokenIn, db: Db) -> Identity:
    cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=body.token)
    return _identity(login_account(cred, db))


class KeyIn(BaseModel):
    key: str


class KeyInfo(BaseModel):
    id: str
    name: str


class KeyIdentity(BaseModel):
    account: Identity
    key: KeyInfo
    scopes: dict[str, list[str]] | None = Field(description="限定的资源；为空表示不限定")


@router.post("/verify/key", response_model=KeyIdentity, summary="校验密钥，同时做频率限制、更新最近使用时间")
def verify_key(body: KeyIn, db: Db) -> KeyIdentity:
    caller = key_caller(HTTPAuthorizationCredentials(scheme="Bearer", credentials=body.key), db)
    return KeyIdentity(
        account=_identity(caller.account),
        key=KeyInfo(id=caller.key.id, name=caller.key.name),
        scopes=caller.scopes,
    )


# ---------- 权限 ----------


class LevelsIn(BaseModel):
    account_id: str
    resource_type: str
    resource_ids: list[str] | None = Field(default=None, description="为空表示这类资源的全部")
    key_id: str | None = Field(default=None, description="用密钥调用时给出，结果再与密钥的限定范围取交集")


class LevelsOut(BaseModel):
    levels: dict[str, str]


@router.post("/levels", response_model=LevelsOut, summary="账号或密钥在一批资源上的档位")
def levels(body: LevelsIn, db: Db) -> LevelsOut:
    account = _account(db, body.account_id)
    ids: Any = body.resource_ids
    if body.key_id:
        key = db.get(ApiKey, body.key_id)
        if key is None or key.account_id != account.id:
            raise AppError(404, "NOT_FOUND", "密钥不存在")
        scopes = key_scopes(db, key)
        if scopes is not None:
            allowed = set(scopes.get(body.resource_type, []))
            ids = allowed if ids is None else allowed.intersection(ids)
            if not ids:
                return LevelsOut(levels={})
    return LevelsOut(levels=access.levels(db, account, body.resource_type, ids))


class CapabilityIn(BaseModel):
    account_id: str
    code: str


class CapabilityOut(BaseModel):
    allowed: bool


@router.post("/capability", response_model=CapabilityOut, summary="账号有没有某项能力")
def capability(body: CapabilityIn, db: Db) -> CapabilityOut:
    return CapabilityOut(allowed=capabilities.has_capability(db, _account(db, body.account_id), body.code))


class NamesIn(BaseModel):
    account_ids: list[str] = Field(default_factory=list)
    key_ids: list[str] = Field(default_factory=list)


class NamesOut(BaseModel):
    accounts: dict[str, str] = Field(description="账号编号到「显示名称（登录名）」；已不存在的不出现")
    keys: dict[str, str] = Field(description="密钥编号到名称；已删除的不出现")


@router.post("/names", response_model=NamesOut, summary="账号、密钥编号换成显示名称")
def names(body: NamesIn, db: Db) -> NamesOut:
    accounts: dict[str, str] = {}
    if body.account_ids:
        accounts = {
            a.id: f"{a.display_name}（{a.username}）"
            for a in db.scalars(select(Account).where(Account.id.in_(set(body.account_ids))))
        }
    keys: dict[str, str] = {}
    if body.key_ids:
        keys = dict(db.execute(select(ApiKey.id, ApiKey.name).where(ApiKey.id.in_(set(body.key_ids)))).all())
    return NamesOut(accounts=accounts, keys=keys)


# ---------- 模块与资源的登记 ----------


class CapabilityDecl(BaseModel):
    code: str
    label: str
    default_for_person: bool = True


class ResourceTypeDecl(BaseModel):
    type: str
    label: str


class ModuleIn(BaseModel):
    title: str
    capabilities: list[CapabilityDecl] = Field(default_factory=list)
    resource_types: list[ResourceTypeDecl] = Field(default_factory=list)


@router.put("/modules/{name}", summary="登记模块：标题、声明的能力和资源类型")
def register_module(name: str, body: ModuleIn, db: Db) -> dict:
    modules.register(
        db,
        name,
        body.title,
        [c.model_dump() for c in body.capabilities],
        [r.model_dump() for r in body.resource_types],
    )
    db.commit()
    return {"ok": True}


class ResourceIn(BaseModel):
    name: str
    is_public: bool = False


class ResourceItem(ResourceIn):
    id: str


class ResourceListIn(BaseModel):
    items: list[ResourceItem]


@router.put("/resources/{resource_type}", summary="全量对账：登记清单里的全部资源，忘掉清单里没有的")
def sync_resources(resource_type: str, body: ResourceListIn, db: Db) -> dict:
    result = resources.sync_resources(db, resource_type, [(r.id, r.name, r.is_public) for r in body.items])
    db.commit()
    return result


@router.put("/resources/{resource_type}/{resource_id}", summary="登记或更新一个资源")
def put_resource(resource_type: str, resource_id: str, body: ResourceIn, db: Db) -> dict:
    resources.put_resource(db, resource_type, resource_id, body.name, body.is_public)
    db.commit()
    return {"ok": True}


@router.delete("/resources/{resource_type}/{resource_id}", summary="忘掉一个资源，同时清掉它的授权和密钥范围")
def forget_resource(resource_type: str, resource_id: str, db: Db) -> dict:
    resources.forget_resource(db, resource_type, resource_id)
    db.commit()
    return {"ok": True}


# ---------- 资源授权 ----------


class GrantInfo(BaseModel):
    id: str
    resource_type: str
    resource_id: str
    subject_type: str
    subject_id: str
    subject_name: str | None = Field(description="分组名或「显示名称（登录名）」；对象已不存在时为空")
    level: str
    created_at: datetime


def _grant_info(db: Db, grant: ResourceGrant, names: dict[tuple[str, str], str] | None = None) -> GrantInfo:
    if names is None:
        names = grants.subject_names(db, [grant])
    return GrantInfo(
        id=grant.id,
        resource_type=grant.resource_type,
        resource_id=grant.resource_id,
        subject_type=grant.subject_type,
        subject_id=grant.subject_id,
        subject_name=names.get((grant.subject_type, grant.subject_id)),
        level=grant.level,
        created_at=grant.created_at,
    )


@router.get("/grants", response_model=list[GrantInfo], summary="资源的授权列表")
def list_grants(resource_type: str, resource_id: str, db: Db) -> list[GrantInfo]:
    items = grants.list_grants(db, resource_type, resource_id)
    names_ = grants.subject_names(db, items)
    return [_grant_info(db, g, names_) for g in items]


class GrantPutIn(BaseModel):
    resource_type: str
    resource_id: str
    subject_type: str
    subject_id: str
    level: str
    operator_id: str
    check_subject: bool = True


class GrantPutOut(BaseModel):
    grant: GrantInfo
    before: str | None = Field(description="原来的档位；新授权时为空")


@router.put("/grants", response_model=GrantPutOut, summary="授权；对象已有授权时改为新的档位")
def put_grant(body: GrantPutIn, db: Db) -> GrantPutOut:
    grant, before = grants.put_grant(
        db,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        subject_type=body.subject_type,
        subject_id=body.subject_id,
        level=body.level,
        operator_id=body.operator_id,
        check_subject=body.check_subject,
    )
    db.commit()
    return GrantPutOut(grant=_grant_info(db, grant), before=before)


@router.delete("/grants/{grant_id}", response_model=GrantInfo, summary="取消授权，返回被取消的授权")
def delete_grant(grant_id: str, resource_type: str, resource_id: str, db: Db) -> GrantInfo:
    grant = grants.get_grant(db, resource_type, resource_id, grant_id)
    info = _grant_info(db, grant)
    grants.remove_grant(db, grant)
    db.commit()
    return info
