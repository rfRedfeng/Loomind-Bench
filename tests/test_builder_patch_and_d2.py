"""Step 06 tests: standardized partial patch (add/move/update/remove) & D2 slot protection."""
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


def _setup(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(enabled=True, user_token="human-tok", read_token="read-tok", write_token="write-tok")
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    return cfg, db, create_app(cfg, db), create_mcp_server(db, cfg)


def test_partial_patch_atomic_rejection_diagnostics_and_data_preservation(tmp_path: Path):
    cfg, _, app, mcp = _setup(tmp_path)
    spec = {
        "id": "project_hub",
        "label": "项目笔记",
        "datasets": {
            "projects_doc": {"label": "项目", "storage_kind": "documents", "fields": {"title": "text", "intro": "markdown"}},
            "project_progress": {
                "label": "进度",
                "storage_kind": "append_log",
                "fields": {
                    "project_id": {"type": "ref", "role": "parent_ref", "ref_target": "dataset.projects_doc", "required": True},
                    "note": {"type": "text", "role": "body", "required": True},
                },
            },
        },
        "views": [
            {
                "id": "projects-view",
                "type": "MasterDetail",
                "source": "projects_doc",
                "actions": ["create", "update"],
                "child_view": {"source": "project_progress", "actions": ["create"]},
            }
        ],
    }

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "preview", "spec": spec}))
            pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                "action": "publish", "plan_id": prev["plan_id"], "request_id": "p6-init",
            }))
            rev0 = pub["config_revision"]
        finally:
            auth_principal_var.reset(tok)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            writer = {"Authorization": "Bearer write-tok"}
            reader = {"Authorization": "Bearer read-tok"}

            # Seed one project & progress record before patching
            pa = (await client.post("/api/v1/data/dataset.projects_doc/operations", headers=writer, json={
                "operation": "create", "request_id": "p6-rec", "data": {"title": "Alpha", "intro": "# Keep me"},
            })).json()
            assert pa["id"] == "rec-0001"

            app_dir = tmp_path / "pages" / "project_hub"
            before_files = {name: (app_dir / name).read_bytes() for name in ("app.json", "page.json", "layout.json")}

            # Batch where op 0 (move) is valid and op 1 (unknown target) fails -> entire batch rejected!
            bad_batch = await client.post("/api/v1/builder/preview", headers=writer, json={
                "mode": "patch",
                "app_id": "project_hub",
                "expected_revision": rev0,
                "operations": [
                    {"action": "move", "target": "projects-view", "position": "first"},
                    {"action": "remove", "target": "nonexistent"},
                ],
            })
            assert bad_batch.status_code == 404
            assert bad_batch.json()["failed_index"] == 1
            for name, raw in before_files.items():
                assert (app_dir / name).read_bytes() == raw

            # Removing protected primary view -> 422 protected_slot
            rm_prot = await client.post("/api/v1/builder/preview", headers=writer, json={
                "mode": "patch",
                "app_id": "project_hub",
                "expected_revision": rev0,
                "operations": [{"action": "remove", "target": "projects-view"}],
            })
            assert rm_prot.status_code == 422
            assert rm_prot.json()["reason"] == "protected_slot"

            # Stale expected_revision -> 409 revision_conflict
            stale = await client.post("/api/v1/builder/preview", headers=writer, json={
                "mode": "patch",
                "app_id": "project_hub",
                "expected_revision": "stale-rev",
                "operations": [{"action": "move", "target": "projects-view", "position": "first"}],
            })
            assert stale.status_code == 409

            # Valid patch: add Metric above projects-view, then update heading
            good_prev = await client.post("/api/v1/builder/preview", headers=writer, json={
                "mode": "patch",
                "app_id": "project_hub",
                "expected_revision": rev0,
                "operations": [
                    {
                        "action": "add",
                        "position": "first",
                        "view": {
                            "id": "progress-count",
                            "type": "Metric",
                            "source": "project_progress",
                            "heading": "进度统计",
                            "metric": {"op": "count", "label": "进度记录数"},
                        },
                    },
                    {"action": "update", "target": "projects-view", "heading": "全部项目"},
                ],
            })
            assert good_prev.status_code == 200
            good_pub = await client.post("/api/v1/builder/publish", headers=writer, json={
                "plan_id": good_prev.json()["plan_id"], "request_id": "p6-patch-1",
            })
            assert good_pub.status_code == 200

            page = (await client.get("/api/v1/pages/project_hub", headers=reader)).json()
            comps = page["definition"]["components"]
            assert [c["id"] for c in comps] == ["progress-count", "projects-view"]
            assert comps[1]["props"]["heading"] == "全部项目"

            # Existing document record preserved untouched
            got = (await client.get(f"/api/v1/data/dataset.projects_doc/records/{pa['id']}", headers=reader)).json()["data"]
            assert got["fields"]["intro"] == "# Keep me"

    asyncio.run(exercise())


