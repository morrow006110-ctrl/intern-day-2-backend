"""请求与响应模型：字段缺失、空值或格式错误时由 Pydantic 返回明确校验结果（422）。"""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# 时间统一用 HH:MM 字符串：定长两位，字典序即时间序，前后端都不需要再做时区换算
TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
TimeStr = Annotated[str, StringConstraints(pattern=TIME_PATTERN)]
DATE_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=32, description="练习账号")
    password: str = Field(min_length=1, max_length=72, description="账号密码")


class RegisterRequest(BaseModel):
    """注册新账号。注册成功后直接返回登录令牌，前端无需再登录一次。"""

    username: str = Field(min_length=3, max_length=32, description="账号，3-32 个字符")
    password: str = Field(min_length=6, max_length=72, description="密码，至少 6 位")
    display_name: str | None = Field(
        default=None, max_length=32, description="显示名称，留空时用账号"
    )

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("账号不能为空")
        if any(char.isspace() for char in cleaned):
            raise ValueError("账号不能包含空格")
        return cleaned

    @field_validator("password")
    @classmethod
    def _check_password_bytes(cls, value: str) -> str:
        # bcrypt 只取前 72 字节，超长部分会被静默截断，这里提前拦掉
        if len(value.encode("utf-8")) > 72:
            raise ValueError("密码过长，请控制在 72 字节以内")
        return value

    @field_validator("display_name")
    @classmethod
    def _normalize_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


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


# ---------------------------------------------------------------------------
# 久坐活动助手
# ---------------------------------------------------------------------------

ActivityType = Literal["walk", "water", "stretch", "stand", "custom"]
ActivityStatus = Literal["planned", "completed", "postponed", "skipped"]
ActivitySource = Literal["auto", "agent", "template"]


class ActivitySettingsIn(BaseModel):
    """活动设置。默认值与页面初始状态一致，用户可整体覆盖。"""

    work_start: TimeStr = "09:00"
    work_end: TimeStr = "18:00"
    morning_start: TimeStr = "10:00"
    morning_end: TimeStr = "12:00"
    afternoon_start: TimeStr = "14:00"
    afternoon_end: TimeStr = "17:30"
    quiet_start: TimeStr | None = None
    quiet_end: TimeStr | None = None
    daily_target: int = Field(default=4, ge=1, le=8, description="每天希望安排的次数，1-8")
    remind_enabled: bool = True
    remind_in_work_hours: bool = True
    postpone_default: Literal["next_slot", "ask"] = "next_slot"

    @model_validator(mode="after")
    def _check_ranges(self) -> "ActivitySettingsIn":
        if self.work_start >= self.work_end:
            raise ValueError("工作开始时间必须早于结束时间")
        if self.morning_start >= self.morning_end:
            raise ValueError("上午可活动时段的开始时间必须早于结束时间")
        if self.afternoon_start >= self.afternoon_end:
            raise ValueError("下午可活动时段的开始时间必须早于结束时间")
        if self.morning_start < self.work_start or self.morning_end > self.work_end:
            raise ValueError("上午可活动时段必须落在工作时段内")
        if self.afternoon_start < self.work_start or self.afternoon_end > self.work_end:
            raise ValueError("下午可活动时段必须落在工作时段内")

        has_quiet_start = self.quiet_start is not None
        has_quiet_end = self.quiet_end is not None
        if has_quiet_start != has_quiet_end:
            raise ValueError("免打扰时段需要同时填写开始和结束时间")
        if has_quiet_start and has_quiet_end:
            assert self.quiet_start is not None and self.quiet_end is not None
            if self.quiet_start >= self.quiet_end:
                raise ValueError("免打扰开始时间必须早于结束时间")
        return self


class ActivitySettingsOut(ActivitySettingsIn):
    updated_at: str | None = None


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    plan_date: str
    activity_type: ActivityType
    title: str
    description: str
    scheduled_at: str
    status: ActivityStatus
    source: ActivitySource
    template_id: int | None = None
    duration_minutes: int | None = None
    postponed_from: str | None
    skip_reason: str | None


class ActivityListResponse(BaseModel):
    date: str
    items: list[ActivityOut]
    total: int


class SkipRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=100, description="跳过原因，可空")


class DailyStat(BaseModel):
    date: str
    planned: int
    completed: int
    postponed: int
    skipped: int


class WeeklyStatsResponse(BaseModel):
    week_start: str
    week_end: str
    planned: int
    completed: int
    postponed: int
    skipped: int
    daily: list[DailyStat]


