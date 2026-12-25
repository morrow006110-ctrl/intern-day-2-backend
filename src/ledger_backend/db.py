"""SQLite 连接与建表。

练习用单文件数据库（默认 data/app.db），通过 compose volume 持久化。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from .config import DATABASE_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    display_name  TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT    NOT NULL UNIQUE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT    NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);

CREATE TABLE IF NOT EXISTS records (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL CHECK (kind IN ('income', 'expense')),
    amount     REAL    NOT NULL CHECK (amount > 0),
    category   TEXT    NOT NULL,
    date       TEXT    NOT NULL,
    note       TEXT,
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_records_user_date ON records(user_id, date DESC);

-- 久坐活动助手：用户的工作时段与提醒偏好，一个用户一行
CREATE TABLE IF NOT EXISTS activity_settings (
    user_id              INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    work_start           TEXT    NOT NULL,
    work_end             TEXT    NOT NULL,
    morning_start        TEXT    NOT NULL,
    morning_end          TEXT    NOT NULL,
    afternoon_start      TEXT    NOT NULL,
    afternoon_end        TEXT    NOT NULL,
    quiet_start          TEXT,
    quiet_end            TEXT,
    daily_target         INTEGER NOT NULL CHECK (daily_target BETWEEN 1 AND 8),
    remind_enabled       INTEGER NOT NULL CHECK (remind_enabled IN (0, 1)),
    remind_in_work_hours INTEGER NOT NULL CHECK (remind_in_work_hours IN (0, 1)),
    postpone_default     TEXT    NOT NULL CHECK (postpone_default IN ('next_slot', 'ask')),
    updated_at           TEXT    NOT NULL
);

-- 每条活动安排：计划日期 + 计划时刻（HH:MM），状态只允许四种
CREATE TABLE IF NOT EXISTS activity_plans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan_date      TEXT    NOT NULL,
    activity_type  TEXT    NOT NULL
                   CHECK (activity_type IN ('walk', 'water', 'stretch', 'stand')),
    title          TEXT    NOT NULL,
    description    TEXT    NOT NULL,
    scheduled_at   TEXT    NOT NULL,
    status         TEXT    NOT NULL
                   CHECK (status IN ('planned', 'completed', 'postponed', 'skipped')),
    source         TEXT    NOT NULL CHECK (source IN ('auto', 'agent')),
    postponed_from TEXT,
    postpone_count INTEGER NOT NULL DEFAULT 0,
    skip_reason    TEXT,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_plans_user_date
    ON activity_plans(user_id, plan_date, scheduled_at);

-- 助手对话：一次会话一行，标题取首条提问的前若干个字
CREATE TABLE IF NOT EXISTS agent_conversations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_conversations_user
    ON agent_conversations(user_id, updated_at DESC);

-- 一轮问答拆成两条：用户提问与助手回复各占一行，按 id 升序即真实顺序
CREATE TABLE IF NOT EXISTS agent_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL
                    REFERENCES agent_conversations(id) ON DELETE CASCADE,
    role            TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT    NOT NULL,
    created_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_messages_conversation
    ON agent_messages(conversation_id, id);
"""


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """每个请求独立连接，成功提交、异常回滚、结束关闭。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
