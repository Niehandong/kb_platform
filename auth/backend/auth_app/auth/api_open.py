"""用密钥调用的接口（/open/v1）中与身份有关的部分。"""

from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field

from auth_app.auth.deps import Caller, Db
from auth_app.auth.keys import keys_out
from auth_app.auth.schemas import AccountBrief, ResourceBrief

router = APIRouter(tags=["对外接口"])


class KeyBrief(BaseModel):
    id: str
    name: str
    key_prefix: str
    expires_at: datetime | None
    rate_limit_per_minute: int | None
    scopes: dict[str, list[ResourceBrief]] | None = Field(
        description="限定的资源，按资源类型分组（如 kb 知识库）；为空表示不限定，等同所属账号的全部权限"
    )


class WhoAmI(AccountBrief):
    key: KeyBrief


@router.get(
    "/me",
    response_model=WhoAmI,
    summary="查看这把密钥代表的账号和它的限制，可用于验证密钥是否有效",
    description="能访问哪些知识库请用 GET /open/v1/knowledge-bases。",
)
def whoami(caller: Caller, db: Db) -> WhoAmI:
    info = keys_out(db, [caller.key])[0]
    return WhoAmI(
        **AccountBrief.model_validate(caller.account).model_dump(),
        key=KeyBrief(**info.model_dump(include=set(KeyBrief.model_fields))),
    )
