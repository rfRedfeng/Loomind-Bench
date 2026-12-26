#!/usr/bin/env python3
"""Isolated dual-session MCP verification for R6 (no writes to real instance/).

Exercises the full 5-step OPC collaboration story through the real FastAPI + MCP
server stack using distinct Agent sessions (Codex 01, Codex 02, Codex 03, Claude Code),
a human approver session, and a brand-new discovery session.

Writes sanitized evidence and UTF-8 byte measurements to:
    docs/acceptance/r6/dual_session_report.json
"""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from examples.r6.r6_workspace import DUAL_DISPLAY_ARCHITECTURE, DUAL_DISPLAY_GRAPH, TOKENS, build_r6_workspace
from loomind_bench.agent.mcp import auth_actor_var, auth_principal_var, auth_role_var, create_mcp_server
from loomind_bench.core.identity import Principal
from loomind_bench.core.r6_store import (
    BUDGET_CHANGES_BYTES,
    BUDGET_INDEX_BYTES,
    BUDGET_START_PACK_BYTES,
    BUDGET_UNCHANGED_BYTES,
    measure_utf8_bytes,
)
from loomind_bench.web.server import create_app


def _unwrap_mcp(res):
    if isinstance(res, tuple):
        res = res[1]
    if isinstance(res, dict):
        return res.get("result", res)
    if hasattr(res, "content") and res.content:
        return json.loads(res.content[0].text)
    if hasattr(res, "structured_content") and res.structured_content is not None:
        sc = res.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    return res


async def _call(mcp, principal: Principal, role: str, tool: str, args: dict):
    auth_role_var.set(role)
    auth_actor_var.set(principal.actor_label)
    auth_principal_var.set(principal)
    return _unwrap_mcp(await mcp.call_tool(tool, args))


