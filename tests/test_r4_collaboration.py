"""R4.1-B/C acceptance tests: exact-match sync and read-only card presentation."""
from __future__ import annotations

import asyncio
import io
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.builder import BuilderError
from loomind_bench.core.datasets import DatasetError, DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from tests.r3_fixtures import build_r3_workspace_alpha


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _seed_project(env, slug: str = "demo-proj", name: str = "演示项目") -> None:
    with sqlite3.connect(env.cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO projects (slug, name, updated_at, revision) VALUES (?, ?, ?, 1)",
            (slug, name, "2026-12-23T10:00:00+08:00"),
        )


def _sync_dataset(store: DatasetStore, ds_id: str = "sync_demo") -> None:
    store.create_dataset({
        "id": ds_id,
        "label": "候选进展",
        "project_slug": "demo-proj",
        "match_by": ["title"],
        "allowed_operations": ["describe", "read", "create", "update", "sync"],
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "maturity", "type": "enum", "options": ["candidate", "implemented", "risk"], "required": True},
            {"id": "summary", "type": "text"},
            {"id": "next_step", "type": "text"},
            {"id": "owner", "type": "text"},
        ],
    })


def _plain_dataset(store: DatasetStore, ds_id: str = "plain_demo") -> None:
    store.create_dataset({
        "id": ds_id,
        "label": "普通清单",
        "project_slug": "demo-proj",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "note", "type": "text"},
        ],
    })


class _Events:
    def __init__(self):
        self.items = []

    def publish(self, event_type, payload):
        self.items.append((event_type, payload))


def test_b1_sync_exact_match_receipts_operation_http_mcp_and_events(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env)
    store = DatasetStore(env.builder.datasets_dir)
    _sync_dataset(store)
    bus = _Events()
    env.db.event_bus = bus

    # Direct store: 0 matches creates, same request replays, conflicting request rejects.
    first = store.sync(
        "sync_demo",
        {"title": "同步匹配", "maturity": "candidate", "summary": "初稿"},
        match_by=["title"], principal_id="agent:sync", request_id="sync-1",
    )
    assert first["action"] == "created" and first["created"] is True and first["updated"] is False
    assert first["matches"] == 0
    replay = store.sync(
        "sync_demo",
        {"title": "同步匹配", "maturity": "candidate", "summary": "初稿"},
        match_by=["title"], principal_id="agent:sync", request_id="sync-1",
    )
    assert replay["id"] == first["id"] and replay["action"] == "created"
    with pytest.raises(DatasetError) as exc:
        store.sync(
            "sync_demo",
            {"title": "同步匹配", "maturity": "risk", "summary": "改了"},
            match_by=["title"], principal_id="agent:sync", request_id="sync-1",
        )
    assert exc.value.reason == "idempotency_conflict" and exc.value.status == 409
    assert len(store.read("sync_demo")["data"]["records"]) == 1

    # OperationService: 1 match updates with CAS, unchanged is a no-op, events only on real writes.
    ops = OperationService(env.db, env.pages)
    updated = ops.execute(
        "dataset.sync_demo",
        {
            "operation": "sync", "match_by": ["title"],
            "data": {"title": "同步匹配", "maturity": "implemented", "summary": "已实现"},
            "request_id": "sync-2", "expected_revision": 1,
        },
        env.principals["write"],
    )
    assert updated["ok"] is True and updated["action"] == "updated" and updated["updated"] is True
    assert updated["matches"] == 1 and updated["revision"] == 2
    assert set(updated["changed_fields"]) == {"maturity", "summary"}
    unchanged = ops.execute(
        "dataset.sync_demo",
        {
            "operation": "sync", "match_by": ["title"],
            "data": {"title": "同步匹配", "maturity": "implemented", "summary": "已实现"},
            "request_id": "sync-3",
        },
        env.principals["write"],
    )
    assert unchanged["ok"] is True and unchanged["action"] == "unchanged"
    assert unchanged["revision"] == 2 and unchanged["changed_fields"] == []
    stale = ops.execute(
        "dataset.sync_demo",
        {
            "operation": "sync", "match_by": ["title"],
            "data": {"title": "同步匹配", "maturity": "risk"},
            "request_id": "sync-4", "expected_revision": 1,
        },
        env.principals["write"],
    )
    assert stale["ok"] is False and stale["status"] == 409 and stale["reason"] == "revision_conflict"
    # HTTP adapter forwards match_by into the same operation.
    async def http_call():
        async with env.app.router.lifespan_context(env.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                headers = {"Authorization": f"Bearer {env.tokens['write']}"}
                resp = await client.post(
                    "/api/v1/data/dataset.sync_demo/operations",
                    headers=headers,
                    json={
                        "operation": "sync", "match_by": ["title"],
                        "data": {"title": "同步匹配", "maturity": "risk", "summary": "HTTP 同步"},
                        "request_id": "sync-http",
                    },
                )
                assert resp.status_code == 200
                return resp.json()
    http_res = asyncio.run(http_call())
    assert http_res["ok"] is True and http_res["action"] == "updated"
    assert http_res["revision"] == 3
    # MCP tool forwards match_by too.
    token = auth_principal_var.set(env.principals["write"])
    try:
        mcp_res = _unwrap_mcp(asyncio.run(env.mcp.call_tool(
            "loomind_data",
            {
                "resource_id": "dataset.sync_demo", "operation": "sync",
                "match_by": ["title"],
                "data": {"title": "同步匹配", "maturity": "implemented"},
                "request_id": "sync-mcp",
            },
        )))
    finally:
        auth_principal_var.reset(token)
    assert mcp_res["ok"] is True and mcp_res["action"] == "updated"
    assert mcp_res["revision"] == 4
    # Dataset changed events are only published for non-replayed writes.
    assert len(bus.items) == 3
    assert all(e[0] == "dataset_changed" and e[1]["operation"] == "sync" for e in bus.items)
    assert len(bus.items) == len({(e[1]["id"], e[1]["revision"]) for e in bus.items})

    # Ambiguous match stops before writing and reports candidates.
    dup = store.create_dataset({
        "id": "dup_demo", "label": "重复", "match_by": ["title"],
        "allowed_operations": ["describe", "read", "create", "sync"],
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "maturity", "type": "text"},
        ],
    })
    assert dup["id"] == "dataset.dup_demo"
    store.create("dup_demo", {"title": "重复项", "maturity": "candidate"}, principal_id="seed", request_id="dup-1")
    store.create("dup_demo", {"title": "重复项", "maturity": "risk"}, principal_id="seed", request_id="dup-2")
    before = store.read("dup_demo")["data"]["records"]
    ambiguous = ops.execute(
        "dataset.dup_demo",
        {
            "operation": "sync", "match_by": ["title"],
            "data": {"title": "重复项", "maturity": "implemented"},
            "request_id": "dup-sync",
        },
        env.principals["write"],
    )
    assert ambiguous["ok"] is False and ambiguous["status"] == 409
    assert ambiguous["reason"] == "ambiguous_match" and ambiguous["match_count"] == 2
    assert len(ambiguous["matches"]) == 2
    assert store.read("dup_demo")["data"]["records"] == before


