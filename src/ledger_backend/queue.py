"""Redis 队列连接：命名约定与任务投递。

api 与 worker 共用这一份定义，避免两边把任务名或 job_id 拼错：
- 任务名是字符串，写错不会在导入时报错，只会在运行时「投了没人消费」；
- job_id 固定为 `daily-report:<date>:<user_id>`，重复投递由 ARQ 去重。

Redis 不可用时抛 QueueUnavailable，接口层据此返回 503，
绝不假装入队成功——否则页面会一直显示「生成中」。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from arq.connections import ArqRedis, RedisSettings, create_pool

from .config import REDIS_URL

JOB_GENERATE = "generate_daily_report"
JOB_DISPATCH = "dispatch_daily_reports"


class QueueUnavailable(Exception):
    """Redis 连不上或入队失败。"""


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(REDIS_URL)


def report_job_id(user_id: int, report_date: str) -> str:
    """稳定的任务标识：同一用户同一天只有一条待执行任务。"""
    return f"daily-report:{report_date}:{user_id}"


_pool: ArqRedis | None = None
_pool_lock = asyncio.Lock()


async def get_pool() -> ArqRedis:
    """进程内复用一个连接池；首次调用时创建。"""
    global _pool
    if _pool is None:
        async with _pool_lock:
            if _pool is None:
                _pool = await create_pool(redis_settings())
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        try:
            await _pool.aclose()
        finally:
            _pool = None


async def reset_pool() -> None:
    """连接坏了就丢掉重来，避免把一个已断开的连接池一直留给后续请求。"""
    await close_pool()


async def enqueue_report(user_id: int, report_date: str, *, manual: bool = False) -> bool:
    """投递一条日报任务。

    - cron 批量投递用稳定 job_id，同一用户同一天重复触发会被去重；
    - 手动补跑用带时间戳的 job_id：此时是用户显式要求重试，
      不能被上一次失败任务残留的结果 key 挡住（ARQ 的结果要留一小时）。

    返回 True 表示本次真的入队，False 表示队列里已有同 id 任务（被去重）。
    Redis 连不上时抛 QueueUnavailable，让接口层明确报错。
    """
    job_id = report_job_id(user_id, report_date)
    if manual:
        job_id = f"{job_id}:manual:{int(time.time())}"
    try:
        pool = await get_pool()
        await pool.ping()
        job = await pool.enqueue_job(
            JOB_GENERATE,
            user_id,
            report_date,
            _job_id=job_id,
        )
    except QueueUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成可读的队列不可用
        await reset_pool()
        raise QueueUnavailable(str(exc)) from exc
    return job is not None


async def queue_health() -> dict[str, Any]:
    """只给日志和排查用：确认能 ping 通，不回传任何连接串。"""
    pool = await get_pool()
    await pool.ping()
    return {"ok": True}
