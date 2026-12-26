"""Synthetic R8.4 schedule, source routing and permission regressions."""
from datetime import date, timedelta

from examples.r6.r6_workspace import build_r6_workspace
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.r8_schedule import project_unscheduled_counts, unscheduled_groups


def seed_calendar(root):
    cfg, db, r5, r6, owner = build_r6_workspace(root)
    with db._connect() as conn:
        conn.execute("INSERT INTO projects(slug, name, updated_at) VALUES('weather','气象预警','2026-12-01')")
        conn.execute("UPDATE projects SET deadline='2026-12-24' WHERE slug='ink-frame'")
        conn.execute("UPDATE projects SET deadline='2026-12-31' WHERE slug='weather'")
    for slug, tasks, deliveries in (
        ("ink-frame", 19, 4), ("canvas-kit", 4, 1), ("tempo-note", 3, 0),
        ("secret-lab", 2, 0), ("weather", 1, 0),
    ):
        ids = [f"T{i:02}" for i in range(tasks)] + [f"D{i:02}" for i in range(deliveries)]
        graph = {
            "schema_version": 1, "title": "排期测试", "edges": [],
            "tasks": [{"id": tid, "title": f"核对排期 {tid}", "writes": [f"repo:{slug}/{tid}"],
                       "acceptance": "核对完成"} for tid in ids],
        }
        draft = r6.propose_workflow(slug, "schedule", owner, graph=graph)
        assert r6.approve_draft(draft["draft_id"], owner)["ok"]
        if slug in {"canvas-kit", "secret-lab"}:
            assert r6.claim_task(slug, "T00", owner, instance_id=slug, heartbeat_enabled=True)["ok"]
            assert r6.progress_task(slug, "T00", "核对", owner, instance_id=slug, state="working")["ok"]
    for i, (day, clock) in enumerate([("2026-12-08", "14:00"), ("2026-12-13", "")]):
        assert OperationService(db).execute("schedules", {
            "operation": "create", "request_id": f"schedule-{i}", "expected_revision": i,
            "data": {"date": day, "time": clock, "title": "个人安排", "timezone": "Asia/Shanghai"},
        }, owner)["ok"]
    return cfg, db, r5, r6, owner


def test_r8_group_counts_routes_permissions_and_rescheduling(tmp_path):
    _, db, _, r6, owner = seed_calendar(tmp_path)
    view = r6.schedule_r6_view(owner)
    groups = view["unscheduled_groups"]
    assert [g["total"] for g in groups] == [23, 5, 3, 2, 1]
    assert [sum(g[key] for g in groups) for key in ("total", "tasks", "deliveries", "working")] == [34, 29, 5, 2]
    assert [item["kind"] for item in view["items"]] == ["personal", "personal", "deadline", "deadline"]
    assert len({item["target_route"] for item in view["unscheduled"]}) == 34
    assert all(item["target_route"].startswith("/collaboration?") and not item["editable"]
               for item in view["unscheduled"])
    visible = {g["project_slug"] for g in groups}
    assert project_unscheduled_counts(db, visible) == {g["project_slug"]: g["total"] for g in groups}
    assert project_unscheduled_counts(db, {"weather"}) == {"weather": 1}
    assert project_unscheduled_counts(db, set()) == {}

    reader = Principal("agent:limited", "agent", frozenset({"read"}), frozenset({"project:ink-frame"}), "bearer")
    limited = r6.schedule_r6_view(reader)
    assert limited["unscheduled_groups"] == groups[:1]
    assert {i["project_slug"] for i in limited["items"] + limited["unscheduled"]} == {"ink-frame"}
    assert limited["schedule_revision"] == 0 and not limited["can_edit_personal"]

    def approve_due(revision, due):
        patch = r6.patch_workflow(
            "ink-frame", "schedule", [{"op": "update_task", "id": "D00", "set": {"due": due}}],
            owner, expected_revision=revision, auto_approve=True, review_note="确认交付日期",
        )
        assert patch["ok"], patch
        return r6.schedule_r6_view(owner)

    changed = approve_due(1, "2026-12-31T18:30:00Z")
    assert len(changed["unscheduled"]) == 33 and len(changed["items"]) == 5
    assert project_unscheduled_counts(db, {"ink-frame"}) == {"ink-frame": 22}
    item = changed["items"][-1]
    assert (item["date"], item["time"], item["task_id"]) == ("2027-01-01", "02:30", "D00")
    assert item["target_route"] == "/collaboration?project=ink-frame&task=D00&wf=schedule"
    moved = approve_due(2, "2027-01-02")["items"][-1]
    assert moved["slipped"] and moved["delayed"] and moved["original_due"] == item["due"]
    assert moved["date"] == "2027-01-02" and moved["time"] == ""
    earlier = approve_due(3, "2026-12-24")
    same_day = [i for i in earlier["items"] if i["date"] == "2026-12-24"]
    assert {i["kind"] for i in same_day} == {"delivery", "deadline"}
    assert not next(i for i in same_day if i["kind"] == "delivery")["delayed"]


