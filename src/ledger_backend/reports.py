"""每日活动总结接口：查询某天日报、手动排队生成。

权限与其它接口一致：全部按登录身份过滤，改 URL 或参数也看不到别人的日报。
手动触发只负责「排队」并立即返回，不在这里等模型——真正干活的是 ARQ worker。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, status

from . import daily_report_service as reports
from .db import get_conn
from .deps import CurrentUser
from .queue import QueueUnavailable, enqueue_report
from .schemas import (
    DATE_PATTERN,
    DailyReportGenerateRequest,
    DailyReportOut,
    DailyReportQueued,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reports", tags=["reports"])

DATE_DESCRIPTION = "日期，格式 YYYY-MM-DD，默认最近一个已结束的自然日"


def _to_out(row: dict | None, report_date: str) -> DailyReportOut:
    if row is None:
        return DailyReportOut(date=report_date, status="not_generated")
    payload = reports.to_api(row)
    assert payload is not None
    return DailyReportOut(**payload)


@router.get("/daily", response_model=DailyReportOut, summary="查看某天的日报（需登录）")
def read_daily_report(
    user: CurrentUser,
    date: str | None = Query(default=None, pattern=DATE_PATTERN, description=DATE_DESCRIPTION),
) -> DailyReportOut:
    report_date = date or reports.yesterday_str()
    with get_conn() as conn:
        row = reports.get_report(conn, user["id"], report_date)
    return _to_out(row, report_date)


@router.post(
    "/daily/generate",
    response_model=DailyReportQueued,
    status_code=status.HTTP_202_ACCEPTED,
    summary="手动排队生成日报（需登录）",
)
async def trigger_daily_report(
    user: CurrentUser, payload: DailyReportGenerateRequest | None = None
) -> DailyReportQueued:
    """把自己某天的日报放进队列。

    - 已有成功日报：直接返回 exists，不重复生成（今天不做强制重跑）；
    - Redis 不可用：返回 503 并把状态记为失败，绝不假装入队成功；
    - 队列里已有同一条任务：返回 queued + deduped，页面继续轮询即可。
    """
    report_date = payload.date.isoformat() if payload and payload.date else reports.yesterday_str()

    if reports.parse_date(report_date) > reports.now_local().date():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="不能为未来日期生成日报",
        )

    # 先读一次：已成功就不折腾队列，也避免把 completed 覆盖回 pending
    with get_conn() as conn:
        existing = reports.get_report(conn, user["id"], report_date)
    if existing is not None and existing["status"] == reports.STATUS_COMPLETED:
        return DailyReportQueued(
            date=report_date, status="exists", report=_to_out(existing, report_date)
        )

    # 已经在排队或正在生成：不重复投递，页面继续轮询即可
    if existing is not None and existing["status"] in (
        reports.STATUS_PENDING,
        reports.STATUS_GENERATING,
    ):
        return DailyReportQueued(
            date=report_date, status="queued", deduped=True, report=_to_out(existing, report_date)
        )

    # 占位只在没有记录时插入，不会覆盖 worker 已经写下的 generating
    with get_conn() as conn:
        reports.ensure_pending(conn, user["id"], report_date)

    try:
        # manual=True：显式补跑，用带时间戳的 job_id，不被上一次失败任务残留的结果挡住
        enqueued = await enqueue_report(int(user["id"]), report_date, manual=True)
    except QueueUnavailable as exc:
        logger.warning("日报入队失败 user=%s date=%s error=%s", user["id"], report_date, exc)
        with get_conn() as conn:
            reports.mark_failed(
                conn,
                user_id=int(user["id"]),
                report_date=report_date,
                error="队列不可用，任务没有入队",
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="队列暂时不可用，日报没有入队，请稍后再试",
        ) from exc

    logger.info("日报已入队 user=%s date=%s deduped=%s", user["id"], report_date, not enqueued)

    with get_conn() as conn:
        row = reports.get_report(conn, user["id"], report_date)

    return DailyReportQueued(
        date=report_date,
        status="queued",
        deduped=not enqueued,
        report=_to_out(row, report_date),
    )
