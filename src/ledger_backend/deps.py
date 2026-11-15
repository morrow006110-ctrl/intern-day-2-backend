"""公共依赖：从请求头解析登录凭证并校验会话。"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from . import security
from .db import get_conn

UNAUTHORIZED_DETAIL = "未登录或登录已失效"


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=UNAUTHORIZED_DETAIL,
        headers={"WWW-Authenticate": "Bearer"},
    )


def extract_token(authorization: str | None) -> str:
    if not authorization:
        raise unauthorized()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthorized()
    return token.strip()


def current_user(authorization: Annotated[str | None, Header()] = None) -> sqlite3.Row:
    """校验凭证并返回当前用户；未携带/伪造/过期/已退出统一 401。"""
    token_hash = security.hash_token(extract_token(authorization))
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, s.expires_at
            FROM sessions AS s
            JOIN users AS u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or security.is_expired(row["expires_at"]):
            # 顺带清理已失效的会话
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            raise unauthorized()
    return row


CurrentUser = Annotated[sqlite3.Row, Depends(current_user)]
