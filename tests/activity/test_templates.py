"""自定义活动模板接口测试：CRUD、归属隔离、归档保留历史、从模板创建活动。

只走 HTTP，不 import 项目代码。每个用例用随机远期日期，重复运行不互相冲突。
"""

from __future__ import annotations

import secrets
from datetime import date as Date
from datetime import timedelta
from random import randrange

import httpx
import pytest

SETTINGS = {
    "work_start": "09:00",
    "work_end": "18:00",
    "morning_start": "10:00",
    "morning_end": "12:00",
    "afternoon_start": "14:00",
    "afternoon_end": "17:30",
    "quiet_start": "12:00",
    "quiet_end": "14:00",
    "daily_target": 4,
    "remind_enabled": True,
    "remind_in_work_hours": True,
    "postpone_default": "next_slot",
}


def fresh_date(days_offset: int = 0) -> str:
    """随机远期日期：避开练习数据，也避免重复运行时撞上同一时间点。"""
    base = Date(2100, 1, 1) + timedelta(days=randrange(0, 200000))
    return (base + timedelta(days=days_offset)).isoformat()


def create_template(api, title: str = "接水休息", **extra) -> dict:
    payload = {
        "title": title,
        "description": "起身去接一杯水，顺便活动一下肩背。",
        **extra,
    }
    response = api.post("/activity-templates", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def register_other_user(api) -> httpx.Client:
    username = f"tpl_{secrets.token_hex(4)}"
    base = str(api.base_url).rstrip("/")
    response = httpx.post(
        f"{base}/auth/register",
        json={"username": username, "password": "secret-123"},
        timeout=30,
    )
    assert response.status_code == 201, response.text
    token = response.json()["token"]
    return httpx.Client(
        base_url=base, timeout=30, headers={"Authorization": f"Bearer {token}"}
    )


@pytest.fixture(autouse=True)
def restore_settings(api):
    """每个用例前把设置恢复成默认值，避免用例之间互相影响。"""
    response = api.put("/activities/settings", json=SETTINGS)
    assert response.status_code == 200, response.text
    yield


def test_template_crud_and_validation(api):
    created = api.post(
        "/activity-templates",
        json={
            "title": "  接水  ",
            "description": "  起身接杯水，活动肩背。  ",
            "suggested_duration_minutes": 5,
        },
    )
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["title"] == "接水"
    assert template["description"] == "起身接杯水，活动肩背。"
    assert template["suggested_duration_minutes"] == 5
    assert template["archived_at"] is None
    template_id = template["id"]

    listed = api.get("/activity-templates")
    assert listed.status_code == 200
    assert template_id in {item["id"] for item in listed.json()["items"]}

    updated = api.put(
        f"/activity-templates/{template_id}",
        json={
            "title": "接水走动",
            "description": "去茶水间来回走一趟。",
            "suggested_duration_minutes": None,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "接水走动"
    assert updated.json()["description"] == "去茶水间来回走一趟。"
    assert updated.json()["suggested_duration_minutes"] is None
    assert updated.json()["archived_at"] is None

    # 没填建议时长也能创建
    plain = create_template(api, title="拉伸一下")
    assert plain["suggested_duration_minutes"] is None

    # 简短说明可留空（空白也按空处理）
    no_desc = create_template(api, title="起身喝水", description="   ")
    assert no_desc["description"] == ""

    for bad in (
        {"title": "   ", "description": "有说明"},
        {"title": "x" * 41, "description": "说明"},
        {"title": "名称", "description": "x" * 121},
        {"title": "名称", "description": "说明", "suggested_duration_minutes": 0},
        {"title": "名称", "description": "说明", "suggested_duration_minutes": 481},
    ):
        response = api.post("/activity-templates", json=bad)
        assert response.status_code == 422, (bad, response.text)


def test_template_owner_isolation(api):
    own = create_template(api, title="我的模板", user_id=999999)
    other = register_other_user(api)
    try:
        # 请求体里塞 user_id 不会改变归属：新账号看不到 demo 的模板
        other_id = create_template(other, title="别人的模板")
        other_ids = {item["id"] for item in other.get("/activity-templates").json()["items"]}
        assert own["id"] not in other_ids
        assert other_id["id"] in other_ids

        # demo 也看不到对方的模板
        own_ids = {item["id"] for item in api.get("/activity-templates").json()["items"]}
        assert other_id["id"] not in own_ids

        # 直接构造请求改/归档/使用别人的模板：统一 404，不泄露存在性
        assert other.put(
            f"/activity-templates/{own['id']}",
            json={"title": "篡改", "description": "篡改", "suggested_duration_minutes": None},
        ).status_code == 404
        assert other.post(f"/activity-templates/{own['id']}/archive").status_code == 404
        day = fresh_date()
        assert other.post(
            "/activities/from-template",
            json={"template_id": own["id"], "date": day, "scheduled_at": "10:30"},
        ).status_code == 404

        # 原模板未受影响
        current = [
            item for item in api.get("/activity-templates").json()["items"]
            if item["id"] == own["id"]
        ]
        assert current and current[0]["title"] == "我的模板"
    finally:
        other.close()


def test_archive_removes_from_list_but_keeps_history(api):
    day = fresh_date()
    template = create_template(api, title="工间拉伸", suggested_duration_minutes=6)
    template_id = template["id"]

    created = api.post(
        "/activities/from-template",
        json={"template_id": template_id, "date": day, "scheduled_at": "10:30"},
    )
    assert created.status_code == 201, created.text
    activity = created.json()
    assert activity["title"] == "工间拉伸"
    assert activity["description"] == template["description"]
    assert activity["plan_date"] == day
    assert activity["scheduled_at"] == "10:30"
    assert activity["status"] == "planned"
    assert activity["activity_type"] == "custom"
    assert activity["source"] == "template"
    assert activity["template_id"] == template_id
    assert activity["duration_minutes"] == 6

    # 编辑模板不影响已经创建的活动（标题与说明是复制，不是引用）
    edited = api.put(
        f"/activity-templates/{template_id}",
        json={"title": "改过名的拉伸", "description": "新的说明", "suggested_duration_minutes": 9},
    )
    assert edited.status_code == 200, edited.text
    still = api.get("/activities", params={"date": day}).json()["items"]
    old = next(item for item in still if item["id"] == activity["id"])
    assert old["title"] == "工间拉伸"
    assert old["description"] == template["description"]

    archived = api.post(f"/activity-templates/{template_id}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"] is not None

    ids = {item["id"] for item in api.get("/activity-templates").json()["items"]}
    assert template_id not in ids

    # 归档已创建的活动：记录与状态都不受影响，仍可完成并计入统计
    day_before = api.get(
        "/activities/stats/weekly",
        params={"week_start": (Date.fromisoformat(day) - timedelta(days=Date.fromisoformat(day).weekday())).isoformat()},
    ).json()
    completed = api.post(f"/activities/{activity['id']}/complete")
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    after = api.get("/activities", params={"date": day}).json()["items"]
    kept = next(item for item in after if item["id"] == activity["id"])
    assert kept["title"] == "工间拉伸"
    assert kept["status"] == "completed"

    week_start = (
        Date.fromisoformat(day) - timedelta(days=Date.fromisoformat(day).weekday())
    ).isoformat()
    day_after = api.get(
        "/activities/stats/weekly", params={"week_start": week_start}
    ).json()
    assert day_after["completed"] >= day_before["completed"] + 1

    # 幂等：重复归档不报错，归档时间不被改写
    again = api.post(f"/activity-templates/{template_id}/archive")
    assert again.status_code == 200
    assert again.json()["archived_at"] == archived.json()["archived_at"]

    # 已归档模板不能再编辑、不能再创建活动
    assert api.put(
        f"/activity-templates/{template_id}",
        json={"title": "还想改", "description": "说明", "suggested_duration_minutes": None},
    ).status_code == 409
    before_count = len(api.get("/activities", params={"date": day}).json()["items"])
    rejected = api.post(
        "/activities/from-template",
        json={"template_id": template_id, "date": day, "scheduled_at": "11:30"},
    )
    assert rejected.status_code == 409
    assert len(api.get("/activities", params={"date": day}).json()["items"]) == before_count


def test_from_template_validation_and_duration(api):
    day = fresh_date()
    template = create_template(api, title="下午伸展", suggested_duration_minutes=7)
    template_id = template["id"]

    # 时间格式不合法
    for bad_time in ("25:00", "9:30", "10:60", "abc"):
        response = api.post(
            "/activities/from-template",
            json={"template_id": template_id, "date": day, "scheduled_at": bad_time},
        )
        assert response.status_code == 422, (bad_time, response.text)

    # 模板不存在
    assert api.post(
        "/activities/from-template",
        json={"template_id": 99999999, "date": day, "scheduled_at": "10:30"},
    ).status_code == 404

    # 不在可活动时段（免打扰 / 工作时段之外）
    for bad_time in ("12:30", "08:00", "18:00"):
        response = api.post(
            "/activities/from-template",
            json={"template_id": template_id, "date": day, "scheduled_at": bad_time},
        )
        assert response.status_code == 422, (bad_time, response.text)

    # 以上失败都不应留下半条活动
    assert api.get("/activities", params={"date": day}).json()["items"] == []

    # 正常创建：不传 duration 时沿用模板建议值
    first = api.post(
        "/activities/from-template",
        json={"template_id": template_id, "date": day, "scheduled_at": "10:30"},
    )
    assert first.status_code == 201, first.text
    assert first.json()["duration_minutes"] == 7

    # 显式传时长覆盖建议值
    second = api.post(
        "/activities/from-template",
        json={
            "template_id": template_id,
            "date": day,
            "scheduled_at": "11:10",
            "duration_minutes": 15,
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["duration_minutes"] == 15

    # 显式 null 表示不设置时长
    third = api.post(
        "/activities/from-template",
        json={
            "template_id": template_id,
            "date": day,
            "scheduled_at": "15:00",
            "duration_minutes": None,
        },
    )
    assert third.status_code == 201, third.text
    assert third.json()["duration_minutes"] is None

    # 与已有活动间隔太近（< 20 分钟）
    too_close = api.post(
        "/activities/from-template",
        json={"template_id": template_id, "date": day, "scheduled_at": "10:40"},
    )
    assert too_close.status_code == 409, too_close.text
    assert len(api.get("/activities", params={"date": day}).json()["items"]) == 3

    # 从模板创建的活动走现有状态流转：完成 / 跳过 / 推迟
    first_id, second_id, third_id = (
        first.json()["id"],
        second.json()["id"],
        third.json()["id"],
    )
    assert api.post(f"/activities/{first_id}/complete").json()["status"] == "completed"
    assert api.post(
        f"/activities/{second_id}/skip", json={"reason": "临时开会"}
    ).json()["status"] == "skipped"
    postponed = api.post(f"/activities/{third_id}/postpone")
    assert postponed.status_code == 200, postponed.text
    assert postponed.json()["status"] == "postponed"
    assert postponed.json()["scheduled_at"] != "15:00"

    # 数据库状态与接口返回一致（重新拉取仍为最新状态）
    items = {item["id"]: item for item in api.get("/activities", params={"date": day}).json()["items"]}
    assert items[first_id]["status"] == "completed"
    assert items[second_id]["status"] == "skipped"
    assert items[second_id]["skip_reason"] == "临时开会"
    assert items[third_id]["status"] == "postponed"


def test_from_template_without_time_auto_picks_available_slot(api):
    """点「使用」不选时间：后端自动选当天最近一个可活动且不冲突的时间点。"""
    day = fresh_date()
    template = create_template(api, title="自动选时间", suggested_duration_minutes=4)

    occupied = api.post(
        "/activities/from-template",
        json={"template_id": template["id"], "date": day, "scheduled_at": "10:30"},
    )
    assert occupied.status_code == 201, occupied.text

    auto = api.post(
        "/activities/from-template",
        json={"template_id": template["id"], "date": day},
    )
    assert auto.status_code == 201, auto.text
    activity = auto.json()
    assert activity["plan_date"] == day
    assert activity["status"] == "planned"
    assert activity["source"] == "template"
    assert activity["duration_minutes"] == 4

    hour, minute = (int(part) for part in activity["scheduled_at"].split(":"))
    value = hour * 60 + minute
    assert 10 * 60 <= value < 12 * 60 or 14 * 60 <= value <= 17 * 60 + 30
    assert abs(value - (10 * 60 + 30)) >= 20


def test_regenerate_keeps_template_activities(api):
    """重新生成当天安排时只保留手动从模板加入的活动，不再生成默认活动。"""
    day = fresh_date()
    template = create_template(api, title="我自己加的")
    created = api.post(
        "/activities/from-template",
        json={"template_id": template["id"], "date": day, "scheduled_at": "10:30"},
    )
    assert created.status_code == 201, created.text
    manual = created.json()

    generated = api.post("/activities/generate", params={"date": day, "overwrite": True})
    assert generated.status_code == 201, generated.text
    items = generated.json()["items"]

    assert [item["id"] for item in items] == [manual["id"]]
    assert items[0]["source"] == "template"
    assert items[0]["scheduled_at"] == "10:30"
