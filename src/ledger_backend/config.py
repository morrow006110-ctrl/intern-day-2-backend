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
DEMO_DISPLAY_NAME = os.getenv("DEMO_DISPLAY_NAME", "练习用户")
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
