"""Regression tests for R5/R6 UX & information organization redesign."""
from __future__ import annotations

import json
import time

from examples.r6.r6_workspace import build_r6_workspace
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_runtime import business_data


def test_home_and_project_payload_enriched(tmp_path):
    cfg, db, r5, _r6, owner = build_r6_workspace(tmp_path / "payloads")

    # Add blocks_json, an event, an open decision, and an idea
    with db._connect() as conn:
        conn.execute(
            "UPDATE projects SET blocks_json=? WHERE slug='ink-frame'",
            (json.dumps([{"title": "技术路线", "items": [{"label": "BLE 协议", "status": "进行中"}]}], ensure_ascii=False),),
        )
    ops = OperationService(db)
    ops.execute("decisions", {
        "operation": "create",
        "request_id": "test-dec-1",
        "data": {
            "project_slug": "ink-frame",
            "question": "默认边距选 8px 还是 12px？",
            "options": ["8px", "12px"],
            "blocking": True,
        },
    }, owner)
    ops.execute("ideas", {
        "operation": "create",
        "request_id": "test-idea-1",
        "data": {"title": "自动裁切边界检测", "stage": "构思中", "body": "测试自动检测算法"},
    }, owner)

    home = r5.home_payload(owner)
    assert home["total_projects"] >= 2
    assert len(home["all_projects"]) == home["total_projects"]
    assert any(d["question"] == "默认边距选 8px 还是 12px？" for d in home["decisions_open"])
    assert any(i["title"] == "自动裁切边界检测" for i in home["ideas_recent"])

    proj = r5.project_payload("ink-frame", owner)
    assert len(proj["blocks"]) == 1
    assert proj["blocks"][0]["title"] == "技术路线"
    assert isinstance(proj["recent"], list)
    assert isinstance(proj["children"], list)
    assert isinstance(proj["actions"], list)


def test_unified_four_source_schedule(tmp_path):
    cfg, db, r5, r6, owner = build_r6_workspace(tmp_path / "sched")
    ops = OperationService(db)

    # Personal schedule item
    ops.execute("schedules", {
        "operation": "create",
        "request_id": "test-sched-1",
        "expected_revision": 0,
        "data": {"date": "2026-12-26", "time": "15:00", "title": "个人设计评审", "note": "带样图"},
    }, owner)

    # R6 task with due date
    agent = Principal("agent:codex", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex")
    d = r6.propose_workflow("ink-frame", "wf-s", agent, expected_revision=0, graph={
        "schema_version": 1,
        "title": "排期测试",
        "tasks": [{"id": "T1", "title": "完成样图导出", "writes": ["repo:ink-frame/out"], "due": "2026-12-26T18:00:00+08:00", "acceptance": "ok"}],
        "edges": [],
    })
    assert r6.approve_draft(d["draft_id"], owner)["ok"]

    # Project deadline
    with db._connect() as conn:
        conn.execute("UPDATE projects SET deadline='2026-12-30' WHERE slug='ink-frame'")

    sched = r6.schedule_r6_view(owner)
    assert sched["ok"]
    kinds = {it["source_kind"] for it in sched["items"]}
    assert "personal" in kinds
    assert "task" in kinds
    assert "deadline" in kinds
    personal = next(it for it in sched["items"] if it["source_kind"] == "personal")
    assert personal["editable"] is True
    assert personal["title"] == "个人设计评审"


def test_page_runtime_r6_projections(tmp_path):
    cfg, db, _r5, r6, owner = build_r6_workspace(tmp_path / "proj")
    r6.claim_task("ink-frame", "F01", owner, instance_id="s1", now_ts=time.time())
    data = business_data("overview", db, cfg)
    assert "collab_runs" in data
    assert "collab_handoffs" in data
    assert "unified_schedule" in data
    assert any(r["task_id"] == "F01" and r["status"] == "claimed" for r in data["collab_runs"])
