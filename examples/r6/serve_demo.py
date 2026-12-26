#!/usr/bin/env python3
"""Start an isolated local R6 verification server (no writes to real instance/)."""
from __future__ import annotations

import base64
import json
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import uvicorn

from examples.r6.r6_workspace import DUAL_DISPLAY_ARCHITECTURE, DUAL_DISPLAY_GRAPH, build_r6_workspace
from loomind_bench.core.identity import Principal
from loomind_bench.web.server import create_app

TZ = timezone(timedelta(hours=8))


def _iso_offset(hours: float) -> str:
    return (datetime.now(TZ) + timedelta(hours=hours)).isoformat(timespec="seconds")


def main() -> None:
    out_dir = Path("/tmp/loomind-r6-verify")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8136
    cfg, db, r5, r6, owner = build_r6_workspace(out_dir, with_auth=False)

    # Grant owner role explicitly for human approval gates
    r5.save_member("ink-frame", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})
    r5.save_member("tempo-note", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})
    r5.save_member("canvas-kit", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})

    c1 = Principal("agent:codex-a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 01")
    cc = Principal("agent:claude", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Claude Code")
    gm = Principal("agent:gemini", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Gemini")

    graph = json.loads(json.dumps(DUAL_DISPLAY_GRAPH))
    graph["architecture"] = DUAL_DISPLAY_ARCHITECTURE
    offsets = {"F01": 2, "F02": 4, "F03": 5, "F04": 3, "V01": 24, "D01": 27}
    for t in graph["tasks"]:
        t["due"] = _iso_offset(offsets.get(t["id"], 6))

    d = r6.propose_workflow("ink-frame", "dual-display", c1, expected_revision=0, graph=graph)
    assert r6.approve_draft(d["draft_id"], owner)["ok"]

    tempo_wf = {
        "schema_version": 1,
        "title": "练习页复测清单",
        "tasks": [
            {
                "id": "P08",
                "title": "优化小屏练习页",
                "writes": ["repo:tempo-note/ui/practice.kt"],
                "due": _iso_offset(3),
                "outputs": ["ui_check"],
                "acceptance": "检查节拍按钮与操作间距",
            },
        ],
        "edges": [],
    }
    dp = r6.propose_workflow("tempo-note", "practice-check", gm, expected_revision=0, graph=tempo_wf)
    assert r6.approve_draft(dp["draft_id"], owner)["ok"]

    # Strict 6-state demo:
    # - F01: working (claimed then explicitly reported progress with heartbeat)
    # - F03: claimed (claimed, NOT yet reported start — must display blue, NOT green!)
    # - P08: unknown (claimed + started with heartbeat, then silent past threshold)
    now = time.time()
    r6.claim_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
                  note="复测断连后的重试和回执", heartbeat_enabled=True, ttl_min=240, now_ts=now - 38 * 60)
    r6.progress_task("ink-frame", "F01", "重构断连重试与回执状态机", c1, workflow_id="dual-display", instance_id="s1",
                     state="working", now_ts=now - 32 * 60)
    r6.renew_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
                  ttl_min=240, heartbeat=True, now_ts=now - 30)
    r6.claim_task("ink-frame", "F03", cc, workflow_id="dual-display", instance_id="s2",
                  note="对照横屏与竖屏的安全区域", heartbeat_enabled=False, ttl_min=240, now_ts=now - 18 * 60)
    r6.claim_task("tempo-note", "P08", gm, workflow_id="practice-check", instance_id="s3",
                  note="检查节拍按钮与操作间距", heartbeat_enabled=True, ttl_min=240, now_ts=now - 45 * 60)
    r6.progress_task("tempo-note", "P08", "已测量 390px 宽度按钮间距", gm, workflow_id="practice-check", instance_id="s3",
                     state="working", now_ts=now - 40 * 60)
    # Seed a personal schedule entry and an open decision so Overview & Unified Schedule show all sources
    try:
        from loomind_bench.core.operations import OperationService
        ops = OperationService(db)
        ops.execute("schedules", {
            "operation": "create",
            "request_id": "demo-sched-1",
            "expected_revision": 0,
            "data": {
                "date": datetime.now(TZ).date().isoformat(),
                "time": "16:30",
                "title": "评审双屏安全区域样图",
                "note": "核对横屏与竖屏边距",
            },
        }, owner)
        ops.execute("decisions", {
            "operation": "create",
            "request_id": "demo-dec-1",
            "data": {
                "project_slug": "ink-frame",
                "question": "双屏裁切默认留白采用 8px 还是 12px？",
                "options": ["默认 8px（内容更紧凑）", "默认 12px（阅读更舒展）"],
                "evidence": "F03 已在两种分辨率下生成样图对比",
                "blocking": False,
            },
        }, owner)
    except Exception:
        pass

    # Task message explaining F01 <-> F04 conflict
    r6.send_message(
        "ink-frame", "F04", "我正在修改 send.ts 里的回执逻辑。请保留复现样本，等这版交付后一起验证。",
        c1, workflow_id="dual-display", from_task="F01", kind="blocked", instance_id="s1",
    )

    # Register verified S07 artifact & confirmed reuse link
    r6.register_artifact(
        "canvas-kit", owner, artifact_id="S07-crop", label="裁切组件 v1.2",
        kind="report", version="1.2",
        content_base64=base64.b64encode(b"# S07 Dual-Screen Crop SDK v1.2\n").decode(),
        mime="text/markdown",
    )
    prop = r6.propose_reuse(
        "canvas-kit", "S07-crop", "1.2", "ink-frame", c1,
        target_workflow="dual-display", target_task="F03",
        rationale="复用双屏裁切边界计算组件 v1.2", scope="SDK",
        limitations="两屏留白与色差仍需真机确认", verification="8 张样图对照",
    )
    if prop.get("ok"):
        r6.review_reuse(prop["relation"]["relation_id"], "confirm", owner, note="允许引用")

    # Seed a sample handoff record so the right column shows real handoff card
    with db._connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO r6_handoffs("
            "handoff_id, dedup_key, source_project, source_workflow, source_task, "
            "source_submission_id, source_version, target_project, target_workflow, target_task, "
            "summary, inputs_json, limitations, status, created_at, created_ts) "
            "VALUES('H-demo-s07', 'demo-s07-key', 'canvas-kit', 'sdk', 'S07', 'sub-s07', 'v1.2', "
            "'ink-frame', 'dual-display', 'F03', "
            "'裁切组件 v1.2 已就绪：已复用边界计算，附接口说明与 8 张样图。', "
            "'[{\"key\":\"crop_sdk\",\"artifact_id\":\"S07-crop\",\"version\":\"1.2\"}]', "
            "'两种屏幕的留白效果仍需真机确认', 'accepted', ?, ?)",
            (_iso_offset(-1.5), now - 5400),
        )
        # Seed ideas so /ideas page has realistic entries
        conn.execute(
            "INSERT OR IGNORE INTO ideas(slug, title, summary, body, stage, project_slug, updated_at) "
            "VALUES('dual-border', '在画布上叠两条屏幕边界', '同时显示横屏与竖屏安全框', "
            "'第一次看双屏样机时，我一直在找右上角的太阳。如果创作时就能看到两块屏幕各自的范围，就能提前避免主体被裁掉。', "
            "'待验证', 'ink-frame', '2026-12-25')"
        )
        conn.execute(
            "INSERT OR IGNORE INTO ideas(slug, title, summary, body, stage, project_slug, updated_at) "
            "VALUES('crop-component', '把切框做成可复用的组件', '抽离横竖屏边界计算逻辑', "
            "'CanvasKit 已有成熟裁切计算逻辑，可抽离为带版本与样图的复用组件供 InkFrame 引用。', "
            "'开发中', 'canvas-kit', '2026-12-21')"
        )

    app = create_app(config=cfg, db=db)
    print(f"Loomind-Bench R6 isolated demo listening on http://127.0.0.1:{port}/collaboration", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