def test_b2_record_table_card_opt_in_and_readonly_isolation(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env)
    store = DatasetStore(env.builder.datasets_dir)
    _sync_dataset(store)
    _plain_dataset(store)
    writer = env.principals["write"]

    spec = {
        "id": "project-board",
        "label": "项目看板",
        "purpose": "查看候选与进展",
        "project_slug": "demo-proj",
        "views": [
            {
                "id": "cards", "type": "RecordTable", "heading": "成熟度卡片",
                "source": "dataset.sync_demo",
                "display": "cards",
                "card": {
                    "title": "title", "tags": ["maturity"], "subtitle": "summary",
                    "meta": "updated_at", "footer": "next_step", "columns": 2,
                },
                "actions": ["update"],
            },
            {
                "id": "readonly", "type": "RecordTable", "heading": "只读清单",
                "source": "dataset.plain_demo",
                "columns": ["title", "note"],
                "actions": ["create", "update", "delete"],
                "readonly": True,
            },
            {
                "id": "plain", "type": "RecordTable", "heading": "普通表",
                "source": "dataset.plain_demo",
                "columns": ["title", "note"],
                "actions": ["create", "update", "delete"],
            },
        ],
    }
    preview = env.builder.preview(spec, writer)
    assert preview["ok"] is True
    published = env.builder.publish(preview["plan_id"], "board-publish-1", writer)
    assert published["ok"] is True

    app_doc = json.loads((env.builder.pages_dir / "project-board" / "app.json").read_text(encoding="utf-8"))
    views = {v["id"]: v for v in app_doc["views"]}
    cards = views["cards"]
    assert cards["display"] == "cards"
    assert cards["card"]["title"] == "title"
    assert cards["card"]["tags"] == ["maturity"]
    assert cards["card"]["columns"] == 2
    assert cards["actions"] == ["update"]
    assert "card" not in views["plain"] and "display" not in views["plain"]
    assert views["readonly"]["actions"] == []
    assert views["readonly"]["readonly"] is True
    page_doc = json.loads((env.builder.pages_dir / "project-board" / "page.json").read_text(encoding="utf-8"))
    props_by_id = {c["id"]: c["props"] for c in page_doc["components"]}
    assert props_by_id["cards"]["display"] == "cards"
    assert props_by_id["cards"]["card"]["tags"] == ["maturity"]
    assert props_by_id["plain"].get("display") is None and "card" not in props_by_id["plain"]
    assert props_by_id["readonly"]["actions"] == [] and props_by_id["readonly"]["readonly"] is True

    # Unknown card fields and invalid display are rejected during preview.
    bad_spec = json.loads(json.dumps(spec))
    bad_spec["id"] = "bad-card"
    bad_spec["views"][0]["card"]["title"] = "missing_field"
    with pytest.raises(BuilderError) as exc:
        env.builder.preview(bad_spec, writer)
    assert exc.value.reason in {"unknown_field", "validation_failed"}
    bad_display = json.loads(json.dumps(spec))
    bad_display["id"] = "bad-display"
    bad_display["views"][0]["display"] = "grid"
    with pytest.raises(BuilderError) as exc:
        env.builder.preview(bad_display, writer)
    assert exc.value.reason == "validation_failed"

    # Preview patch can opt the plain table into cards and back again.
    from loomind_bench.core import page_editor
    rev = page_editor.revision(env.builder.pages_dir, "project-board")
    patch_preview = env.builder.preview_patch(
        "project-board", rev,
        [{"action": "update", "target": "plain", "patch": {
            "display": "cards", "card": {"title": "title", "meta": "updated_at"},
            "readonly": True,
        }}],
        writer,
    )
    patched = env.builder.publish(patch_preview["plan_id"], "board-patch-1", writer)
    assert patched["ok"] is True
    app_doc2 = json.loads((env.builder.pages_dir / "project-board" / "app.json").read_text(encoding="utf-8"))
    plain2 = next(v for v in app_doc2["views"] if v["id"] == "plain")
    assert plain2["display"] == "cards" and plain2["card"]["title"] == "title"
    assert plain2["actions"] == [] and plain2["readonly"] is True


