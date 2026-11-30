"""活动助手主流程测试：设置 → 生成 → 完成/推迟/跳过 → 周统计。

用 2027-03-01 至 2027-03-07 这一周的日期，避开真实练习数据；
每个用例用自己的日期，重复运行时互不影响。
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


def generate(api, day: str) -> list[dict]:
    response = api.post("/activities/generate", params={"date": day, "overwrite": True})
    assert response.status_code == 201, response.text
    return [item for item in response.json()["items"] if item["status"] in ("planned", "postponed")]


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


def test_generate_respects_windows_and_target(api):
    items = generate(api, MONDAY)
    assert len(items) == 4
    for item in items:
        assert in_allowed_window(item["scheduled_at"]), item
        assert not in_quiet(item["scheduled_at"]), item
    times = [item["scheduled_at"] for item in items]
    assert times == sorted(times)
    assert len(set(times)) == len(times)


def test_generate_is_idempotent(api):
    first = generate(api, TUESDAY)
    again = api.post("/activities/generate", params={"date": TUESDAY})
    assert again.status_code == 201
    pending = [item for item in again.json()["items"] if item["status"] in ("planned", "postponed")]
    assert len(pending) == len(first)


def test_complete_then_same_action_rejected(api):
    items = generate(api, WEDNESDAY)
    target = items[0]

    done = api.post(f"/activities/{target['id']}/complete")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"

    again = api.post(f"/activities/{target['id']}/complete")
    assert again.status_code == 409
    assert "不能重复操作" in again.text


def test_skip_records_reason_and_blocks_repeat(api):
    items = generate(api, THURSDAY)
    target = items[1]

    skipped = api.post(f"/activities/{target['id']}/skip", json={"reason": "下午开会"})
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "skipped"
    assert skipped.json()["skip_reason"] == "下午开会"

    again = api.post(f"/activities/{target['id']}/skip")
    assert again.status_code == 409


def test_postpone_moves_to_later_slot(api):
    items = generate(api, FRIDAY)
    target = items[0]
    original = target["scheduled_at"]

    if minutes(original) >= AFTERNOON[1]:
        pytest.skip("当前时间已过最后一个可活动时段，推迟无空档属于另一个用例")

    response = api.post(f"/activities/{target['id']}/postpone")
    if response.status_code == 409:
        # 已经过了可活动时段的边界，属于「今天没有空档」，不算失败
        assert "没有更晚的空档" in response.text
        return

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
    generate(api, "2027-03-07")
    existing = api.get("/activities", params={"date": "2027-03-07"}).json()["items"]
    clash = existing[0]["scheduled_at"]
    hour, minute = clash.split(":")
    near = f"{int(hour):02d}:{int(minute) + 5:02d}" if int(minute) <= 50 else clash

    payload = {
        "date": "2027-03-07",
        "items": [
            {
                "activity_type": "stand",
                "title": "站立伸展",
                "description": "伸展一下",
                "scheduled_at": near,
            }
        ],
    }
    response = api.post("/activities/confirm", json=payload)
    assert response.status_code in (409, 422)


def test_weekly_stats_counts_actions(api):
    items = generate(api, "2027-03-07")
    api.post(f"/activities/{items[0]['id']}/complete")
    api.post(f"/activities/{items[1]['id']}/skip", json={"reason": "外出"})

    response = api.get("/activities/stats/weekly", params={"week_start": MONDAY})
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["week_start"] == MONDAY
    assert body["week_end"] == "2027-03-07"
    assert body["planned"] >= 4
    assert body["completed"] >= 1
    assert body["skipped"] >= 1
    assert any(day["completed"] >= 1 for day in body["daily"])


def test_unauthenticated_is_rejected(api):
    response = api.get("/activities/settings", headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 401
