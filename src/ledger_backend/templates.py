"""自定义活动模板接口：查看、新增、编辑、归档自己的模板。

所有读写都从登录身份取 owner（user_id），请求体不接受 user_id；
不存在或不属于当前用户的模板统一返回 404，不泄露他人数据。
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, status

from . import activity_service as svc
from .db import get_conn
from .deps import CurrentUser
from .schemas import (
    ActivityTemplateIn,
    ActivityTemplateListResponse,
    ActivityTemplateOut,
)

router = APIRouter(prefix="/activity-templates", tags=["activity-templates"])


def _to_out(row: sqlite3.Row) -> ActivityTemplateOut:
    return ActivityTemplateOut(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        suggested_duration_minutes=row["suggested_duration_minutes"],
        archived_at=row["archived_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("", response_model=ActivityTemplateListResponse, summary="查看我的活动模板（需登录）")
def list_templates(user: CurrentUser) -> ActivityTemplateListResponse:
    with get_conn() as conn:
        rows = svc.list_templates(conn, user["id"])
    items = [_to_out(row) for row in rows]
    return ActivityTemplateListResponse(items=items, total=len(items))


@router.post(
    "",
    response_model=ActivityTemplateOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增活动模板（需登录）",
)
def create_template(payload: ActivityTemplateIn, user: CurrentUser) -> ActivityTemplateOut:
    with get_conn() as conn:
        row = svc.create_template(conn, user["id"], payload.model_dump())
    return _to_out(row)


@router.put("/{template_id}", response_model=ActivityTemplateOut, summary="编辑活动模板（需登录）")
def update_template(
    template_id: int, payload: ActivityTemplateIn, user: CurrentUser
) -> ActivityTemplateOut:
    with get_conn() as conn:
        row = svc.update_template(conn, user["id"], template_id, payload.model_dump())
    return _to_out(row)


@router.post(
    "/{template_id}/archive",
    response_model=ActivityTemplateOut,
    summary="归档活动模板（需登录）",
)
def archive_template(template_id: int, user: CurrentUser) -> ActivityTemplateOut:
    """归档后不再出现在可选列表；此前用它创建的活动与历史记录不受影响。"""
    with get_conn() as conn:
        row = svc.archive_template(conn, user["id"], template_id)
    return _to_out(row)