def test_b_combined_agent_candidate_human_review_retry(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env)
    store = DatasetStore(env.builder.datasets_dir)
    _sync_dataset(store)
    ops = OperationService(env.db, env.pages)
    writer = env.principals["write"]
    spec = {
        "id": "candidate-board", "label": "候选进展", "project_slug": "demo-proj",
        "views": [{
            "id": "cards", "type": "RecordTable", "heading": "候选卡片",
            "source": "dataset.sync_demo", "display": "cards",
            "card": {"title": "title", "tags": ["maturity"], "subtitle": "summary", "footer": "next_step"},
            "actions": ["update"],
        }],
    }
    preview = env.builder.preview(spec, writer)
    published = env.builder.publish(preview["plan_id"], "candidate-app-1", writer)
    assert published["ok"] is True
    app_bytes_before = (env.builder.pages_dir / "candidate-board" / "app.json").read_bytes()
    retry_publish = env.builder.publish(preview["plan_id"], "candidate-app-1", writer)
    assert retry_publish["ok"] is True
    assert (env.builder.pages_dir / "candidate-board" / "app.json").read_bytes() == app_bytes_before

    definition = {
        "version": 1, "project_slug": "demo-proj",
        "purpose": "候选成熟度跟踪",
        "areas": [{
            "id": "candidates", "label": "候选进展", "purpose": "同步与评审候选进展",
            "app": "candidate-board", "view": "cards",
            "resource": "dataset.sync_demo", "match_by": ["title", "maturity"],
            "sync": {"create": True, "update": True, "delete": True},
        }],
        "sync_rules": {"default": "explicit", "conflict": "server_wins"},
    }
    saved = ops.execute("projects", {
        "operation": "organization_update", "slug": "demo-proj",
        "expected_revision": 1, "request_id": "org-candidate", "data": {"organization": definition},
    }, env.principals["human"])
    assert saved["ok"] is True

    # Agent creates candidate via sync (OperationService / MCP semantics).
    created = ops.execute("dataset.sync_demo", {
        "operation": "sync", "match_by": ["title"],
        "data": {"title": "新候选能力", "maturity": "candidate", "summary": "Agent 初稿"},
        "request_id": "candidate-sync-1",
    }, env.principals["write"])
    assert created["ok"] is True and created["action"] == "created"
    rec_id = created["id"]

    # Human fixes maturity through the same registered operation.
    fixed = ops.execute("dataset.sync_demo", {
        "operation": "update", "id": rec_id, "expected_revision": 1,
        "data": {"maturity": "implemented"},
        "request_id": "human-review-1",
    }, env.principals["human"])
    assert fixed["ok"] is True and fixed["revision"] == 2

    # Agent retries the same request_id after network uncertainty: no duplicate, no regression.
    replay = ops.execute("dataset.sync_demo", {
        "operation": "sync", "match_by": ["title"],
        "data": {"title": "新候选能力", "maturity": "candidate", "summary": "Agent 初稿"},
        "request_id": "candidate-sync-1",
    }, env.principals["write"])
    assert replay["ok"] is True and replay["id"] == rec_id
    read_back = ops.execute("dataset.sync_demo", {
        "operation": "read", "data": {"filter": {"maturity": "implemented"}},
    }, env.principals["read"])
    assert read_back["ok"] is True and len(read_back["data"]["records"]) == 1
    assert read_back["data"]["records"][0]["id"] == rec_id
    assert read_back["data"]["records"][0]["fields"]["maturity"] == "implemented"
    # Only one record exists after retry.
    all_rows = store.read("sync_demo")["data"]["records"]
    assert len(all_rows) == 1

    # Project discovery exposes the published area for the scoped project reader.
    # Use builder directly with a project-scoped principal to avoid depending on agent config internals.
    scoped = Principal(
        "agent:cand-reader", "agent", frozenset({"read"}),
        frozenset({"project:demo-proj", "dataset.sync_demo"}), "bearer",
    )
    discovered = env.builder.discover(scoped, view="project", project_slug="demo-proj")
    assert discovered["ok"] is True
    assert [a["id"] for a in discovered["visible_areas"]] == ["candidates"]
    assert discovered["visible_areas"][0]["app"] == "candidate-board"
    # Card tag field (maturity) is present in schema used by filtering.
    schema = store.describe("sync_demo")
    maturity = next(f for f in schema["fields"] if f["id"] == "maturity")
    assert maturity["options"] == ["candidate", "implemented", "risk"]


