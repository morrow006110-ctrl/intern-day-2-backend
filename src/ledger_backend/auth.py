"""登录鉴权接口：注册、登录、当前用户、退出。"""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Response, status

from . import security
from .db import get_conn
from .deps import CurrentUser, extract_token, unauthorized
from .schemas import LoginRequest, LoginResponse, RegisterRequest, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

_DUPLICATE_USERNAME = "该账号已被注册，请换一个"


def _issue_session(conn: sqlite3.Connection, user_id: int, now: str) -> str:
    """清掉过期会话后新建一条，返回明文令牌（库里只存哈希）。"""
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))

    token = security.new_token()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (security.hash_token(token), user_id, security.session_expires_at(), now),
    )
    return token


@router.post(
    "/register",
    response_model=LoginResponse,
    status_code=status.HTTP_201_CREATED,
    summary="注册账号（成功后直接登录）",
)
def register(payload: RegisterRequest) -> LoginResponse:
    password_hash = security.hash_password(payload.password)
    display_name = payload.display_name or payload.username
    now = security.format_time(security.utc_now())

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (payload.username,)
        ).fetchone()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_USERNAME
            )

        try:
            cursor = conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (payload.username, display_name, password_hash, now),
            )
        except sqlite3.IntegrityError as exc:
            # 并发注册撞上 username 唯一约束：先查后插之间的窗口
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_USERNAME
            ) from exc

        user_id = int(cursor.lastrowid)
        token = _issue_session(conn, user_id, now)

    return LoginResponse(
        token=token,
        user=UserOut(
            id=user_id, username=payload.username, display_name=display_name
        ),
    )


@router.post("/login", response_model=LoginResponse, summary="账号密码登录")
def login(payload: LoginRequest) -> LoginResponse:
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, display_name, password_hash FROM users WHERE username = ?",
            (payload.username,),
        ).fetchone()

        # 账号不存在与密码错误使用同一条提示，避免暴露账号是否存在
        if user is None or not security.verify_password(
            payload.password, user["password_hash"]
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="账号或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )

        now = security.format_time(security.utc_now())
        token = _issue_session(conn, user["id"], now)

    return LoginResponse(
        token=token,
        user=UserOut(
            id=user["id"], username=user["username"], display_name=user["display_name"]
        ),
    )


@router.get("/me", response_model=UserOut, summary="获取当前用户（需登录）")
def read_me(user: CurrentUser) -> UserOut:
    return UserOut(
        id=user["id"], username=user["username"], display_name=user["display_name"]
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="退出登录（需登录）")
def logout(authorization: Annotated[str | None, Header()] = None) -> Response:
    token_hash = security.hash_token(extract_token(authorization))
    with get_conn() as conn:
        deleted = conn.execute(
            "DELETE FROM sessions WHERE token_hash = ?", (token_hash,)
        ).rowcount
    if deleted == 0:
        raise unauthorized()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
