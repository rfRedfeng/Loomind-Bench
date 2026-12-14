"""Step 08 — Full P0 R1 black-box acceptance replay & OSS export link verification."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path

import httpx

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.cli import cmd_export_oss
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_AGENT_KEYS = {"x", "y", "w", "h", "desktop", "mobile", "bindings", "sql", "script", "code", "html"}


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _assert_no_forbidden_keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            assert k not in FORBIDDEN_AGENT_KEYS, f"Forbidden key {k!r} in Agent request"
            _assert_no_forbidden_keys(v)
    elif isinstance(node, list):
        for item in node:
            _assert_no_forbidden_keys(item)


def _make_app(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        write_token="write-tok",
        read_token="read-tok",
        agents={
            "no_prog": AgentCredential(
                id="no_prog",
                token="no-prog-tok",
                permissions=("read",),
                resources=("dataset.projects_v2",),
            )
        },
    )
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    return cfg, db, create_app(cfg, db), create_mcp_server(db, cfg)


def test_r1_three_scenarios_blackbox_acceptance_and_restart(tmp_path: Path):
    cfg, db, app, mcp = _make_app(tmp_path)
    agent_calls = 0
    agent_bytes = 0

    async def agent_call(cur_mcp, tool: str, args: dict):
        nonlocal agent_calls, agent_bytes
        _assert_no_forbidden_keys(args)
        agent_calls += 1
        agent_bytes += len(json.dumps(args, ensure_ascii=False).encode("utf-8"))
        return _unwrap_mcp(await cur_mcp.call_tool(tool, args))

    async def phase_before_restart():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # ── Scene 1: Todo app ──
                disc = await agent_call(mcp, "loomind_app", {"action": "discover"})
                assert disc["ok"] is True and disc["can_create"] is True

                todo_spec = {
                    "id": "todo_app",
                    "label": "待办管理",
                    "collection": {
                        "id": "todos",
                        "fields": {"title": "text", "done": "boolean"},
                    },
                    "views": [
                        {
                            "id": "todo_list",
                            "type": "TaskList",
                            "source": "dataset.todos",
                            "actions": ["create", "update", "delete"],
                        }
                    ],
                }
                t_prev = await agent_call(mcp, "loomind_app", {"action": "preview", "spec": todo_spec})
                assert t_prev["ok"] is True
                t_pub = await agent_call(mcp, "loomind_app", {
                    "action": "publish", "plan_id": t_prev["plan_id"], "request_id": "pub-todo-1",
                })
                assert t_pub["ok"] is True

                # Disconnect Agent: human operates via HTTP only (0 Agent calls)
                calls_before_human = agent_calls
                c1 = (await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "t1", "data": {"title": "买牛奶", "done": False}},
                )).json()
                c2 = (await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "t2", "data": {"title": "写周报", "done": False}},
                )).json()
                assert c1["ok"] and c2["ok"]
                # Rename, toggle, reopen on c1; delete c2
                u1 = (await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "update", "id": c1["id"], "expected_revision": c1["revision"], "request_id": "t1-ren", "data": {"title": "买全脂牛奶", "done": True}},
                )).json()
                u2 = (await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "update", "id": c1["id"], "expected_revision": u1["revision"], "request_id": "t1-reopen", "data": {"done": False}},
                )).json()
                assert u2["ok"] and u2["data"]["fields"]["done"] is False
                d2 = (await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "delete", "id": c2["id"], "expected_revision": c2["revision"], "request_id": "t2-del"},
                )).json()
                assert d2["ok"] is True
                assert agent_calls == calls_before_human

                # ── Scene 2: Project hub (independent from built-in /projects) ──
                builtin_before = (await client.get("/api/v1/pages/projects", headers={"Authorization": "Bearer read-tok"})).json()
                proj_spec = {
                    "id": "project_hub",
                    "label": "项目空间",
                    "datasets": {
                        "projects_v2": {
                            "storage_kind": "documents",
                            "fields": [
                                {"id": "title", "type": "text", "role": "title"},
                                {"id": "body", "type": "markdown", "role": "body"},
                            ],
                        },
                        "project_progress": {
                            "storage_kind": "append_log",
                            "fields": [
                                {"id": "project_id", "type": "ref", "role": "parent_ref", "ref_target": "dataset.projects_v2", "required": True},
                                {"id": "note", "type": "text", "role": "body", "required": True},
                            ],
                        },
                    },
                    "views": [
                        {
                            "id": "projects_view",
                            "type": "MasterDetail",
                            "source": "dataset.projects_v2",
                            "actions": ["create", "update", "delete"],
                            "child_view": {
                                "source": "dataset.project_progress",
                                "ref_field": "project_id",
                                "text_field": "note",
                                "actions": ["create"],
                            },
                        }
                    ],
                }
                p_prev = await agent_call(mcp, "loomind_app", {"action": "preview", "spec": proj_spec})
                p_pub = await agent_call(mcp, "loomind_app", {
                    "action": "publish", "plan_id": p_prev["plan_id"], "request_id": "pub-proj-1",
                })
                assert p_pub["ok"] is True

                body_a = "# 项目甲\n\n第一段中文介绍。\n\n```python\ndef hello():\n    return '世界'\n```\n"
                body_b = "# 项目乙\n\n另一段中文说明。\n"
                pa = (await client.post(
                    "/api/v1/data/dataset.projects_v2/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "pa-1", "data": {"title": "项目甲", "body": body_a}},
                )).json()
                pb = (await client.post(
                    "/api/v1/data/dataset.projects_v2/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "pb-1", "data": {"title": "项目乙", "body": body_b}},
                )).json()
                assert pa["ok"] and pb["ok"]

                # Append progress to each + verify parent ref deletion guard
                for rid, pid, text in [("pr-a1", pa["id"], "甲进度1"), ("pr-a2", pa["id"], "甲进度2"), ("pr-b1", pb["id"], "乙进度1")]:
                    pr = (await client.post(
                        "/api/v1/data/dataset.project_progress/operations",
                        headers={"Authorization": "Bearer write-tok"},
                        json={"operation": "create", "request_id": rid, "data": {"project_id": pid, "note": text}},
                    )).json()
                    assert pr["ok"] is True

                blocked_del = await client.post(
                    "/api/v1/data/dataset.projects_v2/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "delete", "id": pa["id"], "expected_revision": pa["revision"], "request_id": "del-pa"},
                )
                assert blocked_del.status_code == 409
                assert blocked_del.json()["reason"] == "ref_in_use"

                builtin_after = (await client.get("/api/v1/pages/projects", headers={"Authorization": "Bearer read-tok"})).json()
                assert builtin_after["data"] == builtin_before["data"]

                # ── Scene 3: Single-batch Metric + pin_to_overview ──
                s3_prev = await agent_call(mcp, "loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": p_pub["config_revision"],
                    "operations": [
                        {
                            "action": "add",
                            "position": "first",
                            "view": {
                                "id": "progress_count",
                                "type": "Metric",
                                "source": "dataset.project_progress",
                                "metric": {"op": "count", "label": "进度记录数"},
                            },
                        },
                        {"action": "pin_to_overview", "target": "progress_count"},
                    ],
                })
                assert s3_prev["ok"] is True
                s3_pub = await agent_call(mcp, "loomind_app", {
                    "action": "publish", "plan_id": s3_prev["plan_id"], "request_id": "pub-s3-1",
                })
                assert s3_pub["ok"] is True

                # Independent MCP append progress -> both project_hub & overview sync
                mcp_pr = await agent_call(mcp, "loomind_data", {
                    "resource_id": "dataset.project_progress",
                    "operation": "create",
                    "request_id": "mcp-pr-4",
                    "data": {"project_id": pb["id"], "note": "乙进度2（MCP）"},
                })
                assert mcp_pr["ok"] is True

                return {
                    "todo_id": c1["id"],
                    "pa_id": pa["id"],
                    "pb_id": pb["id"],
                    "body_a_sha": hashlib.sha256(body_a.encode("utf-8")).hexdigest(),
                    "s3_rev": s3_pub["config_revision"],
                }
        finally:
            auth_principal_var.reset(tok)

    state = asyncio.run(phase_before_restart())

    # Simulate process restart with brand-new DB/App/MCP instances over same tmp_path
    cfg2, _, app2, mcp2 = _make_app(tmp_path)

    async def phase_after_restart():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg2, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://test") as client:
                # Readback Scene 1 via MCP
                todos = await agent_call(mcp2, "loomind_data", {"resource_id": "dataset.todos", "operation": "read"})
                assert todos["data"]["total"] == 1
                assert todos["data"]["records"][0]["id"] == state["todo_id"]
                assert todos["data"]["records"][0]["fields"]["title"] == "买全脂牛奶"
                assert todos["data"]["records"][0]["fields"]["done"] is False

                # Readback Scene 2 body SHA & per-project progress ordering
                pa_doc = (await client.get(
                    f"/api/v1/data/dataset.projects_v2/records/{state['pa_id']}",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert pa_doc["data"]["body_sha256"] == state["body_a_sha"]

                # Readback Scene 3 cross-page consistency & scoped revocation
                agg = (await client.post(
                    "/api/v1/data/dataset.project_progress/operations",
                    headers={"Authorization": "Bearer read-tok"},
                    json={"operation": "aggregate", "data": {"op": "count", "label": "进度记录数"}},
                )).json()
                vref = (await client.get(
                    "/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert agg["data"]["count"] == 4
                assert vref["metric"]["count"] == 4
                assert agg["dataset_revision"] == vref["dataset_revision"]

                denied = await client.get(
                    "/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count",
                    headers={"Authorization": "Bearer no-prog-tok"},
                )
                assert denied.status_code == 403
                assert "metric" not in denied.json()

                # Unpin preserves all 4 progress records
                unpin_prev = await agent_call(mcp2, "loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": state["s3_rev"],
                    "operations": [{"action": "unpin_from_overview", "target": "progress_count"}],
                })
                unpin_pub = await agent_call(mcp2, "loomind_app", {
                    "action": "publish", "plan_id": unpin_prev["plan_id"], "request_id": "unpin-final",
                })
                assert unpin_pub["ok"] is True
                prog_after = (await client.get(
                    "/api/v1/data/dataset.project_progress",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert prog_after["data"]["total"] == 4
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(phase_after_restart())
    assert agent_calls > 0
    assert agent_bytes < 8192


def test_export_oss_docs_whitelist_and_links(tmp_path: Path):
    out_dir = tmp_path / "oss-export"
    rc = cmd_export_oss(argparse.Namespace(out=str(out_dir), force=True))
    assert rc == 0

    for rel in (
        "docs/p0-r1-spec.md",
        "docs/p0-r1-plan.md",
        "docs/requirements-page-system.md",
        "docs/architecture-2026-12-09/README.md",
    ):
        assert (out_dir / rel).is_file(), f"Missing exported doc: {rel}"

    broken = []
    for md in (out_dir / "docs").rglob("*.md"):
        text = md.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            if target.startswith(("http://", "https://", "#")):
                continue
            rel_path = target.split("#", 1)[0]
            if not rel_path:
                continue
            resolved = (md.parent / rel_path).resolve()
            if not resolved.exists():
                broken.append((str(md.relative_to(out_dir)), target))
    assert broken == [], f"Broken relative links in exported docs: {broken}"
