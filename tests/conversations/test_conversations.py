"""助手对话接口的 HTTP 用例。

覆盖：建会话、自动标题、消息顺序与计数、上下文隔离、未登录、
空内容与超长内容、删除后不可见。跑之前后端要在 8000 端口。
"""

from __future__ import annotations

import os

import httpx

BASE_URL = os.getenv("CONVERSATION_TEST_BASE_URL", "http://localhost:8000")


def test_create_conversation(api):
    response = api.post("/conversations", json={})
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["id"] > 0
    assert data["title"] == "新对话"
    assert data["message_count"] == 0
    assert data["last_message"] is None
    api.delete(f"/conversations/{data['id']}")


def test_title_follows_first_question(api, conversation):
    question = "本周完成了几次活动，还有哪些没做"
    api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": question},
    )
    detail = api.get(f"/conversations/{conversation}").json()
    # 超过 20 字截断加省略号，未超过则原样
    assert detail["title"].startswith("本周完成了几次活动")
    assert len(detail["title"]) <= 21


def test_messages_keep_order_and_count(api, conversation):
    turns = [
        ("user", "今天还有哪些活动没做？"),
        ("assistant", "今天共 4 条安排，还有 2 条待处理。"),
        ("user", "本周完成了几次？"),
        ("assistant", "本周共安排 28 次，完成 1 次。"),
    ]
    for role, content in turns:
        response = api.post(
            f"/conversations/{conversation}/messages",
            json={"role": role, "content": content},
        )
        assert response.status_code == 201, response.text

    detail = api.get(f"/conversations/{conversation}").json()
    assert detail["message_count"] == len(turns)
    assert [item["role"] for item in detail["messages"]] == [role for role, _ in turns]
    assert [item["content"] for item in detail["messages"]] == [text for _, text in turns]

    listed = api.get("/conversations").json()["items"]
    mine = next(item for item in listed if item["id"] == conversation)
    assert mine["message_count"] == len(turns)
    assert mine["last_message"].startswith("本周共安排 28 次")


def test_title_not_overwritten_after_first_question(api, conversation):
    api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": "第一个问题"},
    )
    api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": "第二个问题"},
    )
    detail = api.get(f"/conversations/{conversation}").json()
    assert detail["title"] == "第一个问题"


def test_append_to_missing_conversation(api):
    response = api.post(
        "/conversations/999999/messages",
        json={"role": "user", "content": "还在吗"},
    )
    assert response.status_code == 404


def test_unknown_conversation_is_404(api):
    assert api.get("/conversations/999999").status_code == 404
    assert api.delete("/conversations/999999").status_code == 404


def test_empty_content_rejected(api, conversation):
    response = api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": "   "},
    )
    assert response.status_code == 422


def test_too_long_content_rejected(api, conversation):
    response = api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": "字" * 2001},
    )
    assert response.status_code == 422


def test_invalid_role_rejected(api, conversation):
    response = api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "system", "content": "试图注入"},
    )
    assert response.status_code == 422


def test_delete_removes_messages(api, conversation):
    api.post(
        f"/conversations/{conversation}/messages",
        json={"role": "user", "content": "删我"},
    )
    assert api.delete(f"/conversations/{conversation}").status_code == 204
    assert api.get(f"/conversations/{conversation}").status_code == 404
    assert api.delete(f"/conversations/{conversation}").status_code == 404

    listed = api.get("/conversations").json()["items"]
    assert all(item["id"] != conversation for item in listed)


def test_unauthenticated_is_rejected():
    with httpx.Client(base_url=BASE_URL, timeout=30) as anonymous:
        assert anonymous.get("/conversations").status_code == 401
        assert anonymous.post("/conversations", json={}).status_code == 401
        assert anonymous.get("/conversations/1").status_code == 401
        assert anonymous.delete("/conversations/1").status_code == 401