class SuggestedActivity(BaseModel):
    """一条待确认的建议。scheduled_at 为 HH:MM。"""

    activity_type: ActivityType
    title: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=120)
    scheduled_at: TimeStr


class SuggestRequest(BaseModel):
    date: Date | None = Field(default=None, description="目标日期，默认今天")
    count: int | None = Field(default=None, ge=1, le=8, description="建议条数，默认取设置里的次数")
    hint: str | None = Field(default=None, max_length=100, description="用户补充说明，例如“下午比较忙”")


class SuggestResponse(BaseModel):
    date: str
    items: list[SuggestedActivity]
    note: str


class ConfirmSuggestRequest(BaseModel):
    date: Date
    items: list[SuggestedActivity] = Field(min_length=1, max_length=8)


class ActivityTemplateIn(BaseModel):
    """模板新增与编辑共用。名称必填、说明可留空；建议时长可选，不是医学标准。"""

    title: str = Field(min_length=1, max_length=40, description="活动名称")
    description: str = Field(default="", max_length=120, description="简短说明，可留空")
    suggested_duration_minutes: int | None = Field(
        default=None, ge=1, le=480, description="建议时长（分钟），使用时可由用户调整"
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("活动名称不能为空")
        return cleaned

    @field_validator("description")
    @classmethod
    def _strip_description(cls, value: str) -> str:
        return value.strip()


class ActivityTemplateOut(BaseModel):
    id: int
    title: str
    description: str
    suggested_duration_minutes: int | None
    archived_at: str | None
    created_at: str
    updated_at: str


class ActivityTemplateListResponse(BaseModel):
    items: list[ActivityTemplateOut]
    total: int


class ActivityFromTemplateIn(BaseModel):
    """从模板创建一条普通活动。owner 取自登录身份，请求体不接受 user_id。"""

    template_id: int = Field(ge=1)
    date: Date | None = Field(default=None, description="目标日期，默认今天")
    scheduled_at: TimeStr | None = Field(
        default=None,
        description="计划时间；不传时自动选择当天最近一个可用的可活动时间点",
    )
    duration_minutes: int | None = Field(
        default=None,
        ge=1,
        le=480,
        description="本次活动的预计时长（分钟）；不传沿用模板建议值，传 null 表示不设置",
    )


class ConversationCreate(BaseModel):
    """新建会话。标题留空时由服务端取首条提问自动生成。"""

    title: str | None = Field(default=None, max_length=40, description="会话标题，可留空")


class ChatMessageIn(BaseModel):
    """一轮问答中的一条消息。"""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000, description="消息正文")


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: str


class ConversationOut(BaseModel):
    id: int
    title: str
    message_count: int
    last_message: str | None = None
    created_at: str
    updated_at: str


class ConversationListResponse(BaseModel):
    items: list[ConversationOut]
    total: int


class ConversationDetail(ConversationOut):
    messages: list[ChatMessageOut]


class DailyReportStats(BaseModel):
    """日报里的数字，全部由后端 SQL 统计，模型只负责写文字。"""

    planned_count: int = Field(ge=0, description="当日计划活动数")
    completed_count: int = Field(ge=0, description="已完成数")
    skipped_count: int = Field(ge=0, description="已跳过数")
    unfinished_count: int = Field(ge=0, description="未完成数（含计划中与已推迟）")
    postpone_count: int = Field(ge=0, description="推迟操作次数，可能与完成数重叠")
    sitting_note: str = Field(description="用户自报久坐情况；没有记录时为「未记录」")


class DailyReportOut(BaseModel):
    """某一天的日报。没有生成过时 status 为 not_generated，stats 为 null。"""

    date: str
    status: Literal["not_generated", "pending", "generating", "completed", "failed"]
    stats: DailyReportStats | None = None
    summary: str = ""
    suggestion: str = ""
    error_message: str | None = None
    error_hint: str | None = Field(
        default=None, description="给页面展示的概括提示；error_message 只供排查"
    )
    generated_at: str | None = None


class DailyReportGenerateRequest(BaseModel):
    date: Date | None = Field(default=None, description="日报日期，默认最近一个已结束的自然日")


class DailyReportQueued(BaseModel):
    """手动触发的返回。接口只确认「已排队」，不等模型跑完。"""

    date: str
    status: Literal["queued", "exists"]
    deduped: bool = Field(default=False, description="队列里已有同一条任务，本次没有重复入队")
    report: DailyReportOut | None = None