def test_r8_personal_timezone_edit_and_cancel(tmp_path):
    _, db, _, r6, owner = build_r6_workspace(tmp_path)
    empty = r6.schedule_r6_view(owner, tz_name="Invalid/Timezone")
    assert empty["timezone"] == "Asia/Shanghai" and not empty["items"] and not empty["unscheduled_groups"]
    ops = OperationService(db)
    created = ops.execute("schedules", {
        "operation": "create", "expected_revision": 0, "request_id": "appt-create",
        "data": {"date": "2028-02-29", "time": "17:30", "timezone": "UTC", "title": "核对申请"},
    }, owner)
    reader = Principal("human:test", "human", frozenset({"read"}), frozenset({"schedules"}), "cookie")
    item, = r6.schedule_r6_view(reader)["items"]
    assert not item["editable"]
    assert (item["date"], item["time"], item["timezone"]) == ("2028-03-01", "01:30", "UTC")
    assert r6.schedule_r6_view(owner, tz_name="UTC")["items"][0]["date"] == "2028-02-29"
    updated = ops.execute("schedules", {
        "operation": "update", "expected_revision": created["revision"], "request_id": "appt-update",
        "id": created["id"], "data": {"date": "2028-03-02", "time": ""},
    }, owner)
    day, = r6.schedule_r6_view(owner, tz_name="America/Los_Angeles")["items"]
    assert day["date"] == "2028-03-02" and not day["time"] and day["editable"]
    cancelled = ops.execute("schedules", {
        "operation": "cancel", "expected_revision": updated["revision"], "request_id": "appt-cancel",
        "id": created["id"],
    }, owner)
    view = r6.schedule_r6_view(owner)
    assert view["schedule_revision"] == cancelled["revision"]
    assert view["items"][0]["state"] == "cancelled" and not view["items"][0]["editable"]


def test_r8_overdue_complete_and_same_day(tmp_path):
    _, _, r5, r6, owner = build_r6_workspace(tmp_path)
    past = (date.fromisoformat(r6.schedule_r6_view(owner)["today"]) - timedelta(days=2)).isoformat()
    for i, status in enumerate(["已完成", "进行中"]):
        r5.save_deliverable({"id": f"demo-{i}", "project_slug": "ink-frame", "title": "核验",
                             "due_review": past, "due_delivery": past, "status": status})
    rows = r6.schedule_r6_view(owner)["items"]
    assert len({row["id"] for row in rows if row["date"] == past}) == 4
    assert sum(r["completed"] for r in rows) == sum(r["overdue"] for r in rows) == 2
    assert not any(r["completed"] and r["overdue"] for r in rows)
    assert unscheduled_groups([{"kind": "verification"}]) == [
        {"project_slug": "", "project_name": "无归属", "total": 1, "tasks": 1, "deliveries": 0, "working": 0},
    ]
