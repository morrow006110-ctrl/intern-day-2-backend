"""记账本后端入口：注册路由与跨域配置。

接口文档见 http://localhost:8000/docs ，接口约定与登录状态方案见 README。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import activity, auth, conversations, records, reports, templates
from .activity_service import RuleError
from .agent_api import mount_agent
from .config import AGENT_MODEL_NAME, AGENT_MODEL_READY, CORS_ORIGINS
from .db import init_schema
from .queue import close_pool

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_schema()
    if AGENT_MODEL_READY:
        logger.info("Agent 模型已配置：%s", AGENT_MODEL_NAME)
    else:
        logger.warning(
            "Agent 模型未配置：POST /agent 可正常鉴权，但调用模型会返回 RUN_ERROR。"
            "请在本机 .env 设置 AGENT_MODEL_NAME 与 AGENT_MODEL_API_KEY"
        )
    yield
    # 关掉 Redis 连接池；worker 有独立的进程和连接，不受影响
    await close_pool()


app = FastAPI(title="Ledger API", version="0.3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(records.router)
app.include_router(activity.router)
app.include_router(templates.router)
app.include_router(conversations.router)
app.include_router(reports.router)


@app.exception_handler(RuleError)
async def rule_error_handler(_: Request, exc: RuleError) -> JSONResponse:
    """业务规则拒绝统一转成 {detail} 结构，前端与 Agent 都能直接读到原因。"""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

# Agent 对话接口：POST /agent，AG-UI 事件流；鉴权在 agent_api 内部挂载
mount_agent(app)


@app.get("/health", tags=["health"], summary="健康检查（免登录）")
def health() -> dict[str, str]:
    return {"status": "ok"}
