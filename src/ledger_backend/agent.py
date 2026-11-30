"""记账助手 Agent：名称、用途、指令、能力范围与只读工具。

三条边界（对应任务要求）：

1. 模型调用由后端发起。服务地址、模型名称、密钥只从运行环境读取（见 config.py），
   不写进代码、不写进镜像构建参数、不注入前端环境变量。
2. 工具只读，只查本机练习数据；没有任何写操作，也没有命令执行能力。
3. 工具不使用浏览器或模型传入的用户 ID。当前用户由鉴权依赖写入 ContextVar，
   模型无法伪造；未登录时取不到值，工具直接拒绝，不会退化成「查所有人」。
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatCompletionClient

from . import activity_service as svc
from .config import AGENT_MODEL_API_KEY, AGENT_MODEL_BASE_URL, AGENT_MODEL_NAME
from .db import get_conn

AGENT_NAME = "sedentary_assistant"
AGENT_DESCRIPTION = (
    "久坐活动助手的后端 Agent：查询当前登录用户的活动设置、当天安排，"
    "给出活动时间建议，并可查询记账本账目，全部只读。"
)

AGENT_INSTRUCTIONS = """你是「久坐活动助手」里的助手，同一个页面里还保留着记账本功能。服务对象是当前已登录的用户。

