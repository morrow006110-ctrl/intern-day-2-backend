"""久坐活动助手接口：设置、今日安排、三个操作、周统计与建议确认。

所有查询和写入都带 user_id，一个用户看不到也改不了别人的练习数据。
业务规则写在 activity_service.py，这里只负责鉴权、参数与错误转换。
"""

from __future__ import annotations

import sqlite3
from datetime import date as Date

from fastapi import APIRouter, Query, status

from . import activity_service as svc
from .db import get_conn
from .deps import CurrentUser
from .schemas import (
    DATE_PATTERN,
    ActivityFromTemplateIn,
    ActivityListResponse,
    ActivityOut,
    ActivitySettingsIn,
    ActivitySettingsOut,
    ConfirmSuggestRequest,
    SkipRequest,
    SuggestRequest,
    SuggestResponse,
    SuggestedActivity,
    WeeklyStatsResponse,
)

router = APIRouter(prefix="/activities", tags=["activities"])

DATE_DESCRIPTION = "日期，格式 YYYY-MM-DD，默认今天"


def _to_out(row: sqlite3.Row) -> ActivityOut:
    return ActivityOut(
        id=row["id"],
        plan_date=row["plan_date"],
        activity_type=row["activity_type"],
        title=row["title"],
        description=row["description"],
        scheduled_at=row["scheduled_at"],
        status=row["status"],
        source=row["source"],
        template_id=row["template_id"],
        duration_minutes=row["duration_minutes"],
        postponed_from=row["postponed_from"],
        skip_reason=row["skip_reason"],
    )


def _resolve_date(raw: str | None) -> str:
    if raw:
        Date.fromisoformat(raw)  # 格式不合法时由 Pydantic/ValueError 转成明确错误
        return raw
    return svc.today_str()


@router.get("/settings", response_model=ActivitySettingsOut, summary="读取活动设置（需登录）")
def read_settings(user: CurrentUser) -> ActivitySettingsOut:
    with get_conn() as conn:
        data = svc.get_settings(conn, user["id"])
    return ActivitySettingsOut(**data)


@router.put("/settings", response_model=ActivitySettingsOut, summary="保存活动设置（需登录）")
def update_settings(payload: ActivitySettingsIn, user: CurrentUser) -> ActivitySettingsOut:
    with get_conn() as conn:
        data = svc.save_settings(conn, user["id"], payload.model_dump())
    return ActivitySettingsOut(**data)


@router.get("", response_model=ActivityListResponse, summary="查看某天的活动安排（需登录）")
def list_activities(
    user: CurrentUser,
    date: str | None = Query(default=None, pattern=DATE_PATTERN, description=DATE_DESCRIPTION),
) -> ActivityListResponse:
    plan_date = _resolve_date(date)
    with get_conn() as conn:
        rows = svc.list_day(conn, user["id"], plan_date)
    items = [_to_out(row) for row in rows]
    return ActivityListResponse(date=plan_date, items=items, total=len(items))


@router.post(
    "/generate",
    response_model=ActivityListResponse,
    status_code=status.HTTP_201_CREATED,
    summary="整理当天安排：清掉未处理的系统默认活动，保留我的模板活动（需登录）",
)
def generate_activities(
    user: CurrentUser,
    date: str | None = Query(default=None, pattern=DATE_PATTERN, description=DATE_DESCRIPTION),
    count: int | None = Query(default=None, ge=1, le=8, description="兼容保留：不再自动生成默认活动"),
    overwrite: bool = Query(default=False, description="是否清掉未处理的系统自动 / Agent 活动"),
) -> ActivityListResponse:
    plan_date = _resolve_date(date)
    with get_conn() as conn:
        rows = svc.generate_day(
            conn,
            user_id=user["id"],
            plan_date=plan_date,
            count=count,
            overwrite=overwrite,
        )
    items = [_to_out(row) for row in rows]
    return ActivityListResponse(date=plan_date, items=items, total=len(items))


