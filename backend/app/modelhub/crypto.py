"""模型连接密钥的加密保存。用平台密钥派生加密密钥，数据库里只存密文。"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


def _fernet() -> Fernet:
    secret = get_settings().resolve_secret_key().encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"model-provider:" + secret).digest()))


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("模型连接的密钥无法解密，可能是平台密钥被更换过，请重新填写连接密钥") from exc


def hint(plain: str) -> str:
    return plain[:6] + "…" if len(plain) > 6 else "…"
