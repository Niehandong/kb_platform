"""登录、当前账号、修改密码、自己的密钥。"""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import select

from auth_app.audit.service import log_operation
from auth_app.auth import keys, sessions
from auth_app.auth.capabilities import account_out
from auth_app.auth.deps import CurrentAccount, Db, LoginAccount, SessionId
from auth_app.auth.models import ACCOUNT_PERSON, STATUS_ACTIVE, Account
from auth_app.auth.schemas import (
    AccountOut,
    ChangePasswordIn,
    KeyCreateIn,
    KeyCreateOut,
    KeyOut,
    KeySecretOut,
    KeyUpdateIn,
    LoginIn,
    LoginOut,
)
from auth_app.auth.security import hash_password, verify_password
from auth_app.common.clients import get_redis
from auth_app.common.errors import AppError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["登录与个人"])

MAX_LOGIN_FAILURES = 5
LOCK_SECONDS = 600
# 账号不存在时也做一次同样耗时的校验，避免通过响应时间判断登录名是否存在
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def _failure_key(username: str) -> str:
    return f"kb:login_fail:{username.lower()}"


def _failure_count(username: str) -> int:
    try:
        return int(get_redis().get(_failure_key(username)) or 0)
    except Exception as exc:
        logger.warning("读取登录失败次数出错，本次不做锁定判断：%s", exc)
        return 0


def _record_failure(username: str) -> None:
    try:
        pipe = get_redis().pipeline()
        pipe.incr(_failure_key(username))
        pipe.expire(_failure_key(username), LOCK_SECONDS)
        pipe.execute()
    except Exception as exc:
        logger.warning("记录登录失败次数出错：%s", exc)


def _clear_failures(username: str) -> None:
    try:
        get_redis().delete(_failure_key(username))
    except Exception as exc:
        logger.warning("清除登录失败次数出错：%s", exc)


@router.post("/auth/login", response_model=LoginOut, summary="账号密码登录")
def login(body: LoginIn, db: Db) -> LoginOut:
    username = body.username.strip()
    if _failure_count(username) >= MAX_LOGIN_FAILURES:
        raise AppError(
            429, "LOGIN_LOCKED", f"连续输错 {MAX_LOGIN_FAILURES} 次，请 {LOCK_SECONDS // 60} 分钟后再试"
        )

    account = db.scalar(select(Account).where(Account.username == username))
    can_login = account is not None and account.account_type == ACCOUNT_PERSON
    password_ok = verify_password(body.password, account.password_hash if can_login else _DUMMY_HASH)
    if not (can_login and password_ok):
        _record_failure(username)
        logger.info("登录失败：%s", username)
        raise AppError(401, "LOGIN_FAILED", "登录名或密码不正确")
    assert account is not None
    if account.status != STATUS_ACTIVE:
        raise AppError(403, "ACCOUNT_DISABLED", "账号已停用，请联系平台管理员")

    _clear_failures(username)
    token, expires_at = sessions.create(account)
    account.last_login_at = datetime.now(UTC)
    db.commit()
    logger.info("登录成功：%s", username)
    return LoginOut(token=token, expires_at=expires_at, account=account_out(db, account))


@router.post("/auth/logout", summary="退出登录：当前凭证立即失效")
def logout(account: LoginAccount, sid: SessionId) -> dict:
    sessions.revoke(account.id, sid)
    return {"ok": True}


@router.get("/auth/me", response_model=AccountOut, summary="当前登录的账号")
def me(account: LoginAccount, db: Db) -> AccountOut:
    return account_out(db, account)


@router.post("/auth/change-password", response_model=LoginOut, summary="修改自己的密码")
def change_password(body: ChangePasswordIn, account: LoginAccount, db: Db) -> LoginOut:
    if not verify_password(body.old_password, account.password_hash):
        raise AppError(400, "WRONG_PASSWORD", "原密码不正确")
    if body.new_password == body.old_password:
        raise AppError(400, "INVALID_PARAM", "新密码不能与原密码相同")

    account.password_hash = hash_password(body.new_password)
    account.must_change_password = False
    log_operation(db, account.id, "auth.change_password", "account", account.id)
    db.commit()
    # 让这个账号此前的会话全部失效，再给当前会话签发一个新的
    sessions.revoke_account(account.id)
    token, expires_at = sessions.create(account)
    return LoginOut(token=token, expires_at=expires_at, account=account_out(db, account))


@router.get("/me/keys", response_model=list[KeyOut], summary="我的密钥列表")
def list_my_keys(account: CurrentAccount, db: Db) -> list:
    return keys.list_keys(db, account.id)


@router.post("/me/keys", response_model=KeyCreateOut, summary="创建我的密钥，明文只返回这一次")
def create_my_key(body: KeyCreateIn, account: CurrentAccount, db: Db) -> KeyCreateOut:
    return keys.create_key(db, owner=account, operator=account, body=body)


@router.patch(
    "/me/keys/{key_id}", response_model=KeyOut, summary="修改我的密钥：名称、过期时间、限定范围、调用频率"
)
def update_my_key(key_id: str, body: KeyUpdateIn, account: CurrentAccount, db: Db):
    return keys.update_key(db, owner=account, key_id=key_id, operator=account, body=body)


@router.delete("/me/keys/{key_id}", summary="删除我的密钥：立即不能调用，列表里不再显示")
def delete_my_key(key_id: str, account: CurrentAccount, db: Db) -> dict:
    return keys.delete_key(db, owner_id=account.id, key_id=key_id, operator=account)


@router.get(
    "/me/keys/{key_id}/secret", response_model=KeySecretOut, summary="取回我的完整密钥用于复制，记操作日志"
)
def reveal_my_key(key_id: str, account: CurrentAccount, db: Db) -> KeySecretOut:
    return keys.reveal_key(db, owner_id=account.id, key_id=key_id, operator=account)
