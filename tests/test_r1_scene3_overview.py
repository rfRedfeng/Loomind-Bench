"""Step 07 — Scene 3 tests: live Metric, Overview ViewRef, two-page atomic pin/unpin & revocation."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.builder import BuilderError, BuilderService
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_role, principal_for_token
from loomind_bench.core.page_store import PageStore
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _setup_workspace(tmp_path: Path, *, with_scoped: bool = False):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        write_token="write-tok",
        read_token="read-tok",
        agents=(
            {
                "no_prog": AgentCredential(
                    id="no_prog",
                    token="no-prog-tok",
                    permissions=("read",),
                    resources=("dataset.projects_v2",),
                )
            }
            if with_scoped
            else {}
        ),
    )
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg)
    return cfg, db, tmp_path, app, mcp


async def _setup_project_hub(client: httpx.AsyncClient, mcp):
    spec = {
        "id": "project_hub",
        "label": "项目空间",
        "purpose": "长文介绍与进度记录",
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
    prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "preview", "spec": spec}))
    assert prev["ok"] is True
    pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
        "action": "publish", "plan_id": prev["plan_id"], "request_id": "pub-proj-1",
    }))
    assert pub["ok"] is True

    p1 = (await client.post(
        "/api/v1/data/dataset.projects_v2/operations",
        headers={"Authorization": "Bearer write-tok"},
        json={
            "operation": "create",
            "request_id": "p1-create",
            "data": {"title": "项目甲", "body": "# 项目甲介绍\n\n```python\nprint(1)\n```\n"},
        },
    )).json()
    assert p1["ok"] is True
    pid = p1["id"]

    prog1 = (await client.post(
        "/api/v1/data/dataset.project_progress/operations",
        headers={"Authorization": "Bearer write-tok"},
        json={
            "operation": "create",
            "request_id": "prog-1",
            "data": {"project_id": pid, "note": "完成第一阶段设计"},
        },
    )).json()
    assert prog1["ok"] is True
    return pub["config_revision"], pid


def test_scene3_single_batch_metric_and_pin_plus_ratio_guard(tmp_path: Path):
    cfg, db, inst, app, mcp = _setup_workspace(tmp_path)

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                rev, _ = await _setup_project_hub(client, mcp)

                # Reject ratio on non-boolean text dataset (cannot infer % from free text)
                bad_ratio = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": rev,
                    "operations": [
                        {
                            "action": "add",
                            "position": "first",
                            "view": {
                                "id": "progress_pct",
                                "type": "Metric",
                                "source": "dataset.project_progress",
                                "metric": {"op": "ratio", "label": "完成率"},
                            },
                        }
                    ],
                }))
                assert bad_ratio["ok"] is False
                assert "布尔" in bad_ratio["message"]

                # Valid single batch: add count Metric + pin_to_overview
                prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": rev,
                    "operations": [
                        {
                            "action": "add",
                            "position": "first",
                            "view": {
                                "id": "progress_count",
                                "type": "Metric",
                                "source": "dataset.project_progress",
                                "heading": "进度记录数",
                                "metric": {"op": "count", "label": "进度记录数"},
                            },
                        },
                        {"action": "pin_to_overview", "target": "progress_count"},
                    ],
                }))
                assert prev["ok"] is True
                assert prev["affected_pages"] == ["project_hub", "overview"]
                assert prev["metric_summaries"][0]["op"] == "count"
                assert prev["metric_summaries"][0]["unit"] == "条记录"
                # Preview has zero side effects
                assert not (inst / "pages" / "overview" / "page.json").exists()
                assert len(json.loads((inst / "pages" / "project_hub" / "app.json").read_text())["views"]) == 1

                pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish",
                    "plan_id": prev["plan_id"],
                    "request_id": "pub-pin-1",
                }))
                assert pub["ok"] is True
                assert pub["affected_pages"] == ["project_hub", "overview"]

                # Verify neither project_hub/page.json nor overview/page.json copies Markdown body or metric snapshots
                ph_page = (inst / "pages" / "project_hub" / "page.json").read_text(encoding="utf-8")
                ov_page = (inst / "pages" / "overview" / "page.json").read_text(encoding="utf-8")
                assert "项目甲介绍" not in ph_page and "项目甲介绍" not in ov_page
                assert "完成第一阶段设计" not in ov_page
                ov_comp_types = {c["id"]: c["type"] for c in json.loads(ov_page)["components"]}
                assert ov_comp_types["ref_project_hub_progress_count"] == "ViewRef"
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(exercise())


def test_scene3_two_page_atomicity_concurrency_and_rollback(tmp_path: Path):
    cfg, db, inst, app, mcp = _setup_workspace(tmp_path)

    async def seed():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await _setup_project_hub(client, mcp)
        finally:
            auth_principal_var.reset(tok)

    rev, _ = asyncio.run(seed())

    builder = BuilderService(db, PageStore(db, inst / "pages"))
    principal = principal_for_role("write", "bearer", "agent")
    prev = builder.preview_patch(
        "project_hub",
        rev,
        [
            {
                "action": "add",
                "view": {
                    "id": "progress_count",
                    "type": "Metric",
                    "source": "dataset.project_progress",
                    "metric": {"op": "count", "label": "进度记录数"},
                },
            },
            {"action": "pin_to_overview", "target": "progress_count"},
        ],
        principal,
    )

    # 1. Fault injection between project_hub commit and overview commit -> rollback project_hub
    def _boom(stage: str) -> None:
        if stage == "after_app_commit":
            raise RuntimeError("injected crash between pages")

    with pytest.raises(BuilderError) as exc_info:
        builder.publish(prev["plan_id"], "req-fault-1", principal, fault_hook=_boom)
    assert exc_info.value.reason == "publish_failed"
    assert len(json.loads((inst / "pages" / "project_hub" / "app.json").read_text())["views"]) == 1
    assert not (inst / "pages" / "overview" / "page.json").exists()

    # 2. Concurrent edit on overview before publish -> 409, neither page changes
    prev2 = builder.preview_patch(
        "project_hub",
        rev,
        [
            {
                "action": "add",
                "view": {
                    "id": "progress_count",
                    "type": "Metric",
                    "source": "dataset.project_progress",
                    "metric": {"op": "count", "label": "进度记录数"},
                },
            },
            {"action": "pin_to_overview", "target": "progress_count"},
        ],
        principal,
    )
    ov_dir = inst / "pages" / "overview"
    ov_dir.mkdir(parents=True, exist_ok=True)
    builtin_ov = json.loads((ROOT / "loomind_bench/page_system/pages/overview/page.json").read_text())
    builtin_ov["purpose"] = "并发修改过"
    (ov_dir / "page.json").write_text(json.dumps(builtin_ov, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(BuilderError) as conflict:
        builder.publish(prev2["plan_id"], "req-conflict-1", principal)
    assert conflict.value.reason == "revision_conflict"
    assert conflict.value.status == 409
    assert len(json.loads((inst / "pages" / "project_hub" / "app.json").read_text())["views"]) == 1
    assert "ViewRef" not in (ov_dir / "page.json").read_text(encoding="utf-8")


def test_scene3_mcp_append_sync_revocation_and_cascade_unpin(tmp_path: Path):
    cfg, db, inst, app, mcp = _setup_workspace(tmp_path, with_scoped=True)

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                rev, pid = await _setup_project_hub(client, mcp)
                prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": rev,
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
                }))
                pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": prev["plan_id"], "request_id": "pub-pin-sync",
                }))
                assert pub["ok"] is True

                q = db.event_bus.subscribe()
                try:
                    mcp_prog = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                        "resource_id": "dataset.project_progress",
                        "operation": "create",
                        "request_id": "mcp-prog-2",
                        "data": {"project_id": pid, "note": "MCP 独立追加的第二条进度"},
                    }))
                    assert mcp_prog["ok"] is True
                    events = []
                    while not q.empty():
                        events.append(json.loads(q.get_nowait()))
                    assert any(e.get("type") == "dataset_changed" for e in events)
                finally:
                    db.event_bus.unsubscribe(q)

                agg_res = (await client.post(
                    "/api/v1/data/dataset.project_progress/operations",
                    headers={"Authorization": "Bearer read-tok"},
                    json={"operation": "aggregate", "data": {"op": "count", "label": "进度记录数"}},
                )).json()
                ref_res = (await client.get(
                    "/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert agg_res["data"]["count"] == 2
                assert ref_res["metric"]["count"] == 2
                assert agg_res["dataset_revision"] == ref_res["dataset_revision"]

                # Scoped token without dataset.project_progress read permission -> 403, zero leaked value
                denied = await client.get(
                    "/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count",
                    headers={"Authorization": "Bearer no-prog-tok"},
                )
                assert denied.status_code == 403
                assert "metric" not in denied.json()

                # Anonymous / logged-out client -> 401
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
                    unauth = await anon.get("/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count")
                    assert unauth.status_code == 401

                # Test unpin_from_overview preserves source app & data
                unpin_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": pub["config_revision"],
                    "operations": [{"action": "unpin_from_overview", "target": "progress_count"}],
                }))
                assert unpin_prev["ok"] is True
                assert unpin_prev["affected_pages"] == ["project_hub", "overview"]
                unpin_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": unpin_prev["plan_id"], "request_id": "unpin-1",
                }))
                assert unpin_pub["ok"] is True
                ov_comps = json.loads((inst / "pages" / "overview" / "page.json").read_text())["components"]
                assert all(c["id"] != "ref_project_hub_progress_count" for c in ov_comps)

                # Re-pin then remove Metric -> cascade_unpinned
                repin_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": unpin_pub["config_revision"],
                    "operations": [{"action": "pin_to_overview", "target": "progress_count"}],
                }))
                repin_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": repin_prev["plan_id"], "request_id": "repin-1",
                }))
                assert repin_pub["ok"] is True

                rm_prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "patch",
                    "app_id": "project_hub",
                    "expected_revision": repin_pub["config_revision"],
                    "operations": [{"action": "remove", "target": "progress_count"}],
                }))
                assert rm_prev["ok"] is True
                assert rm_prev["affected_pages"] == ["project_hub", "overview"]
                assert rm_prev["cascade_unpinned"] == ["ref_project_hub_progress_count"]
                rm_pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                    "action": "publish", "plan_id": rm_prev["plan_id"], "request_id": "rm-metric-1",
                }))
                assert rm_pub["ok"] is True

                ov_comps2 = json.loads((inst / "pages" / "overview" / "page.json").read_text())["components"]
                assert all(c["id"] != "ref_project_hub_progress_count" for c in ov_comps2)
                gone = await client.get(
                    "/api/v1/builder/view-ref?app_id=project_hub&view_id=progress_count",
                    headers={"Authorization": "Bearer read-tok"},
                )
                assert gone.status_code == 404
                assert gone.json()["reason"] == "source_unavailable"
                all_prog = (await client.get(
                    "/api/v1/data/dataset.project_progress",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert all_prog["data"]["total"] == 2
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(exercise())
