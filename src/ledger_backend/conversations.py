"""助手对话接口：会话的创建、列表、详情、追加消息与删除。

这几个接口只负责存取，不参与模型调用；问答本身仍走 POST /agent 的事件流。
前端在每轮问答前后各写一条消息，于是「刷新/换设备还能接着看」由后端保证。

所有查询与删除都带 user_id，别人的会话即使拿到 id 也返回 404，
不区分「不存在」与「不是你的」，避免用状态码探测他人数据。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from . import agent_chat_service as svc
from .db import get_conn
from .deps import CurrentUser
from .schemas import (
    ChatMessageIn,
    ChatMessageOut,
    ConversationCreate,
    ConversationDetail,
    ConversationListResponse,
    ConversationOut,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])

NOT_FOUND_DETAIL = "会话不存在"
MAX_CONTENT = svc.CONTENT_LIMIT


@router.get(
    "",
    response_model=ConversationListResponse,
    summary="我的助手会话列表（需登录）",
)
def read_conversations(
    user: CurrentUser,
    limit: int = Query(default=30, ge=1, le=100, description="最多返回多少个会话"),
) -> ConversationListResponse:
    with get_conn() as conn:
        items = svc.list_conversations(conn, user["id"], limit)
    return ConversationListResponse(items=items, total=len(items))


@router.post(
    "",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
    summary="新建一个助手会话（需登录）",
)
def create_conversation(
    payload: ConversationCreate, user: CurrentUser
) -> ConversationOut:
    with get_conn() as conn:
        data = svc.create_conversation(conn, user["id"], payload.title)
    return ConversationOut(**data)


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetail,
    summary="读取会话与其中的消息（需登录）",
)
def read_conversation(conversation_id: int, user: CurrentUser) -> ConversationDetail:
    with get_conn() as conn:
        data = svc.get_conversation(conn, user["id"], conversation_id)
    if data is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return ConversationDetail(**data)


@router.post(
    "/{conversation_id}/messages",
    response_model=ChatMessageOut,
    status_code=status.HTTP_201_CREATED,
    summary="往会话里追加一条消息（需登录）",
)
def append_message(
    conversation_id: int, payload: ChatMessageIn, user: CurrentUser
) -> ChatMessageOut:
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=422, detail="消息内容不能为空")
    if len(content) > MAX_CONTENT:
        raise HTTPException(
            status_code=422, detail=f"消息不能超过 {MAX_CONTENT} 个字"
        )
    with get_conn() as conn:
        data = svc.append_message(
            conn, user["id"], conversation_id, payload.role, content
        )
    if data is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return ChatMessageOut(**data)


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除会话及其消息（需登录）",
)
def delete_conversation(conversation_id: int, user: CurrentUser) -> None:
    with get_conn() as conn:
        removed = svc.delete_conversation(conn, user["id"], conversation_id)
    if not removed:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
