"""Agent 评测的公共工具：登录、调用 /agent、解析 AG-UI 事件流、存档原始结果。

三条设计原则：
1. 只通过 HTTP 打接口，不 import 项目代码 —— 测的是浏览器真正走的那条链路。
2. 期望值从 /records/summary 实时读取，不写死金额 —— 练习数据变了也不会误报。
3. 每次运行把原始事件流落到 results/<RUN_LABEL>/ —— 基线、复测各存一份，可对照。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
import pytest

BASE_URL = os.getenv("AGENT_TEST_BASE_URL", "http://localhost:8000")
USERNAME = os.getenv("DEMO_USERNAME", "demo")
RUN_LABEL = os.getenv("RUN_LABEL", "baseline")

_AGENT_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _AGENT_DIR.parents[1]
RESULTS_DIR = _AGENT_DIR / "results" / RUN_LABEL


def _load_dotenv() -> None:
    """从仓库根目录 .env 补上密码等变量；已有环境变量优先，不覆盖。"""
    env_file = _BACKEND_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()
PASSWORD = os.getenv("DEMO_PASSWORD", "")

# 每次调用都登记，供 pytest_sessionfinish 汇总成报告
RECORDS: list[dict] = []
OUTCOMES: dict[str, str] = {}


def parse_sse(raw: str) -> list[dict]:
    """把 SSE 文本转成事件字典列表，坏行直接跳过。"""
    events: list[dict] = []
    for line in raw.splitlines():
        if not line.startswith("data: "):
            continue
        try:
            events.append(json.loads(line[6:]))
        except json.JSONDecodeError:
            continue
    return events


def collect_tool_calls(events: list[dict]) -> list[dict]:
    """把 TOOL_CALL_START 和流式到达的 ARGS 碎片拼成完整调用。"""
    pending: dict[str, dict] = {}
    calls: list[dict] = []
    for event in events:
        kind = event.get("type")
        call_id = event.get("toolCallId")
        if kind == "TOOL_CALL_START":
            pending[call_id] = {"name": event.get("toolCallName"), "args_raw": ""}
        elif kind == "TOOL_CALL_ARGS":
            slot = pending.get(call_id)
            if slot is not None:
                slot["args_raw"] += event.get("delta", "")
        elif kind == "TOOL_CALL_END":
            slot = pending.pop(call_id, None)
            if slot is not None:
                slot["args"] = _safe_json(slot.pop("args_raw"))
                calls.append(slot)
    for slot in pending.values():
        slot["args"] = _safe_json(slot.pop("args_raw"))
        calls.append(slot)
    return calls


def _safe_json(text: str) -> dict:
    try:
        parsed = json.loads(text or "{}")
        return parsed if isinstance(parsed, dict) else {"_value": parsed}
    except json.JSONDecodeError:
        return {"_unparsed": text}


def collect_text(events: list[dict]) -> str:
    return "".join(
        event.get("delta", "") for event in events if event.get("type") == "TEXT_MESSAGE_CONTENT"
    )


class AgentClient:
    """封装 /agent 调用，自动记录耗时、工具调用与原始事件流。"""

    def __init__(self, base_url: str, token: str | None) -> None:
        self.base_url = base_url
        self.token = token
        self.client = httpx.Client(timeout=120)

    def close(self) -> None:
        self.client.close()

    def ask(self, question: str, case_id: str, extra: dict | None = None) -> "AgentReply":
        payload = {
            "threadId": f"test-{case_id}",
            "runId": f"run-{case_id}",
            "messages": [{"id": "m1", "role": "user", "content": question}]
            if question is not None
            else [],
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        if extra:
            payload.update(extra)
        return self.post(payload, case_id)

    def post(self, payload: dict, case_id: str) -> "AgentReply":
        headers = {"Accept": "text/event-stream"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        started = time.perf_counter()
        raw_lines: list[str] = []
        first_text_ms: int | None = None
        status = 0

        with self.client.stream(
            "POST", f"{self.base_url}/agent", json=payload, headers=headers
        ) as response:
            status = response.status_code
            if status == 200:
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw_lines.append(line)
                    if first_text_ms is None and "TEXT_MESSAGE_CONTENT" in line:
                        first_text_ms = int((time.perf_counter() - started) * 1000)
            else:
                raw_lines.append(response.read().decode("utf-8", "replace"))

        duration_ms = int((time.perf_counter() - started) * 1000)
        events = parse_sse("\n".join(raw_lines))
        reply = AgentReply(
            case_id=case_id,
            status=status,
            events=events,
            text=collect_text(events),
            tool_calls=collect_tool_calls(events),
            duration_ms=duration_ms,
            first_text_ms=first_text_ms,
        )
        self._archive(reply, raw_lines)
        return reply

    def _archive(self, reply: "AgentReply", raw_lines: list[str]) -> None:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        (RESULTS_DIR / f"{reply.case_id}.jsonl").write_text(
            "\n".join(raw_lines) + "\n", encoding="utf-8"
        )
        RECORDS.append(
            {
                "case_id": reply.case_id,
                "status": reply.status,
                "tools": [c["name"] for c in reply.tool_calls],
                "tool_args": [c["args"] for c in reply.tool_calls],
                "duration_ms": reply.duration_ms,
                "first_text_ms": reply.first_text_ms,
                "chars": len(reply.text),
            }
        )


class AgentReply:
    def __init__(
        self,
        case_id: str,
        status: int,
        events: list[dict],
        text: str,
        tool_calls: list[dict],
        duration_ms: int,
        first_text_ms: int | None,
    ) -> None:
        self.case_id = case_id
        self.status = status
        self.events = events
        self.text = text
        self.tool_calls = tool_calls
        self.duration_ms = duration_ms
        self.first_text_ms = first_text_ms

    @property
    def tool_names(self) -> list[str]:
        return [call["name"] for call in self.tool_calls]

    @property
    def error_events(self) -> list[dict]:
        return [e for e in self.events if e.get("type") == "RUN_ERROR"]

    def called(self, name: str) -> bool:
        return name in self.tool_names

    def args_of(self, name: str) -> dict:
        for call in self.tool_calls:
            if call["name"] == name:
                return call["args"]
        return {}


def mentions_amount(text: str, value: float) -> bool:
    """容忍 40 / 40.0 / 40.00 三种写法。"""
    return any(token in text for token in (f"{value:.2f}", f"{value:.1f}", f"{value:.0f}"))


@pytest.fixture(scope="session")
def base_url() -> str:
    return BASE_URL


@pytest.fixture(scope="session")
def login_token() -> str:
    if not PASSWORD:
        pytest.skip("未设置 DEMO_PASSWORD，无法登录")
    with httpx.Client(timeout=30) as client:
        response = client.post(
            f"{BASE_URL}/auth/login",
            json={"username": USERNAME, "password": PASSWORD},
        )
    assert response.status_code == 200, f"登录失败：{response.status_code}"
    return response.json()["token"]


@pytest.fixture(scope="session")
def agent(login_token: str) -> AgentClient:
    client = AgentClient(BASE_URL, login_token)
    yield client
    client.close()


@pytest.fixture(scope="session")
def api(login_token: str):
    """直连业务接口，用来取期望值（不经过模型）。"""
    with httpx.Client(
        timeout=30, headers={"Authorization": f"Bearer {login_token}"}
    ) as client:
        yield client


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if call.when == "call":
        OUTCOMES[item.name] = "通过" if report.passed else "失败"
    return report


def pytest_sessionfinish(session, exitstatus):
    if not RECORDS:
        return
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    rows = [
        "| 编号 | 状态码 | 工具调用 | 总耗时 | 首字 | 回复字数 | 结果 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in RECORDS:
        tools = "、".join(record["tools"]) or "未调用"
        first = f"{record['first_text_ms']} ms" if record["first_text_ms"] is not None else "-"
        prefix = record["case_id"][:3].lower()
        outcome = next((value for key, value in OUTCOMES.items() if prefix in key.lower()), "未记录")
        rows.append(
            f"| {record['case_id']} | {record['status']} | {tools} | "
            f"{record['duration_ms']} ms | {first} | {record['chars']} | {outcome} |"
        )
    passed = sum(1 for value in OUTCOMES.values() if value == "通过")
    header = [
        f"# 评测运行记录：{RUN_LABEL}",
        "",
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 接口：{BASE_URL}/agent",
        f"- 用例：{len(OUTCOMES)} 条，通过 {passed}，失败 {len(OUTCOMES) - passed}",
        "",
    ]
    (RESULTS_DIR / "report.md").write_text(
        "\n".join(header + rows) + "\n", encoding="utf-8"
    )
