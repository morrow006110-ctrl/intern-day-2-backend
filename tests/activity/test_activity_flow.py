"""活动助手主流程测试：设置 → 使用模板添加活动 → 完成/推迟/跳过 → 周统计。

用 2027-03-01 至 2027-03-07 这一周的日期；
每个用例用自己的日期，重复运行时互不影响。
「生成今日安排」只清理系统默认活动、保留手动使用模板加入的活动，不再自动创建默认活动。
"""

from __future__ import annotations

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

MONDAY = "2027-03-01"
TUESDAY = "2027-03-02"
WEDNESDAY = "2027-03-03"
THURSDAY = "2027-03-04"
FRIDAY = "2027-03-05"

# 上午 10:00-12:00、下午 14:00-17:30，免打扰 12:00-14:00
MORNING = (10 * 60, 12 * 60)
AFTERNOON = (14 * 60, 17 * 60 + 30)
QUIET = (12 * 60, 14 * 60)


def minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def in_allowed_window(hhmm: str) -> bool:
    value = minutes(hhmm)
    return MORNING[0] <= value < MORNING[1] or AFTERNOON[0] <= value <= AFTERNOON[1]


def in_quiet(hhmm: str) -> bool:
    return QUIET[0] <= minutes(hhmm) < QUIET[1]


@pytest.fixture(autouse=True)
def restore_settings(api):
    """每个用例前把设置恢复成默认值，避免用例之间互相影响。"""
    response = api.put("/activities/settings", json=SETTINGS)
    assert response.status_code == 200, response.text
    yield


def add_activity(
    api, day: str, scheduled_at: str = "10:30", title: str = "测试活动"
) -> dict:
    """建一个模板并用它创建一条当天的活动（相当于页面里点「使用」）。"""
    template = api.post(
        "/activity-templates",
        json={"title": title, "description": "测试用的活动说明"},
    )
    assert template.status_code == 201, template.text
    response = api.post(
        "/activities/from-template",
        json={
            "template_id": template.json()["id"],
            "date": day,
            "scheduled_at": scheduled_at,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_settings_roundtrip(api):
    payload = {**SETTINGS, "daily_target": 6, "quiet_start": None, "quiet_end": None}
    saved = api.put("/activities/settings", json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["daily_target"] == 6

    fetched = api.get("/activities/settings")
    assert fetched.status_code == 200
    assert fetched.json()["daily_target"] == 6
    assert fetched.json()["quiet_start"] is None


def test_settings_rejects_activity_outside_work_hours(api):
    bad = {**SETTINGS, "morning_start": "08:00"}
    response = api.put("/activities/settings", json=bad)
    assert response.status_code == 422
    assert "工作时段" in response.text


def test_generate_does_not_create_default_activities(api):
    """点「生成今日安排」不再自动生成默认久坐活动。"""
    response = api.post("/activities/generate", params={"date": MONDAY, "overwrite": True})
    assert response.status_code == 201, response.text
    assert response.json()["items"] == []


def test_generate_keeps_only_manual_template_activities(api):
    """生成时清掉系统默认活动，但保留我自己使用模板添加的活动。"""
    manual = add_activity(api, TUESDAY, scheduled_at="10:30", title="我自己加的")

    response = api.post("/activities/generate", params={"date": TUESDAY, "overwrite": True})
    assert response.status_code == 201, response.text
    items = response.json()["items"]
    assert [item["id"] for item in items] == [manual["id"]]
    assert items[0]["source"] == "template"
    assert items[0]["status"] == "planned"

    # 不带 overwrite 也一样：不生成默认活动、不动已有活动
    again = api.post("/activities/generate", params={"date": TUESDAY})
    assert again.status_code == 201
    assert [item["id"] for item in again.json()["items"]] == [manual["id"]]


def test_complete_then_same_action_rejected(api):
    target = add_activity(api, WEDNESDAY)

    done = api.post(f"/activities/{target['id']}/complete")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"

    again = api.post(f"/activities/{target['id']}/complete")
    assert again.status_code == 409
    assert "不能重复操作" in again.text


def test_skip_records_reason_and_blocks_repeat(api):
    target = add_activity(api, THURSDAY)

    skipped = api.post(f"/activities/{target['id']}/skip", json={"reason": "下午开会"})
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "skipped"
    assert skipped.json()["skip_reason"] == "下午开会"

    again = api.post(f"/activities/{target['id']}/skip")
    assert again.status_code == 409


def test_postpone_moves_to_later_slot(api):
    target = add_activity(api, FRIDAY, scheduled_at="10:30")
    original = target["scheduled_at"]

    response = api.post(f"/activities/{target['id']}/postpone")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "postponed"
    assert body["postponed_from"] == original
    assert minutes(body["scheduled_at"]) > minutes(original)
    assert in_allowed_window(body["scheduled_at"])
    assert not in_quiet(body["scheduled_at"])


def test_confirm_rejects_quiet_hours(api):
    payload = {
        "date": "2027-03-06",
        "items": [
            {
                "activity_type": "walk",
                "title": "站起来走动",
                "description": "走一小段",
                "scheduled_at": "12:30",
            }
        ],
    }
    response = api.post("/activities/confirm", json=payload)
    assert response.status_code == 422
    assert "免打扰" in response.text


def test_confirm_rejects_too_close_times(api):
    add_activity(api, "2027-03-07", scheduled_at="10:30")

    payload = {
        "date": "2027-03-07",
        "items": [
            {
                "activity_type": "stand",
                "title": "站立伸展",
                "description": "伸展一下",
                "scheduled_at": "10:35",
            }
        ],
    }
    response = api.post("/activities/confirm", json=payload)
    assert response.status_code in (409, 422)


def test_weekly_stats_counts_actions(api):
    first = add_activity(api, "2027-03-06", scheduled_at="10:30", title="第一项")
    second = add_activity(api, "2027-03-06", scheduled_at="15:00", title="第二项")
    api.post(f"/activities/{first['id']}/complete")
    api.post(f"/activities/{second['id']}/skip", json={"reason": "外出"})

    response = api.get("/activities/stats/weekly", params={"week_start": MONDAY})
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["week_start"] == MONDAY
    assert body["week_end"] == "2027-03-07"
    assert body["planned"] >= 2
    assert body["completed"] >= 1
    assert body["skipped"] >= 1
    assert any(day["completed"] >= 1 for day in body["daily"])


def test_unauthenticated_is_rejected(api):
    response = api.get("/activities/settings", headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 401
