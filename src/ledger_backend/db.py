"""SQLite 连接与建表。

练习用单文件数据库（默认 data/app.db），通过 compose volume 持久化。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from .config import DATABASE_PATH

# 活动安排表单独拿出来：新库建表和旧库迁移（重建表）共用同一份定义，避免两处漂移
_ACTIVITY_PLANS_TABLE = """
-- 每条活动安排：计划日期 + 计划时刻（HH:MM），状态只允许四种
CREATE TABLE IF NOT EXISTS activity_plans (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan_date        TEXT    NOT NULL,
    activity_type    TEXT    NOT NULL
                     CHECK (activity_type IN ('walk', 'water', 'stretch', 'stand', 'custom')),
    title            TEXT    NOT NULL,
    description      TEXT    NOT NULL,
    scheduled_at     TEXT    NOT NULL,
    status           TEXT    NOT NULL
                     CHECK (status IN ('planned', 'completed', 'postponed', 'skipped')),
    source           TEXT    NOT NULL CHECK (source IN ('auto', 'agent', 'template')),
    template_id      INTEGER REFERENCES activity_templates(id) ON DELETE SET NULL,
    duration_minutes INTEGER
                     CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 480),
    postponed_from   TEXT,
    postpone_count   INTEGER NOT NULL DEFAULT 0,
    skip_reason      TEXT,
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL
);
"""

SCHEMA = (
    """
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

-- 自定义活动模板：用户自己的常用活动快捷方式
-- 归档只写 archived_at，不删行；已创建的活动复制了标题与说明，不受模板后续改动影响
CREATE TABLE IF NOT EXISTS activity_templates (
    id                         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id                    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title                      TEXT    NOT NULL,
    description                TEXT    NOT NULL,
    suggested_duration_minutes INTEGER
                               CHECK (suggested_duration_minutes IS NULL
                                      OR suggested_duration_minutes BETWEEN 1 AND 480),
    archived_at                TEXT,
    created_at                 TEXT    NOT NULL,
    updated_at                 TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_templates_user
    ON activity_templates(user_id, archived_at);
"""
    + _ACTIVITY_PLANS_TABLE
    + """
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

-- 每日活动总结：一个用户一天只有一份有效日报
-- 唯一约束是幂等的最后一道保险：任务重复执行、worker 重启都不会多出一行
CREATE TABLE IF NOT EXISTS daily_reports (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- 记录所属的自然日（Asia/Shanghai），不是生成时间
    report_date       TEXT    NOT NULL,
    planned_count     INTEGER NOT NULL DEFAULT 0,
    completed_count   INTEGER NOT NULL DEFAULT 0,
    skipped_count     INTEGER NOT NULL DEFAULT 0,
    unfinished_count  INTEGER NOT NULL DEFAULT 0,
    -- 推迟操作次数：同一活动推迟两次记 2，与「完成数」可能重叠
    postpone_count    INTEGER NOT NULL DEFAULT 0,
    -- 用户自报的久坐情况；当前没有采集入口，固定为「未记录」
    sitting_note      TEXT    NOT NULL DEFAULT '未记录',
    summary_text      TEXT    NOT NULL DEFAULT '',
    suggestion_text   TEXT    NOT NULL DEFAULT '',
    status            TEXT    NOT NULL
                      CHECK (status IN ('pending', 'generating', 'completed', 'failed')),
    -- 失败原因给开发排查用，页面只展示概括提示
    error_message     TEXT,
    generated_at      TEXT,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL,
    UNIQUE (user_id, report_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_reports_user_date
    ON daily_reports(user_id, report_date DESC);
"""
)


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


def _activity_plans_needs_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'activity_plans'"
    ).fetchone()
    if row is None:
        return False
    sql = row["sql"] or ""
    columns = {info["name"] for info in conn.execute("PRAGMA table_info(activity_plans)")}
    return not (
        "template_id" in columns
        and "duration_minutes" in columns
        and "'custom'" in sql
        and "'template'" in sql
    )


def _migrate_activity_plans() -> None:
    """旧库升级：activity_plans 的 CHECK 约束不能直接 ALTER，只能重建表。

    SQLite 的 DDL 在事务里执行，BEGIN IMMEDIATE 先拿写锁，
    这样 api 与 worker 同时启动时只有一个进程会迁移，另一个看到新结构直接跳过。
    迁移只增列（template_id / duration_minutes 先置空）并放开枚举，不改写任何已有活动。
    """
    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if not _activity_plans_needs_rebuild(conn):
            conn.commit()
            return
        conn.execute("ALTER TABLE activity_plans RENAME TO activity_plans_legacy")
        conn.execute(_ACTIVITY_PLANS_TABLE)
        conn.execute(
            """
            INSERT INTO activity_plans (
                id, user_id, plan_date, activity_type, title, description,
                scheduled_at, status, source, postponed_from, postpone_count,
                skip_reason, template_id, duration_minutes, created_at, updated_at
            )
            SELECT id, user_id, plan_date, activity_type, title, description,
                   scheduled_at, status, source, postponed_from, postpone_count,
                   skip_reason, NULL, NULL, created_at, updated_at
            FROM activity_plans_legacy
            """
        )
        conn.execute("DROP TABLE activity_plans_legacy")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activity_plans_user_date "
            "ON activity_plans(user_id, plan_date, scheduled_at)"
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.execute("PRAGMA foreign_keys = ON")
        finally:
            conn.close()


def init_schema() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
    _migrate_activity_plans()
