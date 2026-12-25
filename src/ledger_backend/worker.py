"""ARQ Worker：定时调度与日报生成。

两个职责分开，便于排查（对应任务书的建议）：

1. `dispatch_daily_reports`——cron 任务（默认每天 00:05，Asia/Shanghai）。
   只做一件事：算出目标日期，把「用户 + 日期」逐条投进 Redis 队列，不等模型。
2. `generate_daily_report`——真正的总结任务。读记录 → 算统计 → 调 Agent → 校验 → 落库。

几处刻意的设计：
- 任务参数只放 user_id 与日期，不放 token、密码或整段记录；数据由 worker 自己查。
- job_id 固定为 `daily-report:<date>:<user_id>`，同一用户同一天重复投递会被 ARQ 去重。
  但 ARQ 的结果会过期，真正的幂等仍由数据库唯一约束保证（见 daily_report_service）。
- 统计发生在数据库事务里，模型调用发生在事务外：等待模型时不持有 SQLite 写锁。
- 模型失败按次数有限重试，间隔用 Retry(defer=...)；参数错误不重试，只记日志。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from arq import Retry, cron
from arq.connections import RedisSettings
from arq.worker import func as arq_task

from . import daily_report_service as reports
from .config import (
    REDIS_URL,
    REPORT_CRON_HOUR,
    REPORT_CRON_MINUTE,
    REPORT_JOB_MAX_TRIES,
    REPORT_JOB_RETRY_DELAY,
    REPORT_JOB_TIMEOUT,
    REPORT_TIMEZONE,
)
from .db import get_conn
from .queue import JOB_GENERATE, report_job_id
from .report_agent import build_report_client, build_report_agent, build_prompt, parse_reply

logger = logging.getLogger(__name__)

try:  # cron 的时区由 Worker 统一指定，不能依赖容器默认的 UTC
    _TZ = ZoneInfo(REPORT_TIMEZONE)
except ZoneInfoNotFoundError:  # pragma: no cover - 精简镜像可能不带 tzdata
    from datetime import timedelta, timezone as _timezone

    _TZ = _timezone(timedelta(hours=8))
    logger.warning("找不到时区 %s，退化为固定 +08:00", REPORT_TIMEZONE)


def _redis_label() -> str:
    """日志里只输出 host:port/db，不打印完整 DSN，避免把口令写进日志。"""
    text = REDIS_URL.split("://", 1)[-1]
    return text.rsplit("@", 1)[-1]


def _configure_logging() -> None:
    """让本模块的 logger.info 真正输出。

    arq CLI 只配置了它自己的 logger，root 仍是默认的 WARNING，
    任务里的「开始生成 / 已保存 / 失败重试」会被吞掉，排查时看不到关键行。
    这里给模块 logger 单独挂一个 handler，不依赖 root 的级别和 handler 配置。
    """
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    # 不再向 root 传播，避免同一条日志被 arq 的 handler 再打一遍
    logger.propagate = False


async def startup(ctx: dict[str, Any]) -> None:
    # arq 只配置了自己的日志；这里把项目 logger 的级别补齐，任务日志才看得到
    _configure_logging()
    # 模型客户端只建一次，任务里复用连接；每个任务再单独建 Agent，避免并发共享状态
    ctx["report_client"] = build_report_client()
    logger.info(
        "worker 已启动：redis=%s timezone=%s cron=%02d:%02d max_tries=%s",
        _redis_label(),
        REPORT_TIMEZONE,
        REPORT_CRON_HOUR,
        REPORT_CRON_MINUTE,
        REPORT_JOB_MAX_TRIES,
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    client = ctx.get("report_client")
    close = getattr(client, "close", None)
    if close is not None:
        result = close()
        if inspect.isawaitable(result):
            await result
    logger.info("worker 已停止")


async def dispatch_daily_reports(ctx: dict[str, Any]) -> dict[str, Any]:
    """cron 入口：为目标日期（默认昨天）需要日报的用户逐个投递任务。

    一个用户投递失败不影响其他用户：异常只记日志，继续下一条。
    """
    target = reports.yesterday_str()
    with get_conn() as conn:
        user_ids = reports.list_report_users(conn, target)

    redis = ctx["redis"]
    queued = 0
    skipped = 0
    for user_id in user_ids:
        try:
            job = await redis.enqueue_job(
                JOB_GENERATE,
                user_id,
                target,
                _job_id=report_job_id(user_id, target),
            )
        except Exception:  # noqa: BLE001 - 单个用户失败不能拖垮整批
            logger.exception("投递日报任务失败 user=%s date=%s", user_id, target)
            continue
        # 已有同 id 的任务在队列里时 enqueue_job 返回 None，说明这条被去重了
        if job is None:
            skipped += 1
        else:
            queued += 1

    logger.info(
        "日报调度完成 date=%s users=%s queued=%s deduped=%s", target, len(user_ids), queued, skipped
    )
    return {"date": target, "users": len(user_ids), "queued": queued, "deduped": skipped}


async def generate_daily_report(
    ctx: dict[str, Any], user_id: int, report_date: str
) -> dict[str, Any]:
    """生成某个用户某一天的日报。幂等、有限重试、失败可定位。"""
    try:
        reports.parse_date(report_date)
    except ValueError:
        # 参数错误属于永久错误：重试多少次都不会变好，记录后直接结束
        logger.error("日报参数非法，不重试 user=%s date=%r", user_id, report_date)
        with get_conn() as conn:
            reports.mark_failed(
                conn,
                user_id=user_id,
                report_date=str(report_date)[:10] or "0000-00-00",
                error="日报日期格式非法",
            )
        return {"status": "invalid", "user_id": user_id, "date": report_date}

    # 第一步：抢占并算统计，事务在这里提交；接下来的模型调用不持有写锁
    with get_conn() as conn:
        claim = reports.claim_report(conn, user_id, report_date)
        if claim["action"] == "reuse":
            logger.info("日报已成功生成，复用不重跑 user=%s date=%s", user_id, report_date)
            return {"status": "reused", "user_id": user_id, "date": report_date}
        stats = reports.collect_stats(conn, user_id, report_date)

    logger.info(
        "开始生成日报 user=%s date=%s planned=%s completed=%s skipped=%s unfinished=%s postpone=%s",
        user_id,
        report_date,
        stats["planned_count"],
        stats["completed_count"],
        stats["skipped_count"],
        stats["unfinished_count"],
        stats["postpone_count"],
    )

    try:
        agent = build_report_agent(ctx.get("report_client"))
        response = await asyncio.wait_for(
            agent.run(build_prompt(stats)), timeout=REPORT_JOB_TIMEOUT
        )
        summary, suggestion = parse_reply(getattr(response, "text", "") or "", stats)
    except Exception as exc:  # noqa: BLE001 - 统一转成有限重试
        attempt = int(ctx.get("job_try", 1) or 1)
        remaining = REPORT_JOB_MAX_TRIES - attempt
        logger.warning(
            "日报生成失败 user=%s date=%s attempt=%s remaining=%s error=%s: %s",
            user_id,
            report_date,
            attempt,
            max(remaining, 0),
            type(exc).__name__,
            exc,
            exc_info=True,
        )
        # 先把失败状态落库，页面刷新就能看到「生成失败」，而不是一直转圈
        with get_conn() as conn:
            reports.mark_failed(
                conn,
                user_id=user_id,
                report_date=report_date,
                error=f"{type(exc).__name__}: {exc}",
                stats=stats,
            )
        if remaining > 0:
            raise Retry(defer=REPORT_JOB_RETRY_DELAY) from exc
        return {
            "status": "failed",
            "user_id": user_id,
            "date": report_date,
            "error": type(exc).__name__,
        }

    # 第二步：校验通过后保存。冲突处理在 SQL 里，不靠「先查再插」
    with get_conn() as conn:
        reports.save_success(
            conn,
            user_id=user_id,
            report_date=report_date,
            stats=stats,
            summary=summary,
            suggestion=suggestion,
        )

    logger.info("日报已保存 user=%s date=%s chars=%s", user_id, report_date, len(summary) + len(suggestion))
    return {"status": "completed", "user_id": user_id, "date": report_date}


class WorkerSettings:
    """`arq ledger_backend.worker.WorkerSettings` 的启动配置。"""

    functions = [
        # 汇总任务单独设重试次数；cron 的调度任务失败重试 2 次即可
        arq_task(generate_daily_report, max_tries=REPORT_JOB_MAX_TRIES),
        dispatch_daily_reports,
    ]
    cron_jobs = [
        cron(
            dispatch_daily_reports,
            hour=REPORT_CRON_HOUR,
            minute=REPORT_CRON_MINUTE,
            unique=True,
            max_tries=2,
        )
    ]
    redis_settings = RedisSettings.from_dsn(REDIS_URL)
    # cron 表达式按这个时区求值，不依赖容器默认时区
    timezone = _TZ
    max_tries = REPORT_JOB_MAX_TRIES
    job_timeout = REPORT_JOB_TIMEOUT + 30
    # 任务结果只用于排查，留一小时；是否已生成过以数据库为准
    keep_result = 3600
    on_startup = startup
    on_shutdown = shutdown
