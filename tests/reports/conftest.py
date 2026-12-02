"""日报测试的公共准备。

用临时 SQLite 直接测服务层，不走 HTTP：
统计口径和幂等是纯数据库逻辑，不需要真的调模型，也不该污染练习库。
"""

from __future__ import annotations

import sqlite3

import pytest

from ledger_backend import db

TEST_USER = "daily-report-test"


@pytest.fixture()
def conn(tmp_path, monkeypatch) -> sqlite3.Connection:
    """独立数据库：把 DATABASE_PATH 指到临时目录后建表。"""
    monkeypatch.setattr(db, "DATABASE_PATH", tmp_path / "reports-test.db")
    db.init_schema()
    connection = db.connect()
    connection.execute(
        """
        INSERT INTO users (username, display_name, password_hash, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (TEST_USER, "日报测试", "not-a-real-hash", "2027-04-01 00:00:00"),
    )
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture()
def user_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM users WHERE username = ?", (TEST_USER,)).fetchone()
    assert row is not None
    return int(row["id"])


def add_plan(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    day: str = "2027-04-05",
    status: str = "planned",
    postpone: int = 0,
    at: str = "10:00",
) -> int:
    """插一条活动记录，字段够用即可。"""
    cursor = conn.execute(
        """
        INSERT INTO activity_plans (
            user_id, plan_date, activity_type, title, description,
            scheduled_at, status, source, postpone_count, created_at, updated_at
        ) VALUES (?, ?, 'walk', '站起来走动', '离开座位走一小段。', ?, ?, 'auto', ?, ?, ?)
        """,
        (user_id, day, at, status, postpone, "2027-04-05 09:00:00", "2027-04-05 09:00:00"),
    )
    conn.commit()
    return int(cursor.lastrowid or 0)
