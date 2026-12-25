"""把 Agent 通过官方 Python AG-UI 适配暴露成 FastAPI 接口。

接口：POST /agent（路径与鉴权方式同时写进 README）
- 鉴权复用第二天的 deps.current_user：未登录、伪造、过期、已退出一律 401，不建立事件流。
- 鉴权通过后把用户写入请求上下文，供只读工具取数；模型拿不到也改不了这个身份。

说明：适配层要求显式声明授权范围，否则注册时就抛 ValueError。这里用
authorization_scope_resolver，一个函数同时完成三件事：校验凭证、写入请求上下文、
返回该用户的授权范围（用于会话快照隔离）。比单独再挂一个 dependencies 少一次查库。
"""

from __future__ import annotations

from fastapi import FastAPI

from agent_framework_ag_ui import add_agent_framework_fastapi_endpoint

from .agent import bind_current_user, build_agent
from .deps import CurrentUser

AGENT_PATH = "/agent"

AGENT_SCOPE_PREFIX = "ledger:user:"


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
    add_agent_framework_fastapi_endpoint(
        app,
        build_agent(),
        AGENT_PATH,
        authorization_scope_resolver=resolve_agent_scope,
    )