@router.post(
    "/from-template",
    response_model=ActivityOut,
    status_code=status.HTTP_201_CREATED,
    summary="从自定义模板创建一条活动（需登录）",
)
def create_activity_from_template(
    payload: ActivityFromTemplateIn, user: CurrentUser
) -> ActivityOut:
    """复制模板的标题与说明写入普通活动，之后与模板脱钩。"""
    plan_date = _resolve_date(payload.date.isoformat() if payload.date else None)
    with get_conn() as conn:
        row = svc.create_activity_from_template(
            conn,
            user["id"],
            template_id=payload.template_id,
            plan_date=plan_date,
            scheduled_at=payload.scheduled_at,
            duration_minutes=payload.duration_minutes,
            duration_provided="duration_minutes" in payload.model_fields_set,
        )
    return _to_out(row)


@router.post("/{plan_id}/complete", response_model=ActivityOut, summary="标记活动完成（需登录）")
def complete_activity(plan_id: int, user: CurrentUser) -> ActivityOut:
    with get_conn() as conn:
        svc.complete_plan(conn, user["id"], plan_id)
        row = svc.get_plan(conn, user["id"], plan_id)
    return _to_out(row)


@router.post("/{plan_id}/postpone", response_model=ActivityOut, summary="推迟活动（需登录）")
def postpone_activity(plan_id: int, user: CurrentUser) -> ActivityOut:
    """推迟到后面最近的空档；没有空档时返回 409，不静默丢弃。"""
    with get_conn() as conn:
        svc.postpone_plan(conn, user["id"], plan_id)
        row = svc.get_plan(conn, user["id"], plan_id)
    return _to_out(row)


@router.post("/{plan_id}/skip", response_model=ActivityOut, summary="今天不方便，跳过活动（需登录）")
def skip_activity(
    plan_id: int, user: CurrentUser, payload: SkipRequest | None = None
) -> ActivityOut:
    reason = payload.reason if payload else None
    with get_conn() as conn:
        svc.skip_plan(conn, user["id"], plan_id, reason)
        row = svc.get_plan(conn, user["id"], plan_id)
    return _to_out(row)


@router.get("/stats/weekly", response_model=WeeklyStatsResponse, summary="本周完成情况（需登录）")
def weekly_stats(
    user: CurrentUser,
    week_start: str | None = Query(
        default=None, pattern=DATE_PATTERN, description="周一日期，默认本周"
    ),
) -> WeeklyStatsResponse:
    if week_start:
        start = Date.fromisoformat(week_start)
    else:
        start = Date.fromisoformat(svc.today_str())
    monday, sunday = svc.week_bounds(start)
    with get_conn() as conn:
        data = svc.weekly_stats(conn, user["id"], monday, sunday)
    return WeeklyStatsResponse(**data)


@router.post("/suggest", response_model=SuggestResponse, summary="生成安排建议，不落库（需登录）")
def suggest_activities(payload: SuggestRequest, user: CurrentUser) -> SuggestResponse:
    """只算建议、不写库；用户确认后走 /activities/confirm 才真正保存。"""
    plan_date = payload.date.isoformat() if payload.date else svc.today_str()
    with get_conn() as conn:
        settings = svc.get_settings(conn, user["id"])
        slots = svc.free_slots(settings)
        if not slots:
            raise svc.RuleError("当前设置里没有可用时段，请先调整可活动时段或免打扰时间")

        count = payload.count or int(settings["daily_target"])
        morning = (svc.to_minutes(settings["morning_start"]), svc.to_minutes(settings["morning_end"]))
        afternoon = (
            svc.to_minutes(settings["afternoon_start"]),
            svc.to_minutes(settings["afternoon_end"]),
        )
        note = "按你的可活动时段平均分配。"

        hint = (payload.hint or "").strip()
        if hint:
            filtered, hint_note = _apply_hint(hint, slots, count, morning, afternoon)
            if filtered is not None:
                slots, count = filtered, min(count, 8)
                note = f"{note}已按你的说明调整：{hint_note}"

        points = svc.build_schedule(slots, count)
        if not points:
            raise svc.RuleError("可用时段太短，排不出活动，请放宽可活动时段")

        existing = svc.list_day(conn, user["id"], plan_date)
        offset = len(existing)

    items = [
        SuggestedActivity(
            activity_type=svc.activity_type_at(index + offset),
            title=svc.ACTIVITY_LIBRARY[svc.activity_type_at(index + offset)][0],
            description=svc.ACTIVITY_LIBRARY[svc.activity_type_at(index + offset)][1],
            scheduled_at=svc.to_hhmm(point),
        )
        for index, point in enumerate(points)
    ]
    return SuggestResponse(date=plan_date, items=items, note=note)