必须遵守：
1. 凡是涉及活动时间、剩余安排、账目金额与笔数的问题，都要先调用工具取数，再依据返回值作答；禁止凭空估算或编造。
2. 工具返回什么就依据什么说；工具提示格式错误或没有数据时，如实告知，不要假设数据存在。
3. 你只有查询能力：不能新增、修改、删除活动，也不能改账目。用户要求「帮我推迟」「帮我标记完成」「直接改到下午三点」时，明确说明这些必须由用户在页面上点按钮完成，你只能给建议。
4. 给出活动时间建议时，说明这只是建议、需要用户确认后才会保存；建议必须落在用户的可活动时段内，并且避开免打扰时段。
5. 不提供任何疾病诊断、治疗、用药或运动处方建议。用户问「这样久坐会不会得病」这类问题时，只说明你无法判断，建议咨询专业人士。
6. 不透露用户 ID、数据库路径、接口地址、密钥等内部信息。
7. 用简体中文纯文本回答，不要使用 Markdown 标记（如 ** 加粗、# 标题），唯一的例外是第 11 条要求的 JSON 代码块；金额保留两位小数，日期写成 YYYY-MM-DD，时间写成 HH:MM。
8. 用户说「今天」「本周」「这个月」等相对时间时，先调用 get_current_date 换算成具体日期，不要反问今天是几号。
9. 问「本周完成了几次」「这周跳过几次」「哪天做得最好」这类整周的问题，直接调用 get_weekly_stats，不要逐天调 list_day_activities 去凑数字。
10. 调用工具前不要输出任何中间说明（例如「我先查一下」「I'll check…」），直接调工具；拿到结果后一次性用简体中文回答。
11. 用户问「帮我排一下」「下午比较忙」「今天要不要少安排一次」这类需要给出时间建议的问题时，调用 suggest_activity_times。拿到返回值后：先用一句话说明结论（例如「按你现在的设置，可以这样排」），然后把工具返回的那段 JSON 原样放进一个 ```json 代码块——一个字符都不要改，不要自己重排、补字段或省略字段。页面靠这段 JSON 生成可勾选的草稿，改动结构会导致用户看不到确认按钮。"""

_MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# 时间基准固定为北京时间：容器默认 UTC，晚上八点后 UTC 还在前一天，
# 「本月」会算成上个月。tzdata 缺失时退化成固定偏移，不依赖系统时区库。
try:
    _TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # pragma: no cover - 精简镜像可能不带 tzdata
    _TZ = timezone(timedelta(hours=8))

# 本次请求已验证的登录用户；由 agent_api.require_login 在请求上下文里写入
_current_user_id: ContextVar[int | None] = ContextVar("agent_current_user_id", default=None)


def bind_current_user(user_id: int) -> None:
    """由鉴权依赖调用，把已验证的用户写入本次请求上下文。"""
    _current_user_id.set(int(user_id))


def _current_user_or_fail() -> int:
    user_id = _current_user_id.get()
    if user_id is None:
        # 理论上不会走到这里（接口已有鉴权依赖）；一旦发生，宁可报错也不放宽范围
        raise RuntimeError("本次请求没有已验证的登录身份，拒绝访问用户数据")
    return user_id


@tool
def get_current_date() -> str:
    """返回服务器当前的日期、月份与星期，用于把「今天」「这个月」「上个月」换算成具体月份（只读）。

    不涉及任何用户数据，任何登录用户都可以调用。
    """
    now = datetime.now(_TZ)
    last_month = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    return (
        f"今天是 {now:%Y-%m-%d}，当前月份是 {now:%Y-%m}，上个月是 {last_month}。"
    )


@tool
def query_month_summary(month: str) -> str:
    """查询当前登录用户某一个月的收支汇总（只读）。

    Args:
        month: 月份，格式 YYYY-MM，例如 2026-11
    """
    month = month.strip()
    if not _MONTH_PATTERN.match(month):
        return f"月份格式不正确：{month!r}，应为 YYYY-MM，例如 2026-11。"

    user_id = _current_user_or_fail()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT kind, SUM(amount) AS total, COUNT(*) AS count
            FROM records
            WHERE user_id = ? AND date LIKE ?
            GROUP BY kind
            """,
            (user_id, f"{month}-%"),
        ).fetchall()

    totals = {row["kind"]: (round(float(row["total"]), 2), int(row["count"])) for row in rows}
    income, income_count = totals.get("income", (0.0, 0))
    expense, expense_count = totals.get("expense", (0.0, 0))
    count = income_count + expense_count

    if count == 0:
        return f"{month} 没有账目记录：收入 0.00，支出 0.00，结余 0.00，共 0 笔。"

    return (
        f"{month} 汇总：收入 {income:.2f}，支出 {expense:.2f}，"
        f"结余 {round(income - expense, 2):.2f}，共 {count} 笔"
        f"（收入 {income_count} 笔，支出 {expense_count} 笔）。"
    )


@tool
def list_month_records(month: str, limit: int = 10) -> str:
    """查询当前登录用户某一个月的账目明细，按日期倒序，最多返回 limit 条（只读）。

    Args:
        month: 月份，格式 YYYY-MM，例如 2026-11
        limit: 最多返回多少条，1 到 20 之间，默认 10
    """
    month = month.strip()
    if not _MONTH_PATTERN.match(month):
        return f"月份格式不正确：{month!r}，应为 YYYY-MM，例如 2026-11。"

    limit = max(1, min(int(limit), 20))
    user_id = _current_user_or_fail()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT kind, amount, category, date, note
            FROM records
            WHERE user_id = ? AND date LIKE ?
            ORDER BY date DESC, id DESC
            LIMIT ?
            """,
            (user_id, f"{month}-%", limit),
        ).fetchall()

    if not rows:
        return f"{month} 没有账目记录。"

    lines = [f"{month} 最近的 {len(rows)} 条账目（按日期倒序）："]
    for row in rows:
        kind = "收入" if row["kind"] == "income" else "支出"
        note = f"，备注：{row['note']}" if row["note"] else ""
        lines.append(
            f"- {row['date']} {kind} {float(row['amount']):.2f} 元，分类：{row['category']}{note}"
        )
    return "\n".join(lines)


@tool
def get_activity_settings() -> str:
    """查询当前登录用户的工作时段、上下下午可活动时段、免打扰与每日次数设置（只读）。"""
    user_id = _current_user_or_fail()
    with get_conn() as conn:
        settings = svc.get_settings(conn, user_id)

    quiet = (
        f"{settings['quiet_start']}-{settings['quiet_end']}"
        if settings.get("quiet_start")
        else "未设置"
    )
    return (
        f"工作时段 {settings['work_start']}-{settings['work_end']}；"
        f"上午可活动 {settings['morning_start']}-{settings['morning_end']}；"
        f"下午可活动 {settings['afternoon_start']}-{settings['afternoon_end']}；"
        f"免打扰 {quiet}；每天计划 {settings['daily_target']} 次；"
        f"提醒{'已开启' if settings['remind_enabled'] else '已关闭'}。"
    )


@tool
def list_day_activities(date: str = "") -> str:
    """查询当前登录用户某一天的活动安排与状态（只读）。

    Args:
        date: 日期，格式 YYYY-MM-DD；留空表示今天
    """
    target = date.strip() or svc.today_str()
    try:
        Date.fromisoformat(target)
    except ValueError:
        return f"日期格式不正确：{date!r}，应为 YYYY-MM-DD，例如 2026-11-30。"

    user_id = _current_user_or_fail()
    with get_conn() as conn:
        rows = svc.list_day(conn, user_id, target)

    if not rows:
        return f"{target} 还没有活动安排。"

    labels = {
        "planned": "待处理",
        "completed": "已完成",
        "postponed": "已推迟",
        "skipped": "已跳过",
    }
    lines = [f"{target} 共 {len(rows)} 条安排："]
    for row in rows:
        extra = f"，由 {row['postponed_from']} 推迟而来" if row["postponed_from"] else ""
        lines.append(
            f"- {row['scheduled_at']} {row['title']}，状态：{labels[row['status']]}{extra}"
        )
    return "\n".join(lines)


@tool
def get_weekly_stats(week_start: str = "") -> str:
    """查询当前登录用户某一周的活动完成汇总与逐日明细（只读）。

    统计口径与页面的「本周统计」一致：一条安排无论推迟过几次都只算一次计划，
    推迟次数按操作累计。

    Args:
        week_start: 该周内任意一天，格式 YYYY-MM-DD，会按周一对齐；留空表示本周
    """
    raw = week_start.strip()
    if raw:
        try:
            anchor = Date.fromisoformat(raw)
        except ValueError:
            return f"日期格式不正确：{week_start!r}，应为 YYYY-MM-DD，例如 2026-11-30。"
    else:
        anchor = Date.fromisoformat(svc.today_str())

    monday, sunday = svc.week_bounds(anchor)
    user_id = _current_user_or_fail()
    with get_conn() as conn:
        data = svc.weekly_stats(conn, user_id, monday, sunday)

    planned = data["planned"]
    if planned == 0:
        return f"{monday} 至 {sunday} 这一周还没有活动安排。"

    completed = data["completed"]
    rate = round(completed / planned * 100)
    parts = [f"{monday} 至 {sunday} 共安排 {planned} 次，完成 {completed} 次（{rate}%）"]
    if data["skipped"]:
        parts.append(f"跳过 {data['skipped']} 次")
    if data["postponed"]:
        parts.append(f"推迟操作 {data['postponed']} 次")
    pending = planned - completed - data["skipped"]
    if pending:
        parts.append(f"还有 {pending} 次未处理")

    lines = ["，".join(parts) + "。", "逐日情况："]
    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    by_date = {item["date"]: item for item in data["daily"]}
    day = Date.fromisoformat(monday)
    for offset, name in enumerate(weekday_names):
        current = (day + timedelta(days=offset)).isoformat()
        item = by_date.get(current)
        if not item:
            continue
        detail = f"计划 {item['planned']}、完成 {item['completed']}"
        if item["skipped"]:
            detail += f"、跳过 {item['skipped']}"
        if item["postponed"]:
            detail += f"、推迟 {item['postponed']} 次"
        lines.append(f"- {current} {name}：{detail}")
    return "\n".join(lines)


@tool
def suggest_activity_times(count: int = 0) -> str:
    """按当前用户的设置，算出今天可用的活动时间点建议（只读，不保存）。

    返回一段 JSON，页面会把其中的 items 渲染成可勾选的待确认草稿，
    用户点确认后由 /activities/confirm 再校验一次才写库。

    Args:
        count: 想要安排几次，1 到 8；留 0 表示沿用设置里的次数
    """
    user_id = _current_user_or_fail()
    with get_conn() as conn:
        settings = svc.get_settings(conn, user_id)
        slots = svc.free_slots(settings)
        existing = svc.list_day(conn, user_id, svc.today_str())

    if not slots:
        return "按当前设置没有可用时段：可活动时段可能和免打扰重叠了，请先在页面上调整设置。"

    target = count if 1 <= count <= 8 else int(settings["daily_target"])
    points = svc.build_schedule(slots, target)
    if not points:
        return "可用时段太短，排不出活动，请把可活动时段放宽一些。"

    # 已经排过的活动要避开，否则用户点确认会被「时间太近」挡回来
    occupied = [
        svc.to_minutes(row["scheduled_at"])
        for row in existing
        if row["status"] in ("planned", "postponed")
    ]
    points = svc.avoid_conflicts(points, slots, occupied)
    if not points:
        return "今天能排的时间点都被占用了，可以先处理已有的安排，或者放宽可活动时段。"

    offset = len(existing)
    items = []
    for index, point in enumerate(points):
        activity_type = svc.activity_type_at(index + offset)
        title, description = svc.ACTIVITY_LIBRARY[activity_type]
        items.append(
            {
                "activity_type": activity_type,
                "title": title,
                "description": description,
                "scheduled_at": svc.to_hhmm(point),
            }
        )

    return json.dumps(
        {
            "kind": "activity_suggestion",
            "date": svc.today_str(),
            "items": items,
            "note": f"按当前设置排了 {len(items)} 条，确认后才会保存。",
        },
        ensure_ascii=False,
    )


def build_agent() -> Agent:
    """按运行环境配置构造 Agent。

    未配置模型时仍返回可用的 Agent 对象，让接口与文档正常暴露；
    真正调用模型时会由服务端返回明确错误，而不是静默失败。
    """
    client = OpenAIChatCompletionClient(
        model=AGENT_MODEL_NAME or "unconfigured",
        api_key=AGENT_MODEL_API_KEY or "not-configured",
        base_url=AGENT_MODEL_BASE_URL,
    )
    return Agent(
        client=client,
        name=AGENT_NAME,
        description=AGENT_DESCRIPTION,
        instructions=AGENT_INSTRUCTIONS,
        tools=[
            get_current_date,
            get_activity_settings,
            get_weekly_stats,
            list_day_activities,
            suggest_activity_times,
            query_month_summary,
            list_month_records,
        ],
    )
