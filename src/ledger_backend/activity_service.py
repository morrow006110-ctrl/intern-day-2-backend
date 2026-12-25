"""久坐活动助手的业务规则：可用时段、排期、推迟与状态流转。

这一层不依赖 FastAPI：接口层和 Agent 工具都调用同一套函数，
所以「页面点按钮」和「助手给建议」走的是同一份校验，模型绕不过去。

时间全部按 HH:MM 字符串在接口层传输，内部换算成「当天第几分钟」计算，
避免时区与日期解析带来的偏差；日期用 YYYY-MM-DD。
"""

from __future__ import annotations

import sqlite3
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:  # 容器默认 UTC，北京时间固定下来，「今天」才不会算错
    _TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # pragma: no cover - 精简镜像可能不带 tzdata
    _TZ = timezone(timedelta(hours=8))

# 活动库：轻量、无需器械、不含任何医疗或康复建议
ACTIVITY_LIBRARY: dict[str, tuple[str, str]] = {
    "walk": ("站起来走动", "离开座位走一小段，再回来继续工作。"),
    "water": ("接水或去洗手间", "起身去接一杯水，顺便活动一下肩背。"),
    "stretch": ("肩颈放松", "缓慢转动肩膀，放松颈肩，不需要任何器械。"),
    "stand": ("站立伸展", "站起来伸展手臂和腰背，保持一会儿再坐下。"),
}

ACTIVITY_ORDER = ("walk", "water", "stretch", "stand")

DEFAULT_SETTINGS: dict[str, Any] = {
    "work_start": "09:00",
    "work_end": "18:00",
    "morning_start": "10:00",
    "morning_end": "12:00",
    "afternoon_start": "14:00",
    "afternoon_end": "17:30",
    "quiet_start": None,
    "quiet_end": None,
    "daily_target": 4,
    "remind_enabled": True,
    "remind_in_work_hours": True,
    "postpone_default": "next_slot",
}

MIN_SLOT_MINUTES = 10  # 短于这个长度的窗口不再排活动
STEP_MINUTES = 5  # 计划时间对齐到 5 分钟
MIN_GAP_MINUTES = 20  # 两条活动之间至少留出的间隔


