"""请求与响应模型：字段缺失、空值或格式错误时由 Pydantic 返回明确校验结果（422）。"""

from __future__ import annotations

from datetime import date as Date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=32, description="练习账号")
    password: str = Field(min_length=1, max_length=72, description="账号密码")


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str


class LoginResponse(BaseModel):
    token: str
    user: UserOut


class RecordCreate(BaseModel):
    kind: Literal["income", "expense"] = Field(description="收支类型")
    amount: float = Field(gt=0, le=10_000_000, description="金额，最多两位小数")
    category: str = Field(min_length=1, max_length=20, description="分类")
    date: Date = Field(description="发生日期 YYYY-MM-DD")
    note: str | None = Field(default=None, max_length=100, description="备注，可空")

    @field_validator("amount")
    @classmethod
    def _at_most_two_decimals(cls, value: float) -> float:
        rounded = round(value, 2)
        if abs(rounded - value) > 1e-9:
            raise ValueError("金额最多两位小数")
        return rounded

    @field_validator("category")
    @classmethod
    def _strip_category(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("分类不能为空")
        return cleaned

    @field_validator("note")
    @classmethod
    def _normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class RecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Literal["income", "expense"]
    amount: float
    category: str
    date: str
    note: str | None
    created_at: str


class RecordListResponse(BaseModel):
    items: list[RecordOut]
    total: int


class SummaryResponse(BaseModel):
    month: str
    income: float
    expense: float
    balance: float


class MessageResponse(BaseModel):
    detail: str
