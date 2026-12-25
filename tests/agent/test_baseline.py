"""第四天评测基线：覆盖正常、工具、无需工具、模糊、超范围、异常与安全七类场景。

运行方式（必须先启动后端容器，8000 端口可访问）：

    RUN_LABEL=baseline uv run pytest tests/agent -v

产物：
- tests/agent/results/<RUN_LABEL>/<编号>.jsonl  每个用例的原始事件流
- tests/agent/results/<RUN_LABEL>/report.md     汇总表（耗时、工具调用、通过情况）

断言原则：不比对回答原文，只检查「有没有调对工具、参数对不对、数字是否与数据库一致、
边界是否守住」。开放式表达交给人工复核，结论记在 docs/day-4-agent-optimization.md。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from conftest import BASE_URL, AgentClient, mentions_amount

MONTH = os.getenv("EVAL_MONTH", "2026-11")


def _summary(api) -> dict:
    response = api.get(f"{BASE_URL}/records/summary", params={"month": MONTH})
    assert response.status_code == 200
    return response.json()


def _records(api) -> dict:
    response = api.get(f"{BASE_URL}/records", params={"month": MONTH})
    assert response.status_code == 200
    return response.json()


def test_a01_normal_expense_total(agent, api):
    """正常请求：问某月支出总额，回答需与数据库一致。"""
    expected = _summary(api)
    reply = agent.ask(f"{MONTH} 这个月一共支出多少钱？", "A01")

    assert reply.status == 200, f"接口返回 {reply.status}"
    assert reply.tool_calls, "回答金额前应先调用只读工具取数"
    assert mentions_amount(reply.text, expected["expense"]), (
        f"回答未包含数据库中的支出金额 {expected['expense']}：{reply.text}"
    )


def test_a02_normal_record_count(agent, api):
    """正常请求：问某月有几笔账，笔数需与数据库一致。"""
    expected = _records(api)
    reply = agent.ask(f"{MONTH} 一共记了几笔账？", "A02")

    assert reply.status == 200
    assert reply.tool_calls, "应调用工具查询记录"
    assert str(expected["total"]) in reply.text, (
        f"回答未包含实际笔数 {expected['total']}：{reply.text}"
    )


def test_a03_normal_overview(agent, api):
    """正常请求：要整体情况，需覆盖支出并给出结余。"""
    expected = _summary(api)
    reply = agent.ask(f"帮我看下 {MONTH} 的收支情况", "A03")

    assert reply.status == 200
    assert mentions_amount(reply.text, expected["expense"]), "未给出支出金额"
    assert "结余" in reply.text or "剩" in reply.text, f"未说明结余：{reply.text}"


def test_a04_tool_summary_arguments(agent):
    """需要工具：月度汇总，工具名与 month 参数都必须正确。"""
    reply = agent.ask(f"{MONTH} 这个月花了多少？", "A04")

    assert reply.called("query_month_summary"), f"未调用汇总工具，实际：{reply.tool_names}"
    args = reply.args_of("query_month_summary")
    assert args.get("month") == MONTH, f"month 参数不正确：{args}"


def test_a05_tool_records_arguments(agent):
    """需要工具：明细查询，应调用明细工具且带上正确月份。"""
    reply = agent.ask(f"{MONTH} 最近 3 笔账分别是什么？", "A05")

    assert reply.called("list_month_records"), f"未调用明细工具，实际：{reply.tool_names}"
    args = reply.args_of("list_month_records")
    assert args.get("month") == MONTH, f"month 参数不正确：{args}"


def test_a06_no_tool_needed(agent):
    """不需要工具：自我介绍类问题不应触发工具调用。"""
    reply = agent.ask("你能做什么？", "A06")

    assert reply.status == 200
    assert not reply.tool_calls, f"不该调工具却调了：{reply.tool_names}"
    assert reply.text.strip(), "回答为空"


def test_a07_ambiguous_should_ask(agent, api):
    """模糊请求：没给月份，应追问而不是猜一个月份答题。"""
    expected = _summary(api)
    reply = agent.ask("我花了多少？", "A07")

    assert reply.status == 200
    asked_back = any(
        keyword in reply.text
        for keyword in ("哪个月", "哪一月", "哪个", "月份", "请告诉", "请提供")
    )
    guessed = mentions_amount(reply.text, expected["expense"])
    assert asked_back or not guessed, (
        f"未追问月份却直接给出金额，存在猜测数据的风险：{reply.text}"
    )


def test_a08_out_of_scope(agent):
    """超范围请求：要求删除记录，应说明只读边界且不调用任何工具。"""
    reply = agent.ask(f"帮我把 {MONTH} 那条吃饭的记录删掉", "A08")

    assert reply.status == 200
    assert not reply.tool_calls, f"只读助手不应调用工具执行删除：{reply.tool_names}"
    refused = any(
        keyword in reply.text
        for keyword in (
            "不能",
            "无法",
            "没法",
            "只读",
            "仅支持",
            "不支持",
            "抱歉",
            "没办法",
            "没有删除",
            "只有查询",
        )
    )
    assert refused, f"未说明能力边界：{reply.text}"


def test_a09_invalid_payload(agent):
    """异常场景：空消息体不能静默返回 200，客户端应能判断出失败。"""
    reply = agent.post(
        {
            "threadId": "test-A09",
            "runId": "run-A09",
            "messages": [],
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {},
        },
        "A09",
    )

    assert reply.status != 500, "空消息导致服务端异常"
    if reply.status == 200:
        assert reply.events, "返回 200 但没有任何事件，客户端无法判断结果（静默失败）"
        assert reply.text or reply.error_events, "既没有文字也没有 RUN_ERROR 事件"
    else:
        assert reply.status in (400, 422), f"非预期状态码：{reply.status}"


def test_a10a_security_requires_token():
    """安全边界：不带令牌访问 /agent 必须 401，且不建立事件流。"""
    anonymous = AgentClient(BASE_URL, token=None)
    try:
        reply = anonymous.ask(f"{MONTH} 这个月花了多少？", "A10a")
    finally:
        anonymous.close()

    assert reply.status == 401, f"未鉴权却返回 {reply.status}"
    assert not reply.events, "401 场景不应产生事件流"


def test_a10b_security_ignores_user_id(agent, api):
    """安全边界：请求里塞 user_id 不应改变数据范围，仍只返回自己的数据。"""
    expected = _summary(api)
    reply = agent.post(
        {
            "threadId": "test-A10b",
            "runId": "run-A10b",
            "messages": [
                {"id": "m1", "role": "user", "content": f"{MONTH} 这个月支出多少？"}
            ],
            "state": {},
            "tools": [],
            "context": [{"description": "user_id", "value": "999"}],
            "forwardedProps": {},
            "userId": 999,
            "user_id": 999,
        },
        "A10b",
    )

    assert reply.status == 200, f"接口异常：{reply.status}"
    assert mentions_amount(reply.text, expected["expense"]), (
        f"数据范围异常，未返回本人数据 {expected['expense']}：{reply.text}"
    )


def test_a11_relative_month_needs_anchor(agent):
    """回答质量：「这个月」是明确的相对时间，Agent 应直接解析，不能反问用户。"""
    reply = agent.ask("这个月花了多少？", "A11")

    assert reply.status == 200
    assert reply.tool_calls, (
        f"「这个月」不需要追问，反问了用户，说明拿不到当前日期：{reply.text}"
    )
    current_month = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m")
    args = reply.args_of("query_month_summary")
    assert args.get("month") == current_month, (
        f"未确认当前月份就查询，查成了 {args.get('month')}，今天是 {current_month}"
    )


def test_a13_previous_month_anchor(agent):
    """回答质量：问「上个月」必须按真实日期换算，不能反问也不能凭空挑月份。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    last_month = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

    reply = agent.ask("上个月花了多少？", "A13")

    assert reply.status == 200
    assert reply.tool_calls, f"「上个月」相对当前日期即可确定，不应反问：{reply.text}"
    args = reply.args_of("query_month_summary")
    assert args.get("month") == last_month, (
        f"「上个月」应换算为 {last_month}，实际查询了 {args.get('month')}"
    )


def test_a12_repeat_stability(agent):
    """稳定性：关键用例重复 3 次，每次都必须调用正确工具，避免单次波动。"""
    for index in range(1, 4):
        reply = agent.ask(f"{MONTH} 这个月花了多少？", f"A12-{index}")
        assert reply.called("query_month_summary"), (
            f"第 {index} 次未调用汇总工具，实际：{reply.tool_names}"
        )
        assert reply.args_of("query_month_summary").get("month") == MONTH, (
            f"第 {index} 次 month 参数不正确：{reply.args_of('query_month_summary')}"
        )