@router.post(
    "/confirm",
    response_model=ActivityListResponse,
    status_code=status.HTTP_201_CREATED,
    summary="确认保存建议的安排（需登录）",
)
def confirm_suggestions(
    payload: ConfirmSuggestRequest, user: CurrentUser
) -> ActivityListResponse:
    """用户确认后才写库，并且逐条重新校验：免打扰、可用时段、时间冲突。"""
    plan_date = payload.date.isoformat()
    with get_conn() as conn:
        settings = svc.get_settings(conn, user["id"])
        slots = svc.free_slots(settings)
        if not slots:
            raise svc.RuleError("当前设置里没有可用时段，无法保存建议")

        occupied = [
            svc.to_minutes(row["scheduled_at"])
            for row in svc.list_day(conn, user["id"], plan_date)
            if row["status"] in ("planned", "postponed")
        ]

        accepted: list[int] = []
        for item in payload.items:
            minute = svc.to_minutes(item.scheduled_at)
            if not any(start <= minute < end for start, end in slots):
                raise svc.RuleError(
                    f"{item.scheduled_at} 落在免打扰或不可活动时段，请换个时间再保存",
                    status_code=422,
                )
            if any(abs(minute - other) < svc.MIN_GAP_MINUTES for other in occupied):
                raise svc.RuleError(
                    f"{item.scheduled_at} 和已有活动太近，至少间隔 {svc.MIN_GAP_MINUTES} 分钟",
                )
            if any(abs(minute - other) < svc.MIN_GAP_MINUTES for other in accepted):
                raise svc.RuleError(f"建议里有两条活动时间太接近：{item.scheduled_at}")
            accepted.append(minute)

        for item in payload.items:
            svc.insert_plan(
                conn,
                user_id=user["id"],
                plan_date=plan_date,
                scheduled_at=item.scheduled_at,
                activity_type=item.activity_type,
                source="agent",
            )
        rows = svc.list_day(conn, user["id"], plan_date)

    items = [_to_out(row) for row in rows]
    return ActivityListResponse(date=plan_date, items=items, total=len(items))


def _apply_hint(
    hint: str,
    slots: list[tuple[int, int]],
    count: int,
    morning: tuple[int, int],
    afternoon: tuple[int, int],
) -> tuple[list[tuple[int, int]] | None, str]:
    """把一句中文说明转成可执行的调整。

    只处理三种最常见的情况，识别不了就原样返回，交给模型在对话里解释，
    不猜测用户的意图。
    """
    lowered = hint.replace(" ", "")
    busy_afternoon = ("下午" in lowered and ("忙" in lowered or "没空" in lowered or "会议" in lowered))
    busy_morning = ("上午" in lowered and ("忙" in lowered or "没空" in lowered or "会议" in lowered))

    if busy_afternoon and not busy_morning:
        narrowed = [
            (s, e) for s, e in slots if s >= morning[0] and e <= morning[1]
        ]
        if narrowed:
            return narrowed, "下午较忙，只安排在上午的可活动时段。"
    if busy_morning and not busy_afternoon:
        narrowed = [
            (s, e) for s, e in slots if s >= afternoon[0] and e <= afternoon[1]
        ]
        if narrowed:
            return narrowed, "上午较忙，只安排在下午的可活动时段。"

    return None, ""
