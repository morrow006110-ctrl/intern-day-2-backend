"""记账助手 Agent：名称、用途、指令、能力范围与只读工具。

三条边界（对应任务要求）：

1. 模型调用由后端发起。服务地址、模型名称、密钥只从运行环境读取（见 config.py），
   不写进代码、不写进镜像构建参数、不注入前端环境变量。
2. 工具只读，只查本机练习数据；没有任何写操作，也没有命令执行能力。
3. 工具不使用浏览器或模型传入的用户 ID。当前用户由鉴权依赖写入 ContextVar，
   模型无法伪造；未登录时取不到值，工具直接拒绝，不会退化成「查所有人」。
"""

from __future__ import annotations

import re
from contextvars import ContextVar

from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatCompletionClient

from .config import AGENT_MODEL_API_KEY, AGENT_MODEL_BASE_URL, AGENT_MODEL_NAME
from .db import get_conn

AGENT_NAME = "ledger_assistant"
AGENT_DESCRIPTION = "记账助手的后端 Agent：查询当前登录用户的月度收支汇总与账目明细，只读。"

AGENT_INSTRUCTIONS = """你是记账本里的助手，服务对象是当前已登录的用户，只能回答与他本人账目有关的问题。

必须遵守：
1. 凡是涉及金额、笔数、某个月收支的问题，都要先调用工具取数，再依据返回值作答；禁止凭空估算或编造数字。
2. 工具返回什么就依据什么说；工具提示格式错误或没有数据时，如实告知，不要假设数据存在。
3. 你只有查询能力，不能新增、修改或删除账目；用户提出这类要求时，说明自己只能查询。
4. 不透露用户 ID、数据库路径、接口地址、密钥等内部信息。
5. 用简体中文纯文本回答，不要使用 Markdown 标记（如 ** 加粗、# 标题），金额保留两位小数，日期写成 YYYY-MM-DD。"""

_MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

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
        tools=[query_month_summary, list_month_records],
    )
