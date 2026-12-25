"""助手对话接口测试的公共准备。

与 tests/activity 同一原则：只通过 HTTP 打接口，不 import 项目代码，
需要后端已在 8000 端口运行。每个用例自建会话、结束自删，不给演示数据留垃圾。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

BASE_URL = os.getenv("CONVERSATION_TEST_BASE_URL", "http://localhost:8000")
USERNAME = os.getenv("DEMO_USERNAME", "demo")

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv() -> None:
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


@pytest.fixture(scope="session")
def token() -> str:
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
def api(token: str):
    with httpx.Client(
        base_url=BASE_URL,
        timeout=30,
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        yield client


@pytest.fixture
def conversation(api) -> Iterator[int]:
    """建一个临时会话，用例结束就删掉。"""
    response = api.post("/conversations", json={})
    assert response.status_code == 201, response.text
    conversation_id = response.json()["id"]
    try:
        yield conversation_id
    finally:
        api.delete(f"/conversations/{conversation_id}")
