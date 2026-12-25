"""助手对话的后端存储：会话与消息。

为什么要这一层：抽屉里的问答原本只存在浏览器内存里，刷新就没了。
这里把「一次会话 + 若干轮问答」落到库里，全部按 user_id 过滤，
别人的会话即使拿到 id 也读不到、删不掉。

约定：
- 一轮问答写成两条记录（user 一次、assistant 一次），按 id 升序即真实顺序；
- 会话标题取首条提问的前 TITLE_LIMIT 个字，之后不再自动改；
- 助手回复只保存最终文本，不保存工具调用过程与事件流。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:  # 与活动模块一致：容器默认 UTC，这里固定北京时间
    _TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # pragma: no cover - 精简镜像可能不带 tzdata
    _TZ = timezone(timedelta(hours=8))

DEFAULT_TITLE = "新对话"
TITLE_LIMIT = 20
CONTENT_LIMIT = 2000
ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"
VALID_ROLES = (ROLE_USER, ROLE_ASSISTANT)


def now_local() -> datetime:
    return datetime.now(_TZ)


def _now_str() -> str:
    return now_local().strftime("%Y-%m-%d %H:%M:%S")


def make_title(content: str) -> str:
    """把首条提问压成一行标题：换行压成空格，超长截断加省略号。"""
    flat = " ".join(content.split())
    if not flat:
        return DEFAULT_TITLE
    return flat if len(flat) <= TITLE_LIMIT else f"{flat[:TITLE_LIMIT]}…"


def _conversation_row(
    conn: sqlite3.Connection, user_id: int, conversation_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT id, title, created_at, updated_at
        FROM agent_conversations
        WHERE id = ? AND user_id = ?
        """,
        (conversation_id, user_id),
    ).fetchone()


def _to_summary(row: sqlite3.Row, message_count: int, last_message: str | None) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "message_count": message_count,
        "last_message": last_message,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_conversation(
    conn: sqlite3.Connection, user_id: int, title: str | None = None
) -> dict[str, Any]:
    now = _now_str()
    clean = (title or "").strip() or DEFAULT_TITLE
    cursor = conn.execute(
        """
        INSERT INTO agent_conversations (user_id, title, created_at, updated_at)
        VALUES (?, ?, ?, ?)
        """,
        (user_id, clean[:TITLE_LIMIT], now, now),
    )
    return {
        "id": int(cursor.lastrowid),
        "title": clean[:TITLE_LIMIT],
        "message_count": 0,
        "last_message": None,
        "created_at": now,
        "updated_at": now,
    }


def list_conversations(
    conn: sqlite3.Connection, user_id: int, limit: int = 30
) -> list[dict[str, Any]]:
    """按最近活跃倒序返回会话，附带消息数与最后一条内容摘要。"""
    rows = conn.execute(
        """
        SELECT c.id, c.title, c.created_at, c.updated_at,
               COUNT(m.id) AS message_count,
               (
                   SELECT content FROM agent_messages
                   WHERE conversation_id = c.id
                   ORDER BY id DESC LIMIT 1
               ) AS last_message
        FROM agent_conversations AS c
        LEFT JOIN agent_messages AS m ON m.conversation_id = c.id
        WHERE c.user_id = ?
        GROUP BY c.id
        ORDER BY c.updated_at DESC, c.id DESC
        LIMIT ?
        """,
        (user_id, max(1, min(limit, 100))),
    ).fetchall()

    result = []
    for row in rows:
        last = row["last_message"]
        if isinstance(last, str) and len(last) > 60:
            last = f"{last[:60]}…"
        result.append(_to_summary(row, int(row["message_count"]), last))
    return result


def list_messages(conn: sqlite3.Connection, conversation_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, role, content, created_at
        FROM agent_messages
        WHERE conversation_id = ?
        ORDER BY id
        """,
        (conversation_id,),
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def get_conversation(
    conn: sqlite3.Connection, user_id: int, conversation_id: int
) -> dict[str, Any] | None:
    """返回会话详情（含消息）。不属于该用户时返回 None，接口层统一转 404。"""
    row = _conversation_row(conn, user_id, conversation_id)
    if row is None:
        return None
    messages = list_messages(conn, conversation_id)
    last = messages[-1]["content"] if messages else None
    if isinstance(last, str) and len(last) > 60:
        last = f"{last[:60]}…"
    detail = _to_summary(row, len(messages), last)
    detail["messages"] = messages
    return detail


def append_message(
    conn: sqlite3.Connection,
    user_id: int,
    conversation_id: int,
    role: str,
    content: str,
) -> dict[str, Any] | None:
    """往会话里追加一条消息，同时刷新 updated_at。

    会话不存在或不属于该用户时返回 None；title 规则不满足时由接口层校验。
    """
    row = _conversation_row(conn, user_id, conversation_id)
    if row is None:
        return None

    now = _now_str()
    cursor = conn.execute(
        """
        INSERT INTO agent_messages (conversation_id, role, content, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (conversation_id, role, content, now),
    )

    # 首条提问到达时把占位标题换成真实问题，之后不再动
    if role == ROLE_USER and row["title"] == DEFAULT_TITLE:
        conn.execute(
            "UPDATE agent_conversations SET title = ?, updated_at = ? WHERE id = ?",
            (make_title(content), now, conversation_id),
        )

    conn.execute(
        "UPDATE agent_conversations SET updated_at = ? WHERE id = ?",
        (now, conversation_id),
    )

    return {
        "id": int(cursor.lastrowid),
        "role": role,
        "content": content,
        "created_at": now,
    }


def delete_conversation(
    conn: sqlite3.Connection, user_id: int, conversation_id: int
) -> bool:
    """删除自己的会话与其中消息；不属于该用户时返回 False。"""
    row = _conversation_row(conn, user_id, conversation_id)
    if row is None:
        return False
    conn.execute("DELETE FROM agent_messages WHERE conversation_id = ?", (conversation_id,))
    conn.execute(
        "DELETE FROM agent_conversations WHERE id = ? AND user_id = ?",
        (conversation_id, user_id),
    )
    return True
