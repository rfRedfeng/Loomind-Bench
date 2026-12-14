"""Tests for the minimal deterministic Builder (Step 03)."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.builder import BuilderError, BuilderService
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.core.page_store import PageStore
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _snapshot_tree(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_dir():
            snap[rel] = "<DIR>"
        else:
            snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


def _setup(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        read_token="read-tok",
        write_token="write-tok",
        agents={
            "writer_b": AgentCredential(token="agent-b-tok", role="write", resources=["*"]),
            "reader_only": AgentCredential(token="agent-ro-tok", role="read", resources=["*"]),
            "no_write_ds": AgentCredential(token="agent-nowrite-tok", role="write", resources=["datasets:create", "actions"]),
        },
    )
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    pages = PageStore(db, tmp_path / "pages")
    builder = BuilderService(db, pages)
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg, builder=builder)
    return cfg, db, pages, builder, app, mcp


TODO_APP_SPEC = {
    "id": "todos",
    "label": "待办管理",
    "purpose": "管理日常待办事项",
    "collection": {
        "id": "todos",
        "label": "待办事项",
        "fields": {"title": "text", "completed": "boolean"},
    },
    "views": [
        {"id": "main-tasks", "type": "TaskList", "source": "todos", "actions": ["create", "update", "delete"]},
    ],
}


def test_preview_has_zero_side_effects_and_compiles_deterministically(tmp_path: Path):
    cfg, _, _, builder, _, _ = _setup(tmp_path)
    principal = principal_for_token("write-tok", cfg, "bearer")

    before = _snapshot_tree(tmp_path)
    p1 = builder.preview(TODO_APP_SPEC, principal)
    after = _snapshot_tree(tmp_path)
    assert before == after, "preview must not create any files, dirs, or locks"

    p2 = builder.preview(TODO_APP_SPEC, principal)
    assert p1["compiled_digest"] == p2["compiled_digest"]
    assert p1["datasets_to_create"] == ["todos"]
    assert p1["plan_id"] != p2["plan_id"]


def test_builder_rejects_invalid_declarations_ambiguity_and_unauthorized_calls(tmp_path: Path):
    cfg, _, _, builder, app, _ = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    reader = principal_for_token("read-tok", cfg, "bearer")
    no_write_ds = principal_for_token("agent-nowrite-tok", cfg, "bearer")

    # Physical / imperative keys forbidden
    bad_coords = {**TODO_APP_SPEC, "views": [{**TODO_APP_SPEC["views"][0], "x": 0, "y": 0}]}
    with pytest.raises(BuilderError) as exc:
        builder.preview(bad_coords, writer)
    assert exc.value.reason == "invalid_declaration"

    # System route & traversal rejected
    with pytest.raises(BuilderError) as exc:
        builder.preview({**TODO_APP_SPEC, "route": "/settings"}, writer)
    assert exc.value.reason == "invalid_route"

    with pytest.raises(BuilderError) as exc:
        builder.preview({**TODO_APP_SPEC, "id": "../escape"}, writer)
    assert exc.value.reason == "invalid_app_id"

    # Ambiguous fields (two text fields without role='title')
    ambiguous = {
        "id": "amb",
        "label": "歧义",
        "collection": {"id": "amb", "fields": {"name": "text", "subtitle": "text", "done": "boolean"}},
        "views": [{"id": "v1", "type": "TaskList", "source": "amb", "actions": ["create"]}],
    }
    with pytest.raises(BuilderError) as exc:
        builder.preview(ambiguous, writer)
    assert exc.value.reason == "ambiguous_field"
    assert set(exc.value.details["candidates"]) == {"name", "subtitle"}

    # Read-only principal cannot preview or publish over HTTP
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.post("/api/v1/builder/preview", headers={"Authorization": "Bearer read-tok"}, json=TODO_APP_SPEC)).status_code == 403
            assert (await client.post("/api/v1/builder/publish", headers={"Authorization": "Bearer read-tok"}, json={"plan_id": "x", "request_id": "r1"})).status_code == 403

    asyncio.run(exercise())

    # Principal with datasets:create but without write grant on dataset.todos is rejected (no silent downgrade)
    with pytest.raises(BuilderError) as exc:
        builder.preview(TODO_APP_SPEC, no_write_ds)
    assert exc.value.status == 403

    # Read-only direct call rejected
    with pytest.raises(BuilderError) as exc:
        builder.preview(TODO_APP_SPEC, reader)
    assert exc.value.status == 403


def test_plan_binding_expiry_idempotency_and_crash_recovery(tmp_path: Path):
    cfg, _, _, builder, _, _ = _setup(tmp_path)
    writer_a = principal_for_token("write-tok", cfg, "bearer")
    writer_b = principal_for_token("agent-b-tok", cfg, "bearer")

    plan = builder.preview(TODO_APP_SPEC, writer_a)

    # Principal mismatch rejected
    with pytest.raises(BuilderError) as exc:
        builder.publish(plan["plan_id"], "pub-1", writer_b)
    assert exc.value.reason == "plan_mismatch"

    # Expired plan rejected
    expired = builder.preview(TODO_APP_SPEC, writer_a, ttl_seconds=1)
    builder._plans[expired["plan_id"]]["expires_at"] -= 10
    with pytest.raises(BuilderError) as exc:
        builder.publish(expired["plan_id"], "pub-exp", writer_a)
    assert exc.value.reason == "plan_expired"

    # Interrupted publish after datasets creation rolls back cleanly
    def crash_after_ds(stage: str):
        if stage == "after_datasets":
            raise RuntimeError("simulated disk error")

    with pytest.raises(BuilderError) as exc:
        builder.publish(plan["plan_id"], "pub-crash", writer_a, fault_hook=crash_after_ds)
    assert exc.value.reason == "publish_failed"
    assert not (tmp_path / "pages" / "todos").exists()
    assert not (tmp_path / "datasets" / "todos").exists()

    # Clean publish + idempotent retry
    r1 = builder.publish(plan["plan_id"], "pub-ok", writer_a)
    r2 = builder.publish(plan["plan_id"], "pub-ok", writer_a)
    assert r1 == r2
    assert r1["app_id"] == "todos"

    # Different request_id with existing app_id -> app_exists (409)
    with pytest.raises(BuilderError) as exc:
        builder.publish(plan["plan_id"], "pub-ok-2", writer_a)
    assert exc.value.reason == "app_exists"

    # Same request_id with different plan_id -> idempotency_conflict (409)
    with pytest.raises(BuilderError) as exc:
        builder.publish("plan-other", "pub-ok", writer_a)
    assert exc.value.reason == "idempotency_conflict"


def test_http_and_mcp_publish_and_block_legacy_config_bypass(tmp_path: Path):
    cfg, _, _, _, app, mcp = _setup(tmp_path)

    async def exercise():
        # 1. MCP discover -> preview -> publish
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            disc = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "discover"}))
            assert disc["can_create"] is True

            prev = _unwrap_mcp(await mcp.call_tool("loomind_app", {"action": "preview", "spec": TODO_APP_SPEC}))
            assert prev["ok"] is True

            pub = _unwrap_mcp(await mcp.call_tool("loomind_app", {
                "action": "publish", "plan_id": prev["plan_id"], "request_id": "mcp-pub-1",
            }))
            assert pub["ok"] is True
            cfg_rev = pub["config_revision"]

            # Legacy MCP loomind_page_component cannot bypass app.json
            bypass_mcp = _unwrap_mcp(await mcp.call_tool("loomind_page_component", {
                "page_id": "todos", "action": "remove", "component": {"id": "main-tasks"}, "revision": cfg_rev,
            }))
            assert bypass_mcp["ok"] is False
            assert bypass_mcp["reason"] == "app_managed"
        finally:
            auth_principal_var.reset(tok)

        # 2. HTTP readback + legacy HTTP bypass guards + HTTP builder flow
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            writer = {"Authorization": "Bearer write-tok"}
            reader = {"Authorization": "Bearer read-tok"}

            page = await client.get("/api/v1/pages/todos", headers=reader)
            assert page.status_code == 200
            assert page.json()["definition"]["components"][0]["type"] == "TaskList"

            ds = await client.get("/api/v1/data/dataset.todos", headers=reader)
            assert ds.status_code == 200
            assert ds.json()["data"]["total"] == 0

            # Legacy /edit, /components, and /data write routes reject app.json-managed pages
            edit_resp = await client.put("/api/v1/pages/todos/edit", headers=writer, json={
                "components": [], "bindings": {}, "layout": {"desktop": [], "mobile": []}, "revision": cfg_rev,
            })
            assert edit_resp.status_code == 409

            add_resp = await client.post("/api/v1/pages/todos/components", headers=writer, json={
                "type": "Metric", "revision": cfg_rev,
            })
            assert add_resp.status_code == 409

            data_resp = await client.put("/api/v1/pages/todos/data", headers=writer, json={
                "data": {"x": 1}, "revision": 0,
            })
            assert data_resp.status_code == 403

            # HTTP discover -> preview -> publish for a second app
            http_disc = await client.get("/api/v1/builder/discover", headers=reader)
            assert http_disc.status_code == 200
            assert any(d["id"] == "dataset.todos" for d in http_disc.json()["datasets"])

            second_spec = {
                "id": "reading",
                "label": "阅读清单",
                "collection": {"id": "reading_items", "fields": {"title": "text", "done": "boolean"}},
                "views": [{"id": "list", "type": "TaskList", "source": "reading_items", "actions": ["create", "update"]}],
            }
            hp = await client.post("/api/v1/builder/preview", headers=writer, json=second_spec)
            assert hp.status_code == 200
            hpub = await client.post("/api/v1/builder/publish", headers=writer, json={
                "plan_id": hp.json()["plan_id"], "request_id": "http-pub-1",
            })
            assert hpub.status_code == 200
            assert hpub.json()["app_id"] == "reading"

    asyncio.run(exercise())


@pytest.mark.parametrize("stage", ["after_datasets", "after_page_commit", "after_receipt"])
def test_publish_interrupt_retry(tmp_path, stage):
    cfg, _, _, builder, _, _ = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    pid = builder.preview(TODO_APP_SPEC, writer)["plan_id"]

    def interrupt(point):
        if point == stage:
            raise SystemExit()

    with pytest.raises(SystemExit):
        builder.publish(pid, "retry", writer, fault_hook=interrupt)
    assert (tmp_path / ".builder_publish.txn").exists()
    result = builder.publish(pid, "retry", writer)
    assert result["ok"] and result == builder.publish(pid, "retry", writer)
    assert not (tmp_path / ".builder_publish.txn").exists()
    assert (tmp_path / "pages/todos/app.json").is_file()
    assert (tmp_path / "datasets/todos/schema.json").is_file()


def test_publish_rechecks_scope_and_existing_directories(tmp_path):
    from dataclasses import replace

    cfg, _, _, builder, _, _ = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    pid = builder.preview(TODO_APP_SPEC, writer)["plan_id"]
    limited = replace(writer, resource_grants=frozenset({"datasets:create"}))
    with pytest.raises(BuilderError) as exc:
        builder.publish(pid, "create", limited)
    assert exc.value.status == 403
    existing = tmp_path / "datasets/todos"
    existing.mkdir(parents=True)
    with pytest.raises(BuilderError) as exc:
        builder.publish(pid, "create", writer)
    assert exc.value.reason == "dataset_exists"
    assert existing.is_dir() and not (tmp_path / "pages/todos").exists()


def test_minimal_agent_input_and_scoped_discovery(tmp_path):
    cfg, _, _, builder, _, _ = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    spec = {"label": "待办管理", "collection": {"fields": {"title": "text", "completed": "boolean"}},
            "views": [{"type": "TaskList", "actions": ["create", "update", "delete"]}]}
    plan = builder.preview(spec, writer)
    assert plan["delete_enabled"] == plan["view_ids"] == ["view-1"]
    assert builder.preview(spec, writer)["compiled_digest"] == plan["compiled_digest"]
    assert "id" not in spec["views"][0] and "id" not in spec["collection"]
    reply = builder.publish(plan["plan_id"], "minimal", writer)
    found = builder.discover(writer, reply["app_id"])
    assert found["config_revision"] == reply["config_revision"]
    assert found["sources"] == reply["datasets"]
    assert found["views"][0]["id"] == reply["view_ids"][0]
    limited = principal_for_token("agent-nowrite-tok", cfg, "bearer")
    with pytest.raises(BuilderError) as exc:
        builder.discover(limited, reply["app_id"])
    assert exc.value.status == 403
