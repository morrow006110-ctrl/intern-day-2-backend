"""日报统计口径与重复执行保护。

重点覆盖任务书点名的三件事：
1. 计划数不因推迟而重复增加；
2. 推迟次数是「操作次数」，可能与完成数重叠；
3. 同一用户同一天只会有一份有效日报，重复执行不产生第二行。
"""

from __future__ import annotations

import sqlite3

import pytest

from conftest import add_plan

from ledger_backend import daily_report_service as reports
from ledger_backend.report_agent import ReportGenerationError, parse_reply

DAY = "2027-04-05"


def test_stats_count_each_state_and_postpone_operations(
    conn: sqlite3.Connection, user_id: int
) -> None:
    """4 条计划：完成 1、跳过 1、推迟过 2 次后仍未完成 1、纯未处理 1。"""
    add_plan(conn, user_id, status="completed", at="10:00")
    add_plan(conn, user_id, status="skipped", at="11:00")
    add_plan(conn, user_id, status="postponed", postpone=2, at="15:00")
    add_plan(conn, user_id, status="planned", at="16:00")

    stats = reports.collect_stats(conn, user_id, DAY)

    # 计划数按记录条数算，推迟不会新增一行
    assert stats["planned_count"] == 4
    assert stats["completed_count"] == 1
    assert stats["skipped_count"] == 1
    # 推迟过的那条 + 纯未处理的那条，都算未完成
    assert stats["unfinished_count"] == 2
    # 操作次数，不是「被推迟的活动条数」
    assert stats["postpone_count"] == 2
    assert stats["has_records"] is True


def test_postpone_count_overlaps_completed_but_is_not_added_up(
    conn: sqlite3.Connection, user_id: int
) -> None:
    """推迟过又完成的同一条：既算完成 1，也贡献推迟次数 1。"""
    add_plan(conn, user_id, status="completed", postpone=1, at="09:30")

    stats = reports.collect_stats(conn, user_id, DAY)

    assert stats["planned_count"] == 1
    assert stats["completed_count"] == 1
    assert stats["postpone_count"] == 1
    # 未完成不能把推迟次数算进去
    assert stats["unfinished_count"] == 0


def test_stats_use_half_open_day_range(conn: sqlite3.Connection, user_id: int) -> None:
    """只统计 [当天 00:00, 次日 00:00)：前一天和后一天的记录都不算进来。"""
    add_plan(conn, user_id, day="2027-04-04", status="completed")
    add_plan(conn, user_id, day=DAY, status="completed")
    add_plan(conn, user_id, day="2027-04-06", status="completed")

    stats = reports.collect_stats(conn, user_id, DAY)
    assert stats["planned_count"] == 1


def test_empty_day_is_not_zero_sitting(conn: sqlite3.Connection, user_id: int) -> None:
    """没有记录时，不能把「没有数据」当成「久坐 0 分钟」。"""
    stats = reports.collect_stats(conn, user_id, DAY)

    assert stats["planned_count"] == 0
    assert stats["has_records"] is False
    assert stats["sitting_note"] == "未记录"


