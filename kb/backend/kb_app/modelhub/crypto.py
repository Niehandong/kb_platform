"""模型连接密钥的加密保存。用平台密钥派生加密密钥，数据库里只存密文。"""

from kb_app.common import crypto

_PURPOSE = "model-provider"


def encrypt(plain: str) -> str:
    return crypto.encrypt(plain, _PURPOSE)


def decrypt(token: str) -> str:
    try:
        return crypto.decrypt(token, _PURPOSE)
    except crypto.InvalidToken as exc:
        raise ValueError("模型连接的密钥无法解密，可能是平台密钥被更换过，请重新填写连接密钥") from exc


def hint(plain: str) -> str:
    return plain[:6] + "…" if len(plain) > 6 else "…"
