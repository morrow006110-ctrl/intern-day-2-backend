"""每日活动总结：统计口径、日报读写与幂等。

三层分工：
- 本模块只做「算数字 + 存文本」，不调模型、不碰 Redis，接口与 worker 都能用；
- 数字全部由 SQL 统计得出，模型只负责写回顾和建议，不能改写任何计数；
- 幂等靠 `UNIQUE(user_id, report_date)` 与 `ON CONFLICT`，不是「先查再插」——
  worker 被杀掉重启时同一任务可能再跑一遍，先查再插会漏掉这个竞态。

日期口径（与 README 一致）：
- 日报日期 = 记录所属的自然日，取 `activity_plans.plan_date`，不是操作时间；
- 查询用左闭右开区间 `[report_date, report_date + 1 天)`，不用 BETWEEN，
  这样即使历史数据里混进带时间的脏值也不会被边界吃掉；
- 时区固定 `Asia/Shanghai`，由 `REPORT_TIMEZONE` 显式配置，不依赖容器默认值。
"""

from __future__ import annotations

import sqlite3
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import REPORT_TIMEZONE

try:  # 与活动模块保持一致：容器默认 UTC，日报必须按北京时间切日
    _TZ = ZoneInfo(REPORT_TIMEZONE)
except ZoneInfoNotFoundError:  # pragma: no cover - 精简镜像可能不带 tzdata
    _TZ = timezone(timedelta(hours=8))

STATUS_PENDING = "pending"
STATUS_GENERATING = "generating"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

# 没有自报久坐数据的采集入口，日报里如实写「未记录」，不拿未完成活动的时间倒推
SITTING_NOTE_MISSING = "未记录"

MAX_SUMMARY_CHARS = 800
MAX_SUGGESTION_CHARS = 300

_COLUMNS = (
    "user_id",
    "report_date",
    "planned_count",
    "completed_count",
    "skipped_count",
    "unfinished_count",
    "postpone_count",
    "sitting_note",
    "summary_text",
    "suggestion_text",
    "status",
    "error_message",
    "generated_at",
    "created_at",
    "updated_at",
)


def now_local() -> datetime:
    return datetime.now(_TZ)


def _now_str() -> str:
    return now_local().strftime("%Y-%m-%d %H:%M:%S")


def yesterday_str() -> str:
    """最近一个已经结束的自然日。"""
    return (now_local().date() - timedelta(days=1)).isoformat()


def parse_date(raw: str) -> Date:
    """解析 YYYY-MM-DD；非法格式抛 ValueError，由接口层转 422。"""
    return Date.fromisoformat(raw)


def day_bounds(report_date: str) -> tuple[str, str]:
    """返回左闭右开的日期边界：当天 00:00 与次日 00:00。"""
    start = parse_date(report_date)
    return start.isoformat(), (start + timedelta(days=1)).isoformat()


def collect_stats(conn: sqlite3.Connection, user_id: int, report_date: str) -> dict[str, Any]:
    """按日报日期统计活动。数字是唯一事实来源，模型不能参与计算。

    planned 记的是「当天一共计划过几条」，四种状态都算一次；
    postpone_count 是操作次数，同一条活动推迟两次记 2，可能与 completed 重叠，
    所以两者不能相加当作「总活动数」。
    """
    start, end = day_bounds(report_date)
    rows = conn.execute(
        """
        SELECT status, postpone_count
        FROM activity_plans
        WHERE user_id = ? AND plan_date >= ? AND plan_date < ?
        """,
        (user_id, start, end),
    ).fetchall()

    completed = sum(1 for row in rows if row["status"] == "completed")
    skipped = sum(1 for row in rows if row["status"] == "skipped")
    postpone_ops = sum(int(row["postpone_count"]) for row in rows)
    planned = len(rows)

    return {
        "report_date": report_date,
        "planned_count": planned,
        "completed_count": completed,
        "skipped_count": skipped,
        # 未完成 = 计划中或已推迟但当天没处理的活动
        "unfinished_count": planned - completed - skipped,
        "postpone_count": postpone_ops,
        "sitting_note": SITTING_NOTE_MISSING,
        "has_records": planned > 0,
    }


def get_report(
    conn: sqlite3.Connection, user_id: int, report_date: str
) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM daily_reports WHERE user_id = ? AND report_date = ?",  # noqa: S608
        (user_id, report_date),
    ).fetchone()
    return dict(row) if row is not None else None


def ensure_pending(conn: sqlite3.Connection, user_id: int, report_date: str) -> None:
    """入队前占位，让页面立刻能看到「已排队」。

    只在没有记录时插入：worker 可能已经开始写 generating，
    这里绝不能把它覆盖回 pending。
    """
    now = _now_str()
    conn.execute(
        """
        INSERT INTO daily_reports (user_id, report_date, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, report_date) DO NOTHING
        """,
        (user_id, report_date, STATUS_PENDING, now, now),
    )


def claim_report(
    conn: sqlite3.Connection, user_id: int, report_date: str
) -> dict[str, Any]:
    """任务开始执行时抢占这一行。

    - 已有 completed 的日报直接复用，不重新生成（今天的策略）；
    - 其它状态（pending / generating / failed）都允许再进来，覆盖成 generating，
      因为 ARQ 在 worker 重启后可能重复执行同一任务。

    返回 {"action": "reuse" | "claimed", "report": ...}。
    """
    existing = get_report(conn, user_id, report_date)
    if existing is not None and existing["status"] == STATUS_COMPLETED:
        return {"action": "reuse", "report": existing}

    now = _now_str()
    conn.execute(
        """
        INSERT INTO daily_reports (user_id, report_date, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, report_date) DO UPDATE SET
            status = CASE WHEN daily_reports.status = 'completed'
                          THEN daily_reports.status ELSE 'generating' END,
            updated_at = CASE WHEN daily_reports.status = 'completed'
                              THEN daily_reports.updated_at ELSE excluded.updated_at END
        """,
        (user_id, report_date, STATUS_GENERATING, now, now),
    )
    report = get_report(conn, user_id, report_date)
    assert report is not None  # 刚刚 upsert 过，必然存在
    return {"action": "claimed", "report": report}


