"""自选功能接口：我的账目新增、按月查询、删除与月度汇总。

所有操作都强制带 user_id，一个用户看不到、也删不掉别人的账目。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response, status

from . import security
from .db import get_conn
from .deps import CurrentUser
from .schemas import RecordCreate, RecordListResponse, RecordOut, SummaryResponse

router = APIRouter(prefix="/records", tags=["records"])

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
MONTH_DESCRIPTION = "月份，格式 YYYY-MM"


@router.get("", response_model=RecordListResponse, summary="按月份查看我的账目（需登录）")
def list_records(
    user: CurrentUser,
    month: str = Query(pattern=MONTH_PATTERN, description=MONTH_DESCRIPTION),
) -> RecordListResponse:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, kind, amount, category, date, note, created_at
            FROM records
            WHERE user_id = ? AND date LIKE ?
            ORDER BY date DESC, id DESC
            """,
            (user["id"], f"{month}-%"),
        ).fetchall()
    items = [RecordOut(**dict(row)) for row in rows]
    return RecordListResponse(items=items, total=len(items))


@router.post(
    "",
    response_model=RecordOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增一笔账目（需登录）",
)
def create_record(payload: RecordCreate, user: CurrentUser) -> RecordOut:
    created_at = security.format_time(security.utc_now())
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO records (user_id, kind, amount, category, date, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                payload.kind,
                payload.amount,
                payload.category,
                payload.date.isoformat(),
                payload.note,
                created_at,
            ),
        )
        record_id = cursor.lastrowid

    return RecordOut(
        id=record_id,
        kind=payload.kind,
        amount=payload.amount,
        category=payload.category,
        date=payload.date.isoformat(),
        note=payload.note,
        created_at=created_at,
    )


@router.delete(
    "/{record_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除我的账目（需登录）"
)
def delete_record(record_id: int, user: CurrentUser) -> Response:
    with get_conn() as conn:
        deleted = conn.execute(
            "DELETE FROM records WHERE id = ? AND user_id = ?", (record_id, user["id"])
        ).rowcount
    if deleted == 0:
        # 不存在或不属于当前用户都返回 404，避免泄露他人数据是否存在
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账目不存在")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/summary", response_model=SummaryResponse, summary="月度收支汇总（需登录）")
def records_summary(
    user: CurrentUser,
    month: str = Query(pattern=MONTH_PATTERN, description=MONTH_DESCRIPTION),
) -> SummaryResponse:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT kind, SUM(amount) AS total
            FROM records
            WHERE user_id = ? AND date LIKE ?
            GROUP BY kind
            """,
            (user["id"], f"{month}-%"),
        ).fetchall()

    totals = {row["kind"]: round(float(row["total"]), 2) for row in rows}
    income = totals.get("income", 0.0)
    expense = totals.get("expense", 0.0)
    return SummaryResponse(
        month=month, income=income, expense=expense, balance=round(income - expense, 2)
    )
