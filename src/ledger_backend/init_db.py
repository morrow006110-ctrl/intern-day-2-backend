"""本地初始化脚本：建表并创建虚构练习账号。

真实密码只从本机环境变量或 .env 读取，不写入源码、日志与 Git。
用法：cp .env.example .env 并在 .env 中设置 DEMO_PASSWORD，然后
    uv run python -m ledger_backend.init_db
"""

from __future__ import annotations

import sys

from . import security
from .config import DATABASE_PATH, DEMO_DISPLAY_NAME, DEMO_PASSWORD, DEMO_USERNAME
from .db import get_conn, init_schema


def main() -> int:
    if not DEMO_PASSWORD:
        print(
            "缺少 DEMO_PASSWORD：请先 cp .env.example .env 并在 .env 中设置练习账号密码。",
            file=sys.stderr,
        )
        return 1

    init_schema()
    password_hash = security.hash_password(DEMO_PASSWORD)
    created_at = security.format_time(security.utc_now())

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (DEMO_USERNAME,)
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (DEMO_USERNAME, DEMO_DISPLAY_NAME, password_hash, created_at),
            )
            action = "已创建"
        else:
            # 重复执行时重置密码，方便演练前统一密码
            conn.execute(
                "UPDATE users SET password_hash = ?, display_name = ? WHERE username = ?",
                (password_hash, DEMO_DISPLAY_NAME, DEMO_USERNAME),
            )
            action = "已更新"

    print(f"练习账号 {action}：{DEMO_USERNAME}（密码来自本机 .env，未打印）")
    print(f"数据库文件：{DATABASE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
