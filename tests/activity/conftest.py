"""活动助手接口测试的公共准备。

与 tests/agent 保持同一原则：只通过 HTTP 打接口，不 import 项目代码，
测的是浏览器真正走的那条链路。需要后端已经在 8000 端口运行。
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

BASE_URL = os.getenv("ACTIVITY_TEST_BASE_URL", "http://localhost:8000")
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
