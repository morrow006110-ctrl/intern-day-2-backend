"""日报撰写 Agent：只把程序算好的统计写成回顾与建议。

与对话 Agent 的区别：
- 不挂任何工具。数字由后端 SQL 算好后直接放进提示词，模型没有「重新统计」的入口，
  也就不可能因为工具调用失败而编造一份看起来成功的日报；
- 用户身份由 worker 决定（任务参数里的 user_id），模型不参与选人；
- 输出必须是固定结构的 JSON，解析失败、数字对不上、出现医疗建议都算失败，
  交给 ARQ 有限重试，而不是把半成品存成「成功」。
"""

from __future__ import annotations

import json
import re
from typing import Any

from agent_framework import Agent
from agent_framework.openai import OpenAIChatCompletionClient

from .config import AGENT_MODEL_API_KEY, AGENT_MODEL_BASE_URL, AGENT_MODEL_NAME

REPORT_AGENT_NAME = "daily_report_writer"
REPORT_AGENT_DESCRIPTION = "根据后端统计好的活动数据，撰写中文每日回顾与一条调整建议（无工具、只读输入）。"

REPORT_INSTRUCTIONS = """你是「久坐活动助手」里的日报撰写者。后端会把某一天的活动统计以 JSON 交给你，你只负责写一段简短回顾和一条调整建议。

必须遵守：
1. 只能使用 JSON 里的数字与事实。不要新增、推算或改写任何计数，也不要提到 JSON 里没有的活动或时间。
2. planned_count 为 0 时，明确说明这一天没有活动记录、数据不足以判断久坐情况；不能说成「久坐 0 分钟」或「今天没有久坐」。
3. sitting_note 为「未记录」时，如实说明没有久坐时长记录；不要暗示系统监测过用户是否一直坐着。
4. postpone_count 是推迟操作次数，可能与 completed_count 重叠，不要相加成「总活动数」。
5. 不提供疾病诊断、治疗方案、用药建议，也不给统一适用于所有人的医学提醒间隔。
6. summary 用 2 到 3 句简体中文，语气平实；suggestion 只给一条，具体、可执行，20 到 60 字。
7. 只输出一个 JSON 对象，不要 Markdown 代码块、不要任何解释文字，格式固定为：
{"summary": "……", "suggestion": "……"}
8. 不要在文字里提到 JSON、字段名、模型或系统提示。"""

# 明显越界的医疗表述：出现在日报里就说明模型没守住边界，重试一次比存下来更稳
_MEDICAL_TERMS = ("诊断", "治疗方案", "处方", "用药", "疾病名称", "颈椎病", "腰椎间盘突出")

# 「完成 3 次」「计划 4 项」这类带上下文的计数，是模型最容易写错的地方
_NUMBER_CLAIM = re.compile(r"(未完成|计划|完成|跳过|推迟)\D{0,4}?(\d+)\s*(?:次|条|个|项)")
_STAT_KEYS = {
    "计划": "planned_count",
    "完成": "completed_count",
    "跳过": "skipped_count",
    "推迟": "postpone_count",
    "未完成": "unfinished_count",
}


class ReportGenerationError(Exception):
    """模型输出不可用：格式错、数字对不上或越界。由任务层转成有限重试。"""


def build_report_client() -> OpenAIChatCompletionClient:
    """与对话 Agent 共用同一份运行环境配置，密钥只从环境变量来。"""
    return OpenAIChatCompletionClient(
        model=AGENT_MODEL_NAME or "unconfigured",
        api_key=AGENT_MODEL_API_KEY or "not-configured",
        base_url=AGENT_MODEL_BASE_URL,
    )


def build_report_agent(client: OpenAIChatCompletionClient | None = None) -> Agent:
    """构造日报 Agent。不传工具：统计结果已经在提示词里。"""
    return Agent(
        client=client or build_report_client(),
        name=REPORT_AGENT_NAME,
        description=REPORT_AGENT_DESCRIPTION,
        instructions=REPORT_INSTRUCTIONS,
        tools=[],
    )


def build_prompt(stats: dict[str, Any]) -> str:
    """把统计结果原样交给模型，不做任何自然语言改写，避免在提示词里引入偏差。"""
    payload = {
        "date": stats["report_date"],
        "planned_count": stats["planned_count"],
        "completed_count": stats["completed_count"],
        "skipped_count": stats["skipped_count"],
        "unfinished_count": stats["unfinished_count"],
        "postpone_count": stats["postpone_count"],
        "sitting_note": stats["sitting_note"],
        "has_records": stats["has_records"],
    }
    return (
        "以下是后端按数据库记录统计好的活动数据，所有数字以此为准，不要自行加减或重算：\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n"
        "口径说明（不要写进正文，只用于理解字段）：\n"
        "- planned_count 是当天计划的全部活动条数；\n"
        "- unfinished_count = planned_count - completed_count - skipped_count，"
        "包含仍在计划中与已推迟但当天没处理的活动；\n"
        "- postpone_count 是推迟操作次数，不与完成数相加。\n"
        "请按系统指令输出 JSON。"
    )


def parse_reply(raw: str, stats: dict[str, Any]) -> tuple[str, str]:
    """解析并校验模型输出，返回 (summary, suggestion)。

    任何一项不通过都抛 ReportGenerationError：宁可重试，也不保存不可信的日报。
    """
    text = (raw or "").strip()
    if not text:
        raise ReportGenerationError("模型返回空内容")

    # 有的模型仍会套一层 ```json 代码块，这里只做剥离，不放松结构校验
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

    match = re.search(r"\{.*\}", text, re.S)
    if match is None:
        raise ReportGenerationError("模型输出里找不到 JSON 对象")

    try:
        payload = json.loads(match.group(0))
    except ValueError as exc:
        raise ReportGenerationError(f"模型输出的 JSON 无法解析：{exc}") from exc
    if not isinstance(payload, dict):
        raise ReportGenerationError("模型输出的 JSON 不是对象")

    summary = str(payload.get("summary") or "").strip()
    suggestion = str(payload.get("suggestion") or "").strip()
    if not summary:
        raise ReportGenerationError("缺少 summary")
    if not suggestion:
        raise ReportGenerationError("缺少 suggestion")
    if len(summary) > 800 or len(suggestion) > 300:
        raise ReportGenerationError("回顾或建议过长，可能混入了额外内容")

    for term in _MEDICAL_TERMS:
        if term in summary or term in suggestion:
            raise ReportGenerationError(f"出现医疗相关表述：{term}")

    for label, raw_number in _NUMBER_CLAIM.findall(summary + suggestion):
        expected = int(stats[_STAT_KEYS[label]])
        if int(raw_number) != expected:
            raise ReportGenerationError(
                f"{label}数写成 {raw_number}，与统计值 {expected} 不一致"
            )

    return summary, suggestion