def run_verification() -> dict:
    report: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "mode": "isolated_dual_session_mcp_and_http",
        "steps": [],
        "budgets_utf8_bytes": {},
        "ok": False,
    }

    with tempfile.TemporaryDirectory(prefix="loomind-r6-dual-") as tmp:
        out_dir = Path(tmp)
        cfg, db, r5, r6, owner = build_r6_workspace(out_dir, with_auth=True)
        app = create_app(config=cfg, db=db)
        mcp = create_mcp_server(db, cfg, r5_store=r5, r6_store=app.state.r6)

        c1 = Principal("agent:codex-a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 01")
        c2 = Principal("agent:codex-b", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 02")
        c3 = Principal("agent:codex-c", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 03")
        cc = Principal("agent:claude", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Claude Code")
        scoped = Principal("agent:scoped-pt", "agent", frozenset({"read", "write"}), frozenset({"project:ink-frame"}), "bearer", "Scoped")

        async def _story():
            # 1. Whole-graph propose & human approve
            prop = await _call(mcp, c1, "write", "loomind_workflow", {
                "action": "propose", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "expected_revision": 0, "request_id": "dual-mcp-01", "format": "graph",
                "graph": dict(DUAL_DISPLAY_GRAPH, architecture=DUAL_DISPLAY_ARCHITECTURE), "instance_id": "codex-01",
            })
            assert prop["ok"] and prop["summary"]["task_count"] == 6, prop
            pub = await _call(mcp, owner, "write", "loomind_workflow", {
                "action": "approve", "draft_id": prop["draft_id"], "note": "确认并行开发计划",
            })
            assert pub["ok"] and pub["revision"] == 1, pub
            report["steps"].append({"step": "1_propose_and_approve", "revision": pub["revision"], "ok": True})

            ref = {"project_slug": "ink-frame", "workflow_id": "dual-display"}
            architecture = await _call(mcp, c2, "read", "loomind_workflow", {"action": "architecture", **ref})
            assert architecture["workflows"][0]["architecture"] == DUAL_DISPLAY_ARCHITECTURE
            plan = await _call(mcp, c2, "read", "loomind_work", {"action": "plan", **ref, "feature_id": "display"})
            assert plan["parallel_candidates"] == ["F01", "F03"] and plan["alternatives"][0]["id"] == "F04"
            report["plan"] = {"ready_together": plan["parallel_candidates"], "requires_coordination": plan["alternatives"]}

            # 2. Parallel claim F01 (Codex 01) + F03 (Claude Code) + F04 conflict (Codex 03)
            claim_f01 = await _call(mcp, c1, "write", "loomind_work", {
                "action": "claim", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "task_id": "F01", "instance_id": "codex-01", "note": "重构断连重试与回执",
                "heartbeat_enabled": True,
            })
            claim_f03 = await _call(mcp, cc, "write", "loomind_work", {
                "action": "claim", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "task_id": "F03", "instance_id": "claude-01", "note": "对齐双屏裁切安全框",
                "heartbeat_enabled": False,
            })
            pf_f02 = await _call(mcp, c2, "read", "loomind_work", {
                "action": "preflight", "project_slug": "ink-frame", "workflow_id": "dual-display", "task_id": "F02",
            })
            claim_f04 = await _call(mcp, c3, "write", "loomind_work", {
                "action": "claim", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "task_id": "F04", "instance_id": "codex-03", "note": "修复重复发送",
            })
            assert claim_f01["ok"] and claim_f03["ok"]
            assert pf_f02["state"] == "waiting_dependency"
            assert claim_f04["ok"] is False and claim_f04["state"] == "conflict" and claim_f04["held_by_task"] == "F01"
            cur0 = claim_f01["cursor"]
            report["steps"].append({"step": "2_parallel_and_conflict", "f04_state": claim_f04["state"], "f02_state": pf_f02["state"], "ok": True})

            # 3. Task message + human patch F04 -> read-only review after F01
            msg = await _call(mcp, c1, "write", "loomind_work", {
                "action": "message", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "from_task": "F01", "task_id": "F04", "kind": "blocked",
                "text": "正在修改 send.ts，请保留样本等交付后复核", "instance_id": "codex-01",
            })
            assert msg["ok"]
            patch = app.state.r6.patch_workflow(
                "ink-frame", "dual-display",
                [
                    {"op": "update_task", "id": "F04", "set": {"title": "复核重复发送", "writes": [], "reads": ["repo:ink-frame/BLE/send.ts"], "read_only": True}},
                    {"op": "add_edge", "from": "F01", "to": "F04", "requires": "verified", "outputs": ["retry_report"]},
                ],
                owner, expected_revision=1, auto_approve=True, review_note="改为只读复核",
            )
            assert patch["ok"] and patch["revision"] == 2 and "F01" in patch["preserved_runs"] and "F03" in patch["preserved_runs"]
            report["steps"].append({"step": "3_message_and_manual_patch", "revision": patch["revision"], "preserved_runs": patch["preserved_runs"], "ok": True})

            # 4. F01 registers artifact, submits verified outputs -> F02 resumes, reads delta & acks idempotently
            art = await _call(mcp, c1, "write", "loomind_work", {
                "action": "register_artifact", "project_slug": "ink-frame",
                "source_artifact_id": "retry-rep-dual", "artifact_label": "回归报告.md",
                "artifact_kind": "report", "artifact_version": "1",
                "content_base64": base64.b64encode(b"# Retry Report\nOK").decode(),
            })
            assert art["ok"]
            sub = await _call(mcp, c1, "write", "loomind_work", {
                "action": "submit", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "task_id": "F01", "instance_id": "codex-01", "text": "拆分为提交回执和刷新结果",
                "outputs": {"api": "api@3", "retry_report": {"artifact_id": "retry-rep-dual"}},
                "verification_evidence": "断连重试用例通过", "mark_verified": True,
                "untested": ["真机色差"], "request_id": "sub-dual-f01",
            })
            assert sub["ok"] and "F02" in sub["unlocked"] and "F04" in sub["unlocked"]
            hf_id = next(h["handoff_id"] for h in sub["handoffs"] if h["to_task"] == "F02")

            pack = await _call(mcp, c2, "read", "loomind_work", {
                "action": "resume_pack", "project_slug": "ink-frame", "workflow_id": "dual-display",
                "task_id": "F02", "instance_id": "codex-02-fresh",
            })
            delta = await _call(mcp, c2, "read", "loomind_work", {
                "action": "changes", "project_slug": "ink-frame", "cursor": cur0, "max_bytes": BUDGET_CHANGES_BYTES,
            })
            unchanged = await _call(mcp, c2, "read", "loomind_work", {
                "action": "changes", "project_slug": "ink-frame", "cursor": delta["cursor"],
            })
            ack1 = await _call(mcp, c2, "write", "loomind_work", {
                "action": "acknowledge", "handoff_id": hf_id, "task_id": "F02", "instance_id": "codex-02-fresh",
            })
            ack2 = await _call(mcp, c2, "write", "loomind_work", {
                "action": "acknowledge", "handoff_id": hf_id, "task_id": "F02", "instance_id": "codex-02-fresh",
            })
            assert ack1["ok"] and ack1["duplicate"] is False and ack2["duplicate"] is True
            report["steps"].append({"step": "4_submit_handoff_and_idempotent_ack", "unlocked": sub["unlocked"], "ok": True})

            # 5. Brand-new session discovers CanvasKit without naming it + scoped agent isolation
            disc = await _call(mcp, c1, "read", "loomind_work", {
                "action": "discover", "project_slug": "ink-frame", "query": "做双屏裁切预览",
            })
            disc_scoped = await _call(mcp, scoped, "read", "loomind_work", {
                "action": "discover", "project_slug": "ink-frame", "query": "双屏裁切",
            })
            assert disc["ok"] and disc["projects"][0]["slug"] == "canvas-kit"
            assert "secret-lab" not in [p["slug"] for p in disc_scoped["projects"]]
            report["steps"].append({"step": "5_zero_hint_discovery_and_isolation", "top_hit": disc["projects"][0]["slug"], "ok": True})

            # Measure UTF-8 budgets
            b_index = measure_utf8_bytes(disc)
            b_pack = measure_utf8_bytes(pack)
            b_delta = measure_utf8_bytes(delta)
            b_unchanged = measure_utf8_bytes(unchanged)
            b_legacy = measure_utf8_bytes({"status": db.get_status(), "timeline": db.get_timeline(days=7)})
            report["budgets_utf8_bytes"] = {
                "discover_index": b_index,
                "discover_limit": BUDGET_INDEX_BYTES,
                "resume_pack": b_pack,
                "resume_pack_limit": BUDGET_START_PACK_BYTES,
                "delta_changes": b_delta,
                "delta_limit": BUDGET_CHANGES_BYTES,
                "unchanged_delta": b_unchanged,
                "unchanged_limit": BUDGET_UNCHANGED_BYTES,
                "legacy_status_plus_timeline": b_legacy,
            }
            assert b_index <= BUDGET_INDEX_BYTES
            assert b_pack <= BUDGET_START_PACK_BYTES
            assert b_delta <= BUDGET_CHANGES_BYTES
            assert b_unchanged <= BUDGET_UNCHANGED_BYTES

        asyncio.run(_story())

        # Quick HTTP sanity check under TestClient
        with TestClient(app) as client:
            res = client.get("/api/v1/r6/collaboration", headers={"Authorization": f"Bearer {TOKENS['agent_a']}"})
            assert res.status_code == 200 and res.json()["ok"], res.text
            report["http_collaboration_ok"] = True

    report["ok"] = True
    out_path = REPO_ROOT / "docs" / "acceptance" / "r6" / "dual_session_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    run_verification()
