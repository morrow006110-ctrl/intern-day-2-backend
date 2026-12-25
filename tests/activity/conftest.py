"""活动接口测试的公共准备。

只通过 HTTP 打接口，不 import 项目代码；测的是浏览器真正走的那条链路。
为了不污染演示库，这里会为每次测试会话启动一个独立的 uvicorn 后端子进程，
使用 pytest 临时目录里的独立 SQLite，并现场注册一个测试账号（不依赖 .env 里的
DEMO_PASSWORD）。测试结束后进程退出，临时库随临时目录一起清理。
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

_BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_USERNAME = "activity_tester"
TEST_PASSWORD = "secret-123"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until_healthy(base_url: str, proc: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"测试后端提前退出（退出码 {proc.returncode}）")
        try:
            response = httpx.get(f"{base_url}/health", timeout=1)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("测试后端启动超时")


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory):
    """独立临时库 + 独立端口的测试后端，避免测试写入演示数据。"""
    db_path = tmp_path_factory.mktemp("activity-api") / "test.db"
    port = _free_port()
    env = os.environ.copy()
    env["DATABASE_PATH"] = str(db_path)
    # 测试不涉及日报队列，避免误连共享 Redis 影响别的东西
    env["REDIS_URL"] = env.get("REDIS_URL", "redis://127.0.0.1:6399/0")
    src_dir = _BACKEND_DIR / "src"
    env["PYTHONPATH"] = str(src_dir) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "ledger_backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(_BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_healthy(base_url, proc)
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="session")
def token(server: str) -> str:
    with httpx.Client(timeout=30) as client:
        response = client.post(
            f"{server}/auth/register",
            json={
                "username": TEST_USERNAME,
                "password": TEST_PASSWORD,
                "display_name": "活动测试用户",
            },
        )
    assert response.status_code == 201, f"注册测试账号失败：{response.status_code} {response.text}"
    return response.json()["token"]


@pytest.fixture(scope="session")
def api(server: str, token: str):
    with httpx.Client(
        base_url=server,
        timeout=30,
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        yield client