def save_success(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    report_date: str,
    stats: dict[str, Any],
    summary: str,
    suggestion: str,
) -> None:
    """保存成功日报。

    `WHERE daily_reports.status <> 'completed'` 是第二道幂等保险：
    即使两个 worker 同时跑同一用户同一天，也只留一份，且不覆盖已成功的那份。
    """
    now = _now_str()
    conn.execute(
        """
        INSERT INTO daily_reports (
            user_id, report_date, planned_count, completed_count, skipped_count,
            unfinished_count, postpone_count, sitting_note, summary_text,
            suggestion_text, status, error_message, generated_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', NULL, ?, ?, ?)
        ON CONFLICT(user_id, report_date) DO UPDATE SET
            planned_count = excluded.planned_count,
            completed_count = excluded.completed_count,
            skipped_count = excluded.skipped_count,
            unfinished_count = excluded.unfinished_count,
            postpone_count = excluded.postpone_count,
            sitting_note = excluded.sitting_note,
            summary_text = excluded.summary_text,
            suggestion_text = excluded.suggestion_text,
            status = 'completed',
            error_message = NULL,
            generated_at = excluded.generated_at,
            updated_at = excluded.updated_at
        WHERE daily_reports.status <> 'completed'
        """,
        (
            user_id,
            report_date,
            stats["planned_count"],
            stats["completed_count"],
            stats["skipped_count"],
            stats["unfinished_count"],
            stats["postpone_count"],
            stats["sitting_note"],
            summary[:MAX_SUMMARY_CHARS],
            suggestion[:MAX_SUGGESTION_CHARS],
            now,
            now,
            now,
        ),
    )


def mark_failed(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    report_date: str,
    error: str,
    stats: dict[str, Any] | None = None,
) -> None:
    """记录失败状态。已有成功日报时不动它，避免把好结果改成失败。"""
    now = _now_str()
    stats = stats or {}
    conn.execute(
        """
        INSERT INTO daily_reports (
            user_id, report_date, planned_count, completed_count, skipped_count,
            unfinished_count, postpone_count, sitting_note, status, error_message,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'failed', ?, ?, ?)
        ON CONFLICT(user_id, report_date) DO UPDATE SET
            status = 'failed',
            error_message = excluded.error_message,
            updated_at = excluded.updated_at
        WHERE daily_reports.status <> 'completed'
        """,
        (
            user_id,
            report_date,
            int(stats.get("planned_count", 0)),
            int(stats.get("completed_count", 0)),
            int(stats.get("skipped_count", 0)),
            int(stats.get("unfinished_count", 0)),
            int(stats.get("postpone_count", 0)),
            stats.get("sitting_note", SITTING_NOTE_MISSING),
            error[:500],
            now,
            now,
        ),
    )


def list_report_users(
    conn: sqlite3.Connection, report_date: str
) -> list[int]:
    """当天需要生成日报的用户。

    口径：「配置过活动设置」或「当天有活动记录」的用户。
    只登录过、从没设置也没产生活动的账号不生成——否则日报里只能写空话。
    """
    start, end = day_bounds(report_date)
    rows = conn.execute(
        """
        SELECT user_id FROM activity_settings
        UNION
        SELECT DISTINCT user_id FROM activity_plans
        WHERE plan_date >= ? AND plan_date < ?
        ORDER BY user_id
        """,
        (start, end),
    ).fetchall()
    return [int(row["user_id"]) for row in rows]


def _error_hint(error: str | None) -> str | None:
    """给页面看的概括提示。

    `error_message` 可能带内部类名与模型返回，只留给日志和接口排查，
    页面不直接展示，免得把技术细节丢给用户。
    """
    if not error:
        return None
    if "队列" in error:
        return "任务没有成功入队"
    if "Timeout" in error or "超时" in error:
        return "模型响应超时"
    if "ReportGenerationError" in error:
        return "模型输出不符合要求"
    return "后台生成失败"


def to_api(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """转成接口/前端需要的形状：不含 error_message 之外的内部字段。

    排队中/生成中不返回统计：那一行的计数还是占位的 0，
    直接给前端会闪一下「计划 0 项」，看起来像真的算过。
    """
    if report is None:
        return None

    status = report["status"]
    stats = None
    if status in (STATUS_COMPLETED, STATUS_FAILED):
        stats = {
            "planned_count": int(report["planned_count"]),
            "completed_count": int(report["completed_count"]),
            "skipped_count": int(report["skipped_count"]),
            "unfinished_count": int(report["unfinished_count"]),
            "postpone_count": int(report["postpone_count"]),
            "sitting_note": report["sitting_note"],
        }

    return {
        "date": report["report_date"],
        "status": status,
        "stats": stats,
        "summary": report["summary_text"],
        "suggestion": report["suggestion_text"],
        "error_message": report["error_message"],
        "error_hint": _error_hint(report["error_message"]),
        "generated_at": report["generated_at"],
    }