def test_save_is_idempotent_and_keeps_first_success(
    conn: sqlite3.Connection, user_id: int
) -> None:
    """同一用户同一天保存两次，只留一行，且不覆盖已经成功的那份。"""
    stats = reports.collect_stats(conn, user_id, DAY)

    reports.save_success(
        conn, user_id=user_id, report_date=DAY, stats=stats, summary="第一次", suggestion="建议一"
    )
    conn.commit()
    reports.save_success(
        conn, user_id=user_id, report_date=DAY, stats=stats, summary="第二次", suggestion="建议二"
    )
    conn.commit()

    rows = conn.execute(
        "SELECT summary_text, suggestion_text, status FROM daily_reports WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["summary_text"] == "第一次"
    assert rows[0]["suggestion_text"] == "建议一"
    assert rows[0]["status"] == "completed"


def test_claim_reuses_completed_report(conn: sqlite3.Connection, user_id: int) -> None:
    """已经成功的日报再次执行时直接复用，不进入重新生成。"""
    stats = reports.collect_stats(conn, user_id, DAY)
    reports.save_success(
        conn, user_id=user_id, report_date=DAY, stats=stats, summary="已完成", suggestion="建议"
    )
    conn.commit()

    claim = reports.claim_report(conn, user_id, DAY)

    assert claim["action"] == "reuse"
    assert claim["report"]["summary_text"] == "已完成"


def test_claim_marks_generating_for_new_day(conn: sqlite3.Connection, user_id: int) -> None:
    claim = reports.claim_report(conn, user_id, DAY)
    assert claim["action"] == "claimed"
    assert claim["report"]["status"] == "generating"


def test_failure_does_not_overwrite_completed(
    conn: sqlite3.Connection, user_id: int
) -> None:
    """重试到一半又失败时，不能把已经成功的日报改成 failed。"""
    stats = reports.collect_stats(conn, user_id, DAY)
    reports.save_success(
        conn, user_id=user_id, report_date=DAY, stats=stats, summary="好结果", suggestion="建议"
    )
    conn.commit()

    reports.mark_failed(
        conn, user_id=user_id, report_date=DAY, error="RuntimeError: 模型超时", stats=stats
    )
    conn.commit()

    row = reports.get_report(conn, user_id, DAY)
    assert row is not None
    assert row["status"] == "completed"
    assert row["summary_text"] == "好结果"


def test_error_hint_hides_internal_detail(conn: sqlite3.Connection, user_id: int) -> None:
    """页面拿到的是概括提示，不是内部异常类名。"""
    reports.mark_failed(
        conn, user_id=user_id, report_date=DAY, error="TimeoutError: 模型 180s 未返回"
    )
    conn.commit()

    payload = reports.to_api(reports.get_report(conn, user_id, DAY))
    assert payload is not None
    assert payload["error_hint"] == "模型响应超时"
    assert "TimeoutError" in (payload["error_message"] or "")


def test_pending_report_has_no_stats(conn: sqlite3.Connection, user_id: int) -> None:
    """排队中的占位行计数都是 0，不能当成真实统计返回给页面。"""
    reports.ensure_pending(conn, user_id, DAY)
    conn.commit()

    payload = reports.to_api(reports.get_report(conn, user_id, DAY))
    assert payload is not None
    assert payload["status"] == "pending"
    assert payload["stats"] is None


def _stats(**overrides: int) -> dict:
    base = {
        "report_date": DAY,
        "planned_count": 4,
        "completed_count": 1,
        "skipped_count": 1,
        "unfinished_count": 2,
        "postpone_count": 1,
        "sitting_note": "未记录",
        "has_records": True,
    }
    base.update(overrides)
    return base


def test_parse_reply_accepts_json_object() -> None:
    summary, suggestion = parse_reply(
        '{"summary": "这一天共计划 4 项，完成 1 项，跳过 1 项，还有 2 项未处理，推迟操作 1 次。",'
        ' "suggestion": "把剩下的两项各定一个具体时段。"}',
        _stats(),
    )
    assert "完成 1 项" in summary
    assert "具体时段" in suggestion


def test_parse_reply_rejects_wrong_numbers() -> None:
    """回顾里写成「完成 3 项」但统计是 1，视为不可信，交给重试。"""
    with pytest.raises(ReportGenerationError):
        parse_reply(
            '{"summary": "这一天完成 3 项。", "suggestion": "继续保持。"}',
            _stats(),
        )


def test_parse_reply_rejects_medical_advice() -> None:
    with pytest.raises(ReportGenerationError):
        parse_reply(
            '{"summary": "这一天完成 1 项。", "suggestion": "建议去医院做颈椎病诊断。"}',
            _stats(),
        )


def test_parse_reply_rejects_empty_output() -> None:
    with pytest.raises(ReportGenerationError):
        parse_reply("   ", _stats())
