"""记账本后端入口：注册路由与跨域配置。

接口文档见 http://localhost:8000/docs ，接口约定与登录状态方案见 README。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import auth, records
from .config import CORS_ORIGINS
from .db import init_schema


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_schema()
    yield


app = FastAPI(title="Ledger API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(records.router)


@app.get("/health", tags=["health"], summary="健康检查（免登录）")
def health() -> dict[str, str]:
    return {"status": "ok"}
