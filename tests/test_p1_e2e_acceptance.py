"""Milestone 4 — Full P1 Core Engine black-box E2E acceptance test."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _make_env(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        write_token="write-tok",
        read_token="read-tok",
        agents={
            "scoped_no_study": AgentCredential(
                id="scoped_no_study",
                token="no-study-tok",
                permissions=("read",),
                resources=("dataset.other",),
            )
        },
    )
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    return cfg, db, create_app(cfg, db), create_mcp_server(db, cfg)


def test_p1_full_e2e_lifecycle_and_restart_persistence(tmp_path: Path):
    cfg, _, app, mcp = _make_env(tmp_path)

    async def phase_one():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # 1. Create study tracker with RecordTable + Metric(avg)
                spec = {
                    "id": "study_tracker",
                    "label": "学习追踪",
                    "collection": {
                        "id": "study_logs",
                        "fields": [
                            {"id": "topic", "type": "text", "label": "主题", "role": "title", "required": True},
                            {"id": "minutes", "type": "number", "label": "时长(分)"},
                            {"id": "tags", "type": "tags", "label": "标签"},
                        ],
                    },
                    "views": [
                        {"id": "logs_table", "type": "RecordTable", "source": "dataset.study_logs", "actions": ["create", "update", "delete"]},
                        {"id": "avg_minutes", "type": "Metric", "source": "dataset.study_logs", "metric": {"op": "avg", "field": "minutes", "label": "平均时长"}},
                    ],
                }
                prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "preview", "spec": spec}))
                pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": prev["plan_id"], "request_id": "p1-e2e-1",
                }))
                assert pub["ok"] is True

                # 2. Seed records via HTTP
                r1 = (await client.post(
                    "/api/v1/data/dataset.study_logs/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "s1", "data": {"topic": "React Hooks", "minutes": 45, "tags": ["前端"]}},
                )).json()
                r2 = (await client.post(
                    "/api/v1/data/dataset.study_logs/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "s2", "data": {"topic": "File-First 事务", "minutes": 75, "tags": ["后端", "存储"]}},
                )).json()
                assert r1["ok"] and r2["ok"]

                # 3. Single-batch schema evolution + KanbanBoard + ChartCard + pin_to_overview(ChartCard)
                p_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "study_tracker",
                    "expected_revision": pub["config_revision"],
                    "operations": [
                        {
                            "action": "evolve_dataset",
                            "dataset": "dataset.study_logs",
                            "changes": [
                                {"op": "add_field", "field": {"id": "stage", "type": "enum", "label": "阶段", "options": ["计划", "学习中", "已掌握"], "default": "计划"}},
                                {"op": "add_field", "field": {"id": "studied_on", "type": "date", "label": "日期"}},
                            ],
                        },
                        {
                            "action": "add",
                            "view": {
                                "id": "stage_board",
                                "type": "KanbanBoard",
                                "source": "dataset.study_logs",
                                "actions": ["create", "update", "delete"],
                                "group_field": "stage",
                            },
                        },
                        {
                            "action": "add",
                            "view": {
                                "id": "stage_chart",
                                "type": "ChartCard",
                                "source": "dataset.study_logs",
                                "chart": {"group_by": "stage", "metric_op": "sum", "metric_field": "minutes", "label": "各阶段时长"},
                            },
                        },
                        {"action": "pin_to_overview", "target": "stage_chart"},
                    ],
                }))
                assert p_prev["ok"] is True
                p_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": p_prev["plan_id"], "request_id": "p1-e2e-2",
                }))
                assert p_pub["ok"] is True

                # 4. Move r2 to "已掌握" & set date
                upd = (await client.post(
                    "/api/v1/data/dataset.study_logs/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "update", "id": r2["id"], "expected_revision": r2["revision"], "request_id": "s2-move", "data": {"stage": "已掌握", "studied_on": "2026-12-14"}},
                )).json()
                assert upd["ok"] is True
                return p_pub["config_revision"]
        finally:
            auth_principal_var.reset(tok)

    rev_after_patch = asyncio.run(phase_one())

    # Simulate process restart with new DB/App/MCP
    cfg2, _, app2, mcp2 = _make_env(tmp_path)

    async def phase_after_restart():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg2, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://test") as client:
                # Verify ChartCard ViewRef across restart + scoped 403
                vref = (await client.get(
                    "/api/v1/builder/view-ref?app_id=study_tracker&view_id=stage_chart",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert vref["view_type"] == "ChartCard"
                by_key = {b["key"]: b["value"] for b in vref["chart"]["buckets"]}
                assert by_key["已掌握"] == 75

                denied = await client.get(
                    "/api/v1/builder/view-ref?app_id=study_tracker&view_id=stage_chart",
                    headers={"Authorization": "Bearer no-study-tok"},
                )
                assert denied.status_code == 403

                # Rollback app views -> preserves records, restores 2 views
                rb_prev = _unwrap_mcp(await mcp2.call_tool("loomind_app", {
                    "action": "preview", "mode": "rollback", "app_id": "study_tracker", "expected_revision": rev_after_patch,
                }))
                rb_pub = _unwrap_mcp(await mcp2.call_tool("loomind_app", {
                    "action": "publish", "plan_id": rb_prev["plan_id"], "request_id": "p1-e2e-rb",
                }))
                assert rb_pub["ok"] is True

                # Delete app -> cascades overview ViewRef removal, preserves study_logs dataset
                del_prev = _unwrap_mcp(await mcp2.call_tool("loomind_app", {
                    "action": "preview", "mode": "delete", "app_id": "study_tracker", "expected_revision": rb_pub["config_revision"],
                }))
                del_pub = _unwrap_mcp(await mcp2.call_tool("loomind_app", {
                    "action": "publish", "plan_id": del_prev["plan_id"], "request_id": "p1-e2e-del",
                }))
                assert del_pub["ok"] is True
                assert del_pub["datasets_preserved"] == ["dataset.study_logs"]

                logs = _unwrap_mcp(await mcp2.call_tool("loomind_data", {
                    "resource_id": "dataset.study_logs", "operation": "read",
                }))
                assert logs["data"]["total"] == 2
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(phase_after_restart())
