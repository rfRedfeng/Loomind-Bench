"""Milestone 2 tests: RecordTable, KanbanBoard, ChartCard builder, schema patch, delete_app, rollback."""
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


def _setup(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        write_token="write-tok",
        read_token="read-tok",
        agents={
            "no_read_work": AgentCredential(
                id="no_read_work",
                token="no-work-tok",
                permissions=("read",),
                resources=("dataset.other",),
            )
        },
    )
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    return cfg, db, create_app(cfg, db), create_mcp_server(db, cfg)


def test_p1_builder_components_evolve_pin_rollback_and_delete(tmp_path: Path):
    cfg, _, app, mcp = _setup(tmp_path)

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # 1. Create app with RecordTable + Metric(sum)
                spec = {
                    "id": "work_items",
                    "label": "工作台账",
                    "collection": {
                        "id": "work_items",
                        "fields": [
                            {"id": "title", "type": "text", "label": "事项", "role": "title", "required": True},
                            {"id": "hours", "type": "number", "label": "工时"},
                        ],
                    },
                    "views": [
                        {"id": "table", "type": "RecordTable", "source": "dataset.work_items", "actions": ["create", "update", "delete"]},
                        {"id": "total_hours", "type": "Metric", "source": "dataset.work_items", "metric": {"op": "sum", "field": "hours", "label": "总工时"}},
                    ],
                }
                prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "preview", "spec": spec}))
                assert prev["ok"] is True
                pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": prev["plan_id"], "request_id": "pub-work-1",
                }))
                assert pub["ok"] is True
                rev1 = pub["config_revision"]

                # Add a record
                r1 = (await client.post(
                    "/api/v1/data/dataset.work_items/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "create", "request_id": "w1", "data": {"title": "需求评审", "hours": 3}},
                )).json()
                assert r1["ok"] is True

                # 2. Single-batch: evolve_dataset (add enum status + date due) + KanbanBoard + ChartCard + pin_to_overview(ChartCard)
                patch_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "work_items",
                    "expected_revision": rev1,
                    "operations": [
                        {
                            "action": "evolve_dataset",
                            "dataset": "dataset.work_items",
                            "changes": [
                                {"op": "add_field", "field": {"id": "status", "type": "enum", "label": "状态", "options": ["待办", "进行中", "已完成"], "default": "待办"}},
                                {"op": "add_field", "field": {"id": "due", "type": "date", "label": "截止日"}},
                            ],
                        },
                        {
                            "action": "add",
                            "view": {
                                "id": "board",
                                "type": "KanbanBoard",
                                "source": "dataset.work_items",
                                "actions": ["create", "update", "delete"],
                                "group_field": "status",
                            },
                        },
                        {
                            "action": "add",
                            "view": {
                                "id": "by_status",
                                "type": "ChartCard",
                                "source": "dataset.work_items",
                                "chart": {"group_by": "status", "metric_op": "sum", "metric_field": "hours", "label": "各状态工时"},
                            },
                        },
                        {"action": "pin_to_overview", "target": "by_status"},
                    ],
                }))
                assert patch_prev["ok"] is True
                assert patch_prev["affected_pages"] == ["work_items", "overview"]
                assert patch_prev["evolved_datasets"] if "evolved_datasets" in patch_prev else patch_prev["dataset_evolutions"] == ["work_items"]

                patch_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": patch_prev["plan_id"], "request_id": "pub-patch-2",
                }))
                assert patch_pub["ok"] is True
                rev2 = patch_pub["config_revision"]

                # 3. Update record status & verify ChartCard ViewRef returns live grouped sum + 403 scoped revocation
                u1 = (await client.post(
                    "/api/v1/data/dataset.work_items/operations",
                    headers={"Authorization": "Bearer write-tok"},
                    json={"operation": "update", "id": r1["id"], "expected_revision": r1["revision"], "request_id": "u1", "data": {"status": "进行中"}},
                )).json()
                assert u1["ok"] is True

                vref = (await client.get(
                    "/api/v1/builder/view-ref?app_id=work_items&view_id=by_status",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert vref["ok"] is True and vref["view_type"] == "ChartCard"
                by_key = {b["key"]: b["value"] for b in vref["chart"]["buckets"]}
                assert by_key["进行中"] == 3 and by_key["待办"] == 0

                denied = await client.get(
                    "/api/v1/builder/view-ref?app_id=work_items&view_id=by_status",
                    headers={"Authorization": "Bearer no-work-tok"},
                )
                assert denied.status_code == 403
                assert "chart" not in denied.json()

                # 4. Rollback restores prior views while preserving dataset records
                rb_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "rollback",
                    "app_id": "work_items",
                    "expected_revision": rev2,
                }))
                assert rb_prev["ok"] is True
                rb_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": rb_prev["plan_id"], "request_id": "pub-rb-3",
                }))
                assert rb_pub["ok"] is True
                rev3 = rb_pub["config_revision"]
                app_after_rb = json.loads((tmp_path / "pages/work_items/app.json").read_text())
                assert [v["id"] for v in app_after_rb["views"]] == ["table", "total_hours"]

                assert rb_prev["cascade_unpinned"] == ["ref_work_items_by_status"]
                assert rb_pub["affected_pages"] == ["work_items", "overview"]
                overview = json.loads((tmp_path / "pages/overview/page.json").read_text())
                assert not any(c["id"] == "ref_work_items_by_status" for c in overview["components"])
                schema = json.loads((tmp_path / "datasets/work_items/schema.json").read_text())
                assert app_after_rb["datasets"]["work_items"]["schema"] == schema

                # 5. Delete the rolled-back app, preserving its data.
                del_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "delete",
                    "app_id": "work_items",
                    "expected_revision": rev3,
                }))
                assert del_prev["ok"] is True
                assert del_prev["cascade_unpinned"] == []
                assert del_prev["datasets_preserved"] == ["dataset.work_items"]

                del_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": del_prev["plan_id"], "request_id": "pub-del-4",
                }))
                assert del_pub["ok"] is True
                assert not (tmp_path / "pages/work_items").exists()
                ov_comps = json.loads((tmp_path / "pages/overview/page.json").read_text())["components"]
                assert all(c["id"] != "ref_work_items_by_status" for c in ov_comps)
                # Dataset records remain intact!
                rows = (await client.get("/api/v1/data/dataset.work_items", headers={"Authorization": "Bearer read-tok"})).json()
                assert rows["data"]["total"] == 1
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(exercise())