def test_v2_publish_then_failed_rule_write_recovers_without_duplicates(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env)
    store = DatasetStore(env.builder.datasets_dir)
    _sync_dataset(store)
    ops = OperationService(env.db, env.pages)
    writer = env.principals["write"]
    spec = {
        "id": "recover-board", "label": "恢复验证", "project_slug": "demo-proj",
        "views": [{
            "id": "cards", "type": "RecordTable", "heading": "候选卡片",
            "source": "dataset.sync_demo", "display": "cards",
            "card": {"title": "title", "tags": ["maturity"], "subtitle": "summary", "footer": "next_step"},
            "actions": ["update"],
        }],
    }
    preview = env.builder.preview(spec, writer)
    published = env.builder.publish(preview["plan_id"], "app-recover-1", writer)
    assert published["ok"] is True
    app_path = env.builder.pages_dir / "recover-board" / "app.json"
    assert app_path.exists()
    app_bytes = app_path.read_bytes()

    definition = {
        "version": 1,
        "purpose": "恢复后唯一应用与规则",
        "areas": [{
            "id": "candidates", "label": "候选进展", "purpose": "同步与评审候选进展",
            "app": "recover-board", "view": "cards",
            "resource": "dataset.sync_demo", "match_by": ["title", "maturity"],
            "sync": {"create": True, "update": True, "delete": True},
        }],
        "sync_rules": {"default": "explicit", "conflict": "server_wins"},
    }
    # Simulate the rule write failing after the app was published (stale expected revision).
    failed = ops.execute("projects", {
        "operation": "organization_update", "slug": "demo-proj",
        "expected_revision": 99, "request_id": "org-recover-1", "data": {"organization": definition},
    }, env.principals["human"])
    assert failed["ok"] is False and failed["reason"] == "revision_conflict"
    missing = env.builder.discover(env.principals["human"], view="project", project_slug="demo-proj")
    assert missing["ok"] is True and missing["status"] == "organization_missing"

    # Re-read current state and retry; publish retry with the same request ID must not duplicate the app.
    retry_publish = env.builder.publish(preview["plan_id"], "app-recover-1", writer)
    assert retry_publish["ok"] is True
    assert app_path.read_bytes() == app_bytes
    assert len([p for p in env.builder.pages_dir.iterdir() if (p / "app.json").exists()
                and json.loads((p / "app.json").read_text()).get("project_slug") == "demo-proj"]) == 1
    saved = ops.execute("projects", {
        "operation": "organization_update", "slug": "demo-proj",
        "expected_revision": 1, "request_id": "org-recover-1", "data": {"organization": definition},
    }, env.principals["human"])
    assert saved["ok"] is True and saved["organization_revision"] == 1
    organization = saved["data"]["extra"]["organization"]
    assert len(organization["areas"]) == 1
    assert organization["areas"][0]["app"] == "recover-board"
    assert organization["areas"][0]["view"] == "cards"
    scoped = Principal(
        "agent:recover-reader", "agent", frozenset({"read"}),
        frozenset({"project:demo-proj", "dataset.sync_demo"}), "bearer",
    )
    discovered = env.builder.discover(scoped, view="project", project_slug="demo-proj")
    assert discovered["ok"] is True
    assert len(discovered["visible_areas"]) == 1
    assert discovered["visible_areas"][0]["app"] == "recover-board"
    assert discovered["organization"]["revision"] == 1
