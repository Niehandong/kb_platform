"""用平台密钥加密保存敏感字段，数据库里只存密文。

不同用途各自派生加密密钥（purpose），一种用途的密文不能用另一种解开。
模型连接的 API Key 和平台密钥原文（设计文档第 23 章）都用它。
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from auth_app.config import get_settings


def _fernet(purpose: str) -> Fernet:
    secret = get_settings().resolve_secret_key().encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(purpose.encode() + b":" + secret).digest()))


def encrypt(plain: str, purpose: str) -> str:
    return _fernet(purpose).encrypt(plain.encode()).decode()


def decrypt(token: str, purpose: str) -> str:
    """解不开时抛出 InvalidToken（通常是平台密钥被更换过）。"""
    return _fernet(purpose).decrypt(token.encode()).decode()


__all__ = ["InvalidToken", "decrypt", "encrypt"]
