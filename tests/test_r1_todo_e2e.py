"""Scene 1 E2E test: Agent creates Todo app, human operates after Agent disconnects, restart & readback."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AuthConfig, load_config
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


def _boot(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(enabled=True, user_token="human-tok", read_token="read-tok", write_token="write-tok")
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg)
    return cfg, db, app, mcp


def test_scene1_todo_app_full_lifecycle_across_restart(tmp_path: Path):
    # 1. Agent creates Todo app via MCP loomind_app (discover -> preview -> publish)
    cfg1, db1, app1, mcp1 = _boot(tmp_path)
    spec = {
        "id": "todos",
        "label": "待办管理",
        "purpose": "日常待办事项",
        "collection": {
            "id": "todos",
            "label": "待办事项",
            "fields": {"title": "text", "completed": "boolean"},
        },
        "views": [
            {"id": "tasks", "type": "TaskList", "source": "todos", "actions": ["create", "update", "delete"]},
        ],
    }

    async def phase1_agent_create():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg1, "mcp"))
        try:
            disc = _unwrap_mcp(await mcp1.call_tool("loomind_app", {"action": "discover"}))
            assert disc["can_create"] is True
            prev = _unwrap_mcp(await mcp1.call_tool("loomind_app", {"action": "preview", "spec": spec}))
            assert prev["ok"] is True
            assert not (tmp_path / "datasets" / "todos").exists()
            pub = _unwrap_mcp(await mcp1.call_tool("loomind_app", {
                "action": "publish", "plan_id": prev["plan_id"], "request_id": "scene1-pub",
            }))
            assert pub["ok"] is True
            assert pub["app_id"] == "todos"
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(phase1_agent_create())

    # 2. Agent is disconnected; human uses browser session + CSRF to operate real records
    async def phase2_human_browser():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://localhost") as client:
            login = await client.post("/api/v1/login", json={"token": "human-tok"})
            assert login.status_code == 200
            csrf = {"Origin": "http://localhost", "X-Loomind-CSRF": "1"}

            # SPA shell & page definition load cleanly
            assert (await client.get("/todos")).status_code == 200
            pages = (await client.get("/api/v1/pages")).json()["pages"]
            assert any(p["id"] == "todos" and p["route"] == "/todos" for p in pages)
            page_def = (await client.get("/api/v1/pages/todos")).json()
            assert page_def["definition"]["components"][0]["type"] == "TaskList"

            # Add 2 items
            r1 = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "create", "request_id": "t-add-1", "data": {"title": "写测试"},
            })
            r2 = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "create", "request_id": "t-add-2", "data": {"title": "买咖啡"},
            })
            assert r1.status_code == 200 and r2.status_code == 200
            id1, id2 = r1.json()["id"], r2.json()["id"]

            # Duplicate retry with same request_id does not duplicate
            r1_dup = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "create", "request_id": "t-add-1", "data": {"title": "写测试"},
            })
            assert r1_dup.status_code == 200 and r1_dup.json()["id"] == id1

            # Read-only bearer cannot mutate
            ro_mut = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers={"Authorization": "Bearer read-tok"},
                json={"operation": "create", "request_id": "ro-x", "data": {"title": "No"}},
            )
            assert ro_mut.status_code == 403

            # Rename item 1
            upd = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "update", "id": id1, "expected_revision": 1, "request_id": "t-ren-1",
                "data": {"title": "写完整测试"},
            })
            assert upd.status_code == 200 and upd.json()["revision"] == 2

            # Stale conflict returns current_record so frontend preserves draft
            stale = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "update", "id": id1, "expected_revision": 1, "request_id": "t-stale",
                "data": {"title": "冲突草稿"},
            })
            assert stale.status_code == 409
            assert stale.json()["current_revision"] == 2
            assert stale.json()["current_record"]["fields"]["title"] == "写完整测试"

            # Check item 1 complete -> 50%
            chk = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "update", "id": id1, "expected_revision": 2, "request_id": "t-chk-1",
                "data": {"completed": True},
            })
            assert chk.status_code == 200 and chk.json()["revision"] == 3
            agg1 = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "aggregate", "data": {"op": "ratio", "field": "completed"},
            })
            assert agg1.json()["data"]["percent"] == 50.0

            # Reopen item 1 -> 0%
            reopen = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "update", "id": id1, "expected_revision": 3, "request_id": "t-reopen-1",
                "data": {"completed": False},
            })
            assert reopen.status_code == 200 and reopen.json()["revision"] == 4
            agg2 = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "aggregate", "data": {"op": "ratio", "field": "completed"},
            })
            assert agg2.json()["data"]["percent"] == 0.0

            # Delete item 2 -> total 1
            deleted = await client.post("/api/v1/data/dataset.todos/operations", headers=csrf, json={
                "operation": "delete", "id": id2, "expected_revision": 1, "request_id": "t-del-2",
            })
            assert deleted.status_code == 200

    asyncio.run(phase2_human_browser())

    # 3. Simulate server restart & Agent reconnect
    cfg2, db2, app2, mcp2 = _boot(tmp_path)

    async def phase3_restart_and_mcp_readback():
        tok = auth_principal_var.set(principal_for_token("read-tok", cfg2, "mcp"))
        try:
            read_res = _unwrap_mcp(await mcp2.call_tool("loomind_data", {
                "resource_id": "dataset.todos", "operation": "read",
            }))
            assert read_res["data"]["total"] == 1
            rec = read_res["data"]["records"][0]
            assert rec["id"] == "rec-0001"
            assert rec["revision"] == 4
            assert rec["fields"]["title"] == "写完整测试"
            assert rec["fields"]["completed"] is False

            agg_res = _unwrap_mcp(await mcp2.call_tool("loomind_data", {
                "resource_id": "dataset.todos", "operation": "aggregate",
                "data": {"op": "count"},
            }))
            assert agg_res["data"]["count"] == 1
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(phase3_restart_and_mcp_readback())
