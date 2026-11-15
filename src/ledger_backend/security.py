"""密码哈希与登录令牌工具。

- 密码：bcrypt 哈希保存，永不落明文；bcrypt 只取前 72 字节。
- 令牌：secrets 生成随机不透明串，只在登录响应中出现一次；
  数据库只保存它的 SHA-256 哈希，即使库被看到也无法还原令牌。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt

from .config import SESSION_TTL_MINUTES

_BCRYPT_MAX_BYTES = 72
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(
        password.encode("utf-8")[:_BCRYPT_MAX_BYTES], bcrypt.gensalt()
    ).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            password.encode("utf-8")[:_BCRYPT_MAX_BYTES], password_hash.encode("utf-8")
        )
    except ValueError:
        # 库里存的不是合法 bcrypt 串，按校验失败处理
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def format_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(_TIME_FORMAT)


def utc_now() -> datetime:
    return datetime.now(UTC)


def session_expires_at() -> str:
    return format_time(utc_now() + timedelta(minutes=SESSION_TTL_MINUTES))


def is_expired(expires_at: str) -> bool:
    try:
        deadline = datetime.strptime(expires_at, _TIME_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return True
    return deadline <= utc_now()