def test_d2_four_counterexamples_blocked_while_custom_page_can_clear(tmp_path: Path):
    cfg, _, app, mcp = _setup(tmp_path)
    custom_dir = tmp_path / "pages" / "scratch"
    custom_dir.mkdir(parents=True)
    (custom_dir / "page.json").write_text(json.dumps({
        "id": "scratch", "route": "/scratch", "label": "Scratch",
        "schema": {"type": "object"},
        "components": [{"id": "m1", "type": "Metric", "props": {"label": "M"}}],
    }))
    (custom_dir / "layout.json").write_text(json.dumps({
        "revision": "1",
        "desktop": [{"id": "m1", "x": 0, "y": 0, "w": 3, "h": 2}],
        "mobile": [{"id": "m1", "x": 0, "y": 0, "w": 12, "h": 2}],
    }))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            writer = {"Authorization": "Bearer write-tok"}
            reader = {"Authorization": "Bearer read-tok"}

            cal = (await client.get("/api/v1/pages/calendar", headers=reader)).json()
            cal_rev = cal["config_revision"]

            # Counterexample 1: Calendar current.data -> /months/1
            b1 = dict(cal["bindings"], current={"data": "/months/1"})
            r1 = await client.put("/api/v1/pages/calendar/edit", headers=writer, json={
                "components": cal["definition"]["components"], "bindings": b1,
                "layout": cal["layout"], "revision": cal_rev,
            })
            assert r1.status_code == 422

            # Counterexample 4: Calendar agenda.data -> /months/0
            b4 = dict(cal["bindings"], agenda={"data": "/months/0"})
            r4 = await client.put("/api/v1/pages/calendar/edit", headers=writer, json={
                "components": cal["definition"]["components"], "bindings": b4,
                "layout": cal["layout"], "revision": cal_rev,
            })
            assert r4.status_code == 422

            ideas = (await client.get("/api/v1/pages/ideas", headers=reader)).json()
            ideas_rev = ideas["config_revision"]

            # Counterexample 2: Ideas components = []
            r2 = await client.put("/api/v1/pages/ideas/edit", headers=writer, json={
                "components": [], "bindings": {},
                "layout": {"desktop": [], "mobile": []}, "revision": ideas_rev,
            })
            assert r2.status_code == 422

            # Counterexample 3: Ideas bindings = {}
            r3 = await client.put("/api/v1/pages/ideas/edit", headers=writer, json={
                "components": ideas["definition"]["components"], "bindings": {},
                "layout": ideas["layout"], "revision": ideas_rev,
            })
            assert r3.status_code == 422

            # DELETE component & MCP remove on protected slot -> blocked
            del_http = await client.delete(f"/api/v1/pages/ideas/components/ideas?revision={ideas_rev}", headers=writer)
            assert del_http.status_code == 422

            tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
            try:
                mcp_rm = _unwrap_mcp(await mcp.call_tool("loomind_page_component", {
                    "page_id": "ideas", "action": "remove", "component": {"id": "ideas"}, "revision": ideas_rev,
                }))
                assert mcp_rm["ok"] is False
                assert mcp_rm["reason"] == "protected_slot"
            finally:
                auth_principal_var.reset(tok)

            # Custom user page clearing to [] still returns 200 OK
            scratch = (await client.get("/api/v1/pages/scratch", headers=reader)).json()
            ok_clear = await client.put("/api/v1/pages/scratch/edit", headers=writer, json={
                "components": [], "bindings": {},
                "layout": {"desktop": [], "mobile": []}, "revision": scratch["config_revision"],
            })
            assert ok_clear.status_code == 200

    asyncio.run(exercise())
