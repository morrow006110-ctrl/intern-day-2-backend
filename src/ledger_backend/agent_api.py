"""把 Agent 通过官方 Python AG-UI 适配暴露成 FastAPI 接口。

接口：POST /agent（路径与鉴权方式同时写进 README）
- 鉴权复用第二天的 deps.current_user：未登录、伪造、过期、已退出一律 401，不建立事件流。
- 鉴权通过后把用户写入请求上下文，供只读工具取数；模型拿不到也改不了这个身份。

说明：适配层要求显式声明授权范围，否则注册时就抛 ValueError。这里用
authorization_scope_resolver，一个函数同时完成三件事：校验凭证、写入请求上下文、
返回该用户的授权范围（用于会话快照隔离）。比单独再挂一个 dependencies 少一次查库。
"""

from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from agent_framework_ag_ui import add_agent_framework_fastapi_endpoint

from .agent import bind_current_user, build_agent
from .deps import CurrentUser

AGENT_PATH = "/agent"

AGENT_SCOPE_PREFIX = "ledger:user:"

EMPTY_MESSAGES_DETAIL = "messages 中至少需要一条 role 为 user 且内容非空的消息"


def _has_user_message(raw: bytes) -> bool:
    """请求体里是否存在一条内容非空的用户消息。

    解析失败时返回 True，交给适配层按它自己的规则报错，不在这一层抢答。
    """
    try:
        payload = json.loads(raw or b"{}")
    except (UnicodeDecodeError, ValueError):
        return True
    if not isinstance(payload, dict):
        return True

    messages = payload.get("messages")
    if not isinstance(messages, list):
        return False

    for message in messages:
        if not isinstance(message, dict):
            continue
        if str(message.get("role") or "") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return True
        if isinstance(content, list) and content:
            return True
    return False


async def reject_empty_agent_request(request: Request, call_next):
    """空消息直接返回 400 JSON，不建立事件流。

    适配层对空 messages 返回 200 且不带任何事件，客户端收不到内容也不知道已结束，
    只能一直等。这里提前拦掉，给出可读的错误。

    未带 Authorization 的请求不在此处理：仍交给鉴权返回 401，
    未认证请求不该先看到参数校验细节。
    """
    if (
        request.method == "POST"
        and request.url.path == AGENT_PATH
        and request.headers.get("authorization")
    ):
        body = await request.body()
        if not _has_user_message(body):
            return JSONResponse(
                status_code=400, content={"detail": EMPTY_MESSAGES_DETAIL}
            )
    return await call_next(request)


async def resolve_agent_scope(user: CurrentUser) -> str:
    """校验登录、写入请求上下文，并返回本用户的授权范围。

    必须是 async：同步依赖会被 FastAPI 丢到线程池执行，线程池里写的 ContextVar
    不会回到请求所在的任务，工具就取不到当前用户。
    """
    user_id = int(user["id"])
    bind_current_user(user_id)
    return f"{AGENT_SCOPE_PREFIX}{user_id}"


def mount_agent(app: FastAPI) -> None:
    """注册 AG-UI 端点。回复以 SSE 事件流返回，不是一次性 JSON。"""
    app.middleware("http")(reject_empty_agent_request)
    add_agent_framework_fastapi_endpoint(
        app,
        build_agent(),
        AGENT_PATH,
        authorization_scope_resolver=resolve_agent_scope,
    )
