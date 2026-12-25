"""应用配置：从环境变量读取，本地开发时兼容 .env 文件。

源码与 Git 中不保存任何真实密码或密钥，真实值只放在本机 .env（已忽略）。
"""

from __future__ import annotations

import os
from pathlib import Path

# src/ledger_backend/config.py -> 仓库根目录
BASE_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取：只支持 KEY=VALUE，已存在的环境变量优先。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")

_database_path = Path(os.getenv("DATABASE_PATH", "data/app.db"))
DATABASE_PATH = _database_path if _database_path.is_absolute() else BASE_DIR / _database_path

SESSION_TTL_MINUTES = int(os.getenv("SESSION_TTL_MINUTES", "120"))

CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]

DEMO_USERNAME = os.getenv("DEMO_USERNAME", "demo")
DEMO_DISPLAY_NAME = os.getenv("DEMO_DISPLAY_NAME", "温隅客")
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")

# ---- Agent 模型配置 ----
# 服务地址、模型名称、密钥全部来自运行环境（本机 .env 或容器环境变量），
# 不写进代码、不写进镜像构建参数、不注入前端构建产物。
AGENT_MODEL_BASE_URL = os.getenv("AGENT_MODEL_BASE_URL", "").strip() or None
AGENT_MODEL_NAME = os.getenv("AGENT_MODEL_NAME", "").strip()
AGENT_MODEL_API_KEY = os.getenv("AGENT_MODEL_API_KEY", "").strip()

# 三项齐全才算配置完成；缺任意一项时接口仍可访问，但会在调用模型时明确报错
AGENT_MODEL_READY = bool(AGENT_MODEL_NAME and AGENT_MODEL_API_KEY)

# ---- 每日总结（Redis + ARQ）----
# 容器内用 Compose 服务名 redis；本机直接跑进程时改成 redis://localhost:6379/0
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0").strip()

# 调度时区必须显式配置：容器默认 UTC，凌晨 00:05 会算成北京时间 08:05
REPORT_TIMEZONE = os.getenv("REPORT_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"

# 每天生成「前一天」日报的时刻，默认 00:05
REPORT_CRON_HOUR = int(os.getenv("REPORT_CRON_HOUR", "0"))
REPORT_CRON_MINUTE = int(os.getenv("REPORT_CRON_MINUTE", "5"))

# 日报任务：模型调用失败时的有限重试次数与等待秒数
REPORT_JOB_MAX_TRIES = int(os.getenv("REPORT_JOB_MAX_TRIES", "3"))
REPORT_JOB_RETRY_DELAY = int(os.getenv("REPORT_JOB_RETRY_DELAY", "30"))

# 单个日报任务的执行上限（秒）；模型偶发慢响应不应该把 worker 卡死
REPORT_JOB_TIMEOUT = int(os.getenv("REPORT_JOB_TIMEOUT", "180"))