class RuleError(Exception):
    """业务规则拒绝。接口层转成 HTTP 错误，Agent 工具转成可读提示。"""

    def __init__(self, detail: str, status_code: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def now_local() -> datetime:
    return datetime.now(_TZ)


def today_str() -> str:
    return now_local().strftime("%Y-%m-%d")


def to_minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def to_hhmm(minutes: int) -> str:
    minutes = max(0, min(minutes, 24 * 60 - 1))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _round_to_step(minutes: int) -> int:
    return int(round(minutes / STEP_MINUTES)) * STEP_MINUTES


def _ceil_to_step(minutes: int) -> int:
    return -(-minutes // STEP_MINUTES) * STEP_MINUTES


def free_slots(settings: dict[str, Any]) -> list[tuple[int, int]]:
    """把上午/下午可活动时段扣掉免打扰，返回可用窗口（分钟区间）。

    只有长于 MIN_SLOT_MINUTES 的碎片才会返回；全部被免打扰吃掉时返回空列表，
    由调用方给出明确提示，而不是静默生成 0 条。
    """
    work = (to_minutes(settings["work_start"]), to_minutes(settings["work_end"]))
    windows = [
        (to_minutes(settings["morning_start"]), to_minutes(settings["morning_end"])),
        (to_minutes(settings["afternoon_start"]), to_minutes(settings["afternoon_end"])),
    ]

    slots: list[tuple[int, int]] = []
    for start, end in windows:
        # 防御性裁剪：设置已经校验过，这里再夹一次，避免脏数据算出越界时间
        start = max(start, work[0])
        end = min(end, work[1])
        if end - start >= MIN_SLOT_MINUTES:
            slots.append((start, end))

    quiet_start = settings.get("quiet_start")
    quiet_end = settings.get("quiet_end")
    if quiet_start and quiet_end:
        block = (to_minutes(quiet_start), to_minutes(quiet_end))
        remaining: list[tuple[int, int]] = []
        for start, end in slots:
            remaining.extend(_subtract((start, end), block))
        slots = [(s, e) for s, e in remaining if e - s >= MIN_SLOT_MINUTES]

    return sorted(slots)


def _subtract(slot: tuple[int, int], block: tuple[int, int]) -> list[tuple[int, int]]:
    """从 slot 里挖掉 block，返回剩余部分（可能 0 段、1 段或 2 段）。"""
    start, end = slot
    block_start, block_end = block
    if block_end <= start or block_start >= end:
        return [slot]

    parts: list[tuple[int, int]] = []
    if block_start > start:
        parts.append((start, min(block_start, end)))
    if block_end < end:
        parts.append((max(block_end, start), end))
    return parts


def build_schedule(slots: list[tuple[int, int]], count: int, *, start_index: int = 0) -> list[int]:
    """在可用窗口里均匀取 count 个时间点（分钟）。

    按窗口长度比例分配条数，每个窗口内部再等距取点（取区间中点偏移），
    这样不会把活动全挤在上班第一分钟。重复时间会被去掉。
    """
    windows = [(s, e) for s, e in slots if e - s >= MIN_SLOT_MINUTES]
    if not windows or count <= 0:
        return []

    total = sum(e - s for s, e in windows)
    raw = [(e - s) * count / total for s, e in windows]
    alloc = [int(value) for value in raw]

    # 按小数部分从大到小补齐，保证分配总数正好等于 count
    leftover = count - sum(alloc)
    order = sorted(range(len(windows)), key=lambda i: raw[i] - alloc[i], reverse=True)
    for index in order:
        if leftover <= 0:
            break
        alloc[index] += 1
        leftover -= 1

    points: list[int] = []
    for (start, end), n in zip(windows, alloc, strict=True):
        if n <= 0:
            continue
        width = end - start
        for k in range(n):
            point = start + round(width * ((k + start_index) + 0.5) / n)
            points.append(min(max(_round_to_step(point), start), end - 1))

    seen: set[int] = set()
    unique: list[int] = []
    for point in sorted(points):
        if point in seen:
            continue
        seen.add(point)
        unique.append(point)
    return unique


def find_next_time(
    slots: list[tuple[int, int]], *, after: int, occupied: list[int]
) -> int | None:
    """在当前时刻之后找第一个不与已有活动冲突的时间点；找不到返回 None。"""
    for start, end in slots:
        current = _ceil_to_step(max(start, after))
        while current < end:
            if all(abs(current - other) >= MIN_GAP_MINUTES for other in occupied):
                return current
            current += STEP_MINUTES
    return None


def activity_type_at(index: int) -> str:
    return ACTIVITY_ORDER[index % len(ACTIVITY_ORDER)]


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------


def get_settings(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    """读设置；没保存过就返回默认值，不用先写库。"""
    row = conn.execute(
        "SELECT * FROM activity_settings WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row is None:
        return {**DEFAULT_SETTINGS}

    data: dict[str, Any] = {key: row[key] for key in DEFAULT_SETTINGS}
    data["remind_enabled"] = bool(row["remind_enabled"])
    data["remind_in_work_hours"] = bool(row["remind_in_work_hours"])
    data["updated_at"] = row["updated_at"]
    return data


def save_settings(
    conn: sqlite3.Connection, user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    updated_at = now_local().strftime("%Y-%m-%d %H:%M:%S")
    values = (
        user_id,
        payload["work_start"],
        payload["work_end"],
        payload["morning_start"],
        payload["morning_end"],
        payload["afternoon_start"],
        payload["afternoon_end"],
        payload.get("quiet_start"),
        payload.get("quiet_end"),
        payload["daily_target"],
        int(bool(payload["remind_enabled"])),
        int(bool(payload["remind_in_work_hours"])),
        payload["postpone_default"],
        updated_at,
    )
    conn.execute(
        """
        INSERT INTO activity_settings (
            user_id, work_start, work_end, morning_start, morning_end,
            afternoon_start, afternoon_end, quiet_start, quiet_end,
            daily_target, remind_enabled, remind_in_work_hours, postpone_default, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            work_start = excluded.work_start,
            work_end = excluded.work_end,
            morning_start = excluded.morning_start,
            morning_end = excluded.morning_end,
            afternoon_start = excluded.afternoon_start,
            afternoon_end = excluded.afternoon_end,
            quiet_start = excluded.quiet_start,
            quiet_end = excluded.quiet_end,
            daily_target = excluded.daily_target,
            remind_enabled = excluded.remind_enabled,
            remind_in_work_hours = excluded.remind_in_work_hours,
            postpone_default = excluded.postpone_default,
            updated_at = excluded.updated_at
        """,
        values,
    )
    return get_settings(conn, user_id)


def list_day(conn: sqlite3.Connection, user_id: int, plan_date: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT * FROM activity_plans
        WHERE user_id = ? AND plan_date = ?
        ORDER BY scheduled_at ASC, id ASC
        """,
        (user_id, plan_date),
    ).fetchall()


def get_plan(conn: sqlite3.Connection, user_id: int, plan_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM activity_plans WHERE id = ? AND user_id = ?", (plan_id, user_id)
    ).fetchone()
    if row is None:
        # 不存在或不属于当前用户都返回 404，不泄露他人数据是否存在
        raise RuleError("活动不存在", status_code=404)
    return row


def insert_plan(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    plan_date: str,
    scheduled_at: str,
    activity_type: str,
    source: str,
    title: str | None = None,
    description: str | None = None,
    template_id: int | None = None,
    duration_minutes: int | None = None,
) -> int:
    """写入一条活动。内置类型从活动库取标题/说明；模板活动直接传入复制的文案。"""
    default_title, default_description = ACTIVITY_LIBRARY.get(activity_type, ("", ""))
    if title is None:
        title = default_title
    if description is None:
        description = default_description
    stamp = now_local().strftime("%Y-%m-%d %H:%M:%S")
    cursor = conn.execute(
        """
        INSERT INTO activity_plans (
            user_id, plan_date, activity_type, title, description,
            scheduled_at, status, source, template_id, duration_minutes,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            plan_date,
            activity_type,
            title,
            description,
            scheduled_at,
            source,
            template_id,
            duration_minutes,
            stamp,
            stamp,
        ),
    )
    return int(cursor.lastrowid or 0)


def ensure_actionable(row: sqlite3.Row) -> None:
    """已完成/已跳过的活动不允许重复操作；已推迟的仍可继续处理。"""
    if row["status"] in ("completed", "skipped"):
        label = "已完成" if row["status"] == "completed" else "已跳过"
        raise RuleError(f"这条活动{label}，不能重复操作")


def complete_plan(conn: sqlite3.Connection, user_id: int, plan_id: int) -> None:
    row = get_plan(conn, user_id, plan_id)
    ensure_actionable(row)
    _touch(conn, user_id, plan_id, status="completed")


def skip_plan(
    conn: sqlite3.Connection, user_id: int, plan_id: int, reason: str | None = None
) -> None:
    row = get_plan(conn, user_id, plan_id)
    ensure_actionable(row)
    cleaned = (reason or "").strip() or None
    _touch(conn, user_id, plan_id, status="skipped", skip_reason=cleaned)


def postpone_plan(
    conn: sqlite3.Connection, user_id: int, plan_id: int
) -> tuple[str, str]:
    """把活动挪到当前时刻之后最近的空档。

    返回 (原时间, 新时间)。没有任何可用空档时抛 RuleError，由接口层转成明确提示，
    绝不静默丢弃这条活动。
    """
    row = get_plan(conn, user_id, plan_id)
    ensure_actionable(row)

    settings = get_settings(conn, user_id)
    slots = free_slots(settings)
    if not slots:
        raise RuleError("当前设置里没有可用时段，请先调整可活动时段或免打扰时间")

    others = [
        to_minutes(item["scheduled_at"])
        for item in list_day(conn, user_id, row["plan_date"])
        if item["id"] != plan_id and item["status"] in ("planned", "postponed")
    ]

    # 今天的安排只能往后挪到还没过去的时段；未来日期不受当前时刻限制
    # 必须严格往后挪：至少比原时间晚一个步长，否则会原地返回同一个时间点
    after = to_minutes(row["scheduled_at"]) + MIN_GAP_MINUTES
    if row["plan_date"] == today_str():
        after = max(after, _now_minutes() + MIN_GAP_MINUTES)

    target = find_next_time(slots, after=after, occupied=others)
    if target is None:
        raise RuleError("这个日期没有更晚的空档了（可活动时段已过去或已排满）")

    original = row["scheduled_at"]
    _touch(
        conn,
        user_id,
        plan_id,
        status="postponed",
        scheduled_at=to_hhmm(target),
        postponed_from=original,
        postpone_count=int(row["postpone_count"]) + 1,
    )
    return original, to_hhmm(target)


def _now_minutes() -> int:
    current = now_local()
    return current.hour * 60 + current.minute


def _touch(conn: sqlite3.Connection, user_id: int, plan_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now_local().strftime("%Y-%m-%d %H:%M:%S")
    assignments = ", ".join(f"{key} = ?" for key in fields)
    values = [*fields.values(), plan_id, user_id]
    conn.execute(
        f"UPDATE activity_plans SET {assignments} WHERE id = ? AND user_id = ?",  # noqa: S608
        values,
    )


# ---------------------------------------------------------------------------
# 自定义活动模板
# ---------------------------------------------------------------------------


def _template_stamp() -> str:
    return now_local().strftime("%Y-%m-%d %H:%M:%S")


def list_templates(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """只返回当前用户未归档的模板，新建的排在前面。"""
    return conn.execute(
        """
        SELECT * FROM activity_templates
        WHERE user_id = ? AND archived_at IS NULL
        ORDER BY created_at DESC, id DESC
        """,
        (user_id,),
    ).fetchall()


def get_template(
    conn: sqlite3.Connection, user_id: int, template_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM activity_templates WHERE id = ? AND user_id = ?",
        (template_id, user_id),
    ).fetchone()


def create_template(
    conn: sqlite3.Connection, user_id: int, payload: dict[str, Any]
) -> sqlite3.Row:
    stamp = _template_stamp()
    cursor = conn.execute(
        """
        INSERT INTO activity_templates (
            user_id, title, description, suggested_duration_minutes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            payload["title"],
            payload["description"],
            payload.get("suggested_duration_minutes"),
            stamp,
            stamp,
        ),
    )
    row = get_template(conn, user_id, int(cursor.lastrowid or 0))
    assert row is not None
    return row


def _require_template(
    conn: sqlite3.Connection, user_id: int, template_id: int
) -> sqlite3.Row:
    row = get_template(conn, user_id, template_id)
    if row is None:
        # 不存在或不属于当前用户统一 404，不泄露他人模板是否存在
        raise RuleError("模板不存在", status_code=404)
    return row


def update_template(
    conn: sqlite3.Connection, user_id: int, template_id: int, payload: dict[str, Any]
) -> sqlite3.Row:
    row = _require_template(conn, user_id, template_id)
    if row["archived_at"] is not None:
        raise RuleError("模板已归档，不能编辑")
    conn.execute(
        """
        UPDATE activity_templates
        SET title = ?, description = ?, suggested_duration_minutes = ?, updated_at = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            payload["title"],
            payload["description"],
            payload.get("suggested_duration_minutes"),
            _template_stamp(),
            template_id,
            user_id,
        ),
    )
    return _require_template(conn, user_id, template_id)


def archive_template(
    conn: sqlite3.Connection, user_id: int, template_id: int
) -> sqlite3.Row:
    """归档只打标记，可重复调用；不删除行，也不影响由它创建过的活动。"""
    row = _require_template(conn, user_id, template_id)
    if row["archived_at"] is None:
        stamp = _template_stamp()
        conn.execute(
            """
            UPDATE activity_templates
            SET archived_at = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (stamp, stamp, template_id, user_id),
        )
    return _require_template(conn, user_id, template_id)


def validate_slot(
    conn: sqlite3.Connection, user_id: int, plan_date: str, scheduled_at: str
) -> None:
    """从模板创建活动时复用手动选时间的规则：落在可活动时段，且离已有活动够远。"""
    settings = get_settings(conn, user_id)
    slots = free_slots(settings)
    if not slots:
        raise RuleError("当前设置里没有可用时段，请先调整可活动时段或免打扰时间")

    minute = to_minutes(scheduled_at)
    if not any(start <= minute < end for start, end in slots):
        raise RuleError(
            f"{scheduled_at} 落在免打扰或不可活动时段，请换个时间再保存",
            status_code=422,
        )

    others = [
        to_minutes(row["scheduled_at"])
        for row in list_day(conn, user_id, plan_date)
        if row["status"] in ("planned", "postponed")
    ]
    if any(abs(minute - other) < MIN_GAP_MINUTES for other in others):
        raise RuleError(f"{scheduled_at} 和已有活动太近，至少间隔 {MIN_GAP_MINUTES} 分钟")


def pick_default_slot(
    conn: sqlite3.Connection, user_id: int, plan_date: str
) -> str:
    """点「使用」但不选时间时，自动找当天最近一个可用的可活动时间点。

    今天从当前时刻向上取整到 5 分钟开始往后找；其他日期从第一个可活动时段开始找。
    始终遵守可活动时段与最小间隔，排不下时给出明确原因。
    """
    settings = get_settings(conn, user_id)
    slots = free_slots(settings)
    if not slots:
        raise RuleError("当前设置里没有可用时段，请先调整可活动时段或免打扰时间")

    occupied = [
        to_minutes(row["scheduled_at"])
        for row in list_day(conn, user_id, plan_date)
        if row["status"] in ("planned", "postponed")
    ]
    if plan_date == today_str():
        start = _ceil_to_step(_now_minutes())
    else:
        start = slots[0][0]

    for candidate in range(start, 24 * 60, STEP_MINUTES):
        if not any(start_at <= candidate < end_at for start_at, end_at in slots):
            continue
        if all(abs(candidate - other) >= MIN_GAP_MINUTES for other in occupied):
            return to_hhmm(candidate)

    if plan_date == today_str():
        raise RuleError("今天剩下的可活动时段排不下新活动了，可以调整时段设置，或换一天再添加")
    raise RuleError("这一天剩下的可活动时段排不下新活动了，换一天再添加")


def create_activity_from_template(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    template_id: int,
    plan_date: str,
    scheduled_at: str | None,
    duration_minutes: int | None,
    duration_provided: bool,
) -> sqlite3.Row:
    """把模板的标题与说明复制成一条普通活动。

    复制之后活动与模板脱钩：模板后续编辑、归档都不会改写这条活动及历史记录。
    不传时间时自动挑选当天最近的可用时间点；所有校验都在写库前完成，失败不会留下半条记录。
    """
    template = _require_template(conn, user_id, template_id)
    if template["archived_at"] is not None:
        raise RuleError("这个模板已归档，不能用来创建活动")

    resolved_time = scheduled_at or pick_default_slot(conn, user_id, plan_date)
    validate_slot(conn, user_id, plan_date, resolved_time)

    duration = (
        duration_minutes
        if duration_provided
        else template["suggested_duration_minutes"]
    )
    plan_id = insert_plan(
        conn,
        user_id=user_id,
        plan_date=plan_date,
        scheduled_at=resolved_time,
        activity_type="custom",
        source="template",
        title=template["title"],
        description=template["description"],
        template_id=template["id"],
        duration_minutes=duration,
    )
    return get_plan(conn, user_id, plan_id)


# ---------------------------------------------------------------------------
# 生成与统计
# ---------------------------------------------------------------------------


def avoid_conflicts(
    points: list[int], slots: list[tuple[int, int]], occupied: list[int]
) -> list[int]:
    """把与已有活动太近的时间点往后挪，挪不开就丢掉这一条。

    重新生成当天安排时会保留已完成/已跳过的记录，新排的时间点有机会落在它们旁边，
    这里统一错开，保证同一天不会出现两条几乎同时的活动。
    """
    result: list[int] = []
    for point in points:
        candidate = point
        for _ in range(24):  # 最多往后挪 2 小时
            taken = occupied + result
            if all(abs(candidate - other) >= MIN_GAP_MINUTES for other in taken):
                break
            candidate += STEP_MINUTES
        else:
            continue
        if not any(start <= candidate < end for start, end in slots):
            continue
        result.append(candidate)
    return result


def generate_day(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    plan_date: str,
    count: int | None = None,
    source: str = "auto",
    overwrite: bool = False,
) -> list[sqlite3.Row]:
    """整理当天安排：不再自动生成默认久坐活动，只保留我自己「使用」的模板活动。

    overwrite=True 时清掉当天未处理的系统自动 / Agent 活动；从「我的活动」
    使用模板加入的活动（source=template）以及已完成、已跳过的历史记录都保留。
    只有用户明确「使用」模板才会新增活动。count、source 仅为兼容旧调用保留。
    """
    if overwrite:
        conn.execute(
            """
            DELETE FROM activity_plans
            WHERE user_id = ? AND plan_date = ? AND status IN ('planned', 'postponed')
              AND source != 'template'
            """,
            (user_id, plan_date),
        )
    return list_day(conn, user_id, plan_date)


def week_bounds(day: Date) -> tuple[str, str]:
    """周一为一周起点，与页面上的「本周」一致。"""
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    return monday.isoformat(), sunday.isoformat()


def weekly_stats(
    conn: sqlite3.Connection, user_id: int, week_start: str, week_end: str
) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT plan_date, status, postpone_count
        FROM activity_plans
        WHERE user_id = ? AND plan_date BETWEEN ? AND ?
        """,
        (user_id, week_start, week_end),
    ).fetchall()

    daily: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = daily.setdefault(
            row["plan_date"],
            {"planned": 0, "completed": 0, "postponed": 0, "skipped": 0},
        )
        # planned 记的是「当天一共计划过几条」，四种状态都算在内
        bucket["planned"] += 1
        if row["status"] == "completed":
            bucket["completed"] += 1
        elif row["status"] == "skipped":
            bucket["skipped"] += 1
        # 推迟记的是操作次数：推迟过又完成的那条，两个数字都要算上
        bucket["postponed"] += int(row["postpone_count"])

    totals = {
        "planned": len(rows),
        "completed": sum(item["completed"] for item in daily.values()),
        "postponed": sum(item["postponed"] for item in daily.values()),
        "skipped": sum(item["skipped"] for item in daily.values()),
    }
    return {
        "week_start": week_start,
        "week_end": week_end,
        **totals,
        "daily": [
            {"date": key, **value} for key, value in sorted(daily.items())
        ],
    }
