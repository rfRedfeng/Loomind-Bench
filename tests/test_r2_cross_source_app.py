"""R2c acceptance tests: cross-source daily work page, Overview ViewRef, contract checks, and idempotency."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.builder import BuilderError, BuilderService
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_store import PageStore
from tests.r2_fixtures import FROZEN_DATE, FROZEN_NOW_ISO, FROZEN_NOW_TS, build_workspace_alpha

DAILY_WORK_SPEC = {
    "id": "daily-work",
    "label": "每日工作",
    "purpose": "列出还没完成的任务并显示今天用了多少 Token",
    "views": [
        {
            "id": "open-tasks",
            "type": "TaskList",
            "heading": "待完成任务",
            "source": "dataset.daily_tasks",
            "default_filter": {"completed": False},
            "actions": ["create", "update", "delete"],
        },
        {
            "id": "today-tokens",
            "type": "Metric",
            "heading": "今日 Token",
            "source": "usage:projection:today_tokens",
            "actions": ["read"],
        },
    ],
    "pin_to_overview": ["today-tokens"],
}


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def test_c1_c2_daily_work_page_live_sync_and_overview_pin(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    # 1. Preview shows reused sources, permissions, and overview_diff with zero side effects
    preview = env.builder.preview(DAILY_WORK_SPEC, writer)
    assert preview["ok"] is True
    assert preview["datasets_to_create"] == []
    assert set(preview["datasets_reused"]) == {"dataset.daily_tasks", "usage:projection:today_tokens"}
    assert preview["overview_diff"] == ["pin_to_overview:today-tokens->ref_daily_work_today_tokens"]
    assert not (env.pages.pages_dir / "daily-work").exists()

    # 2. Publish with idempotency + verify zero duplicate ViewRef on retry
    pub1 = env.builder.publish(preview["plan_id"], "r2c-pub-1", writer)
    pub2 = env.builder.publish(preview["plan_id"], "r2c-pub-1", writer)
    assert pub1 == pub2
    assert pub1["app_id"] == "daily-work"
    assert set(pub1["affected_pages"]) == {"daily-work", "overview"}

    ov_page = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    ov_refs = [c for c in ov_page["components"] if c.get("type") == "ViewRef"]
    assert len([c for c in ov_refs if (c.get("props") or {}).get("targetApp") == "daily-work"]) == 1

    patch_preview = env.builder.preview_patch("daily-work", pub1["config_revision"],
                                      [{"action": "move", "target": "today-tokens", "position": "first"}], writer)
    assert patch_preview["metric_summaries"][0]["unit"] == "tokens"
    assert patch_preview["metric_summaries"][0]["time_window"] == "today"

    # 3. Verify compiled page props: defaultFilter + projection Metric
    dw_page = json.loads((env.pages.pages_dir / "daily-work" / "page.json").read_text(encoding="utf-8"))
    task_comp = next(c for c in dw_page["components"] if c["id"] == "open-tasks")
    metric_comp = next(c for c in dw_page["components"] if c["id"] == "today-tokens")
    assert task_comp["props"]["defaultFilter"] == {"completed": False}
    assert metric_comp["props"]["source"] == "usage"
    assert metric_comp["props"]["projection"] == "today_tokens"

    # 4. Initial state: 2 incomplete tasks (3 total in source), today_tokens = 1200 (not 2000 or 0.12)
    ops = OperationService(env.db, env.pages)
    open_rows = ops.execute("dataset.daily_tasks", {"operation": "read", "data": {"filter": {"completed": False}}}, reader)
    all_rows = ops.execute("dataset.daily_tasks", {"operation": "read"}, reader)
    assert len(open_rows["data"]["records"]) == 2
    assert len(all_rows["data"]["records"]) == 3

    vref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert vref["metric"]["value"] == 1200
    assert vref["metric"]["unit"] == "tokens"
    assert vref["metric"]["time_window"] == "today"
    assert vref["metric"]["date"] == FROZEN_DATE

    # 5. Toggle 1 task completed -> 1 incomplete left, original dataset still has 3 records
    first_open = open_rows["data"]["records"][0]
    upd = ops.execute(
        "dataset.daily_tasks",
        {
            "operation": "update",
            "id": first_open["id"],
            "expected_revision": first_open["revision"],
            "request_id": "tick-1",
            "data": {"completed": True},
        },
        writer,
    )
    assert upd["ok"] is True
    open_after = ops.execute("dataset.daily_tasks", {"operation": "read", "data": {"filter": {"completed": False}}}, reader)
    all_after = ops.execute("dataset.daily_tasks", {"operation": "read"}, reader)
    assert len(open_after["data"]["records"]) == 1
    assert len(all_after["data"]["records"]) == 3

    # 6. Update usage snapshot today=1500 (total=2300) -> page & Overview ViewRef both reflect 1500
    env.db.ingest_plugin(
        env.cfg.usage_plugin_id,
        {
            "generated": FROZEN_NOW_ISO,
            "timezone": "Asia/Shanghai",
            "pc_status": "ok",
            "totals": {"tokens": 2300, "cost": 0.23},
            "days": {"2026-12-14": {"total": 800}, FROZEN_DATE: {"total": 1500}},
            "day_cost": {"2026-12-14": 0.08, FROZEN_DATE: 0.15},
        },
        status="ok",
        now_ts=FROZEN_NOW_TS + 60,
        report_id="usage-ok-updated-1500",
        collected_at=FROZEN_NOW_ISO,
        data_at=FROZEN_NOW_ISO,
    )
    vref2 = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS + 60)
    assert vref2["metric"]["value"] == 1500

    # 7. Unpin from overview does NOT delete source view on daily-work
    unpin_plan = env.builder.preview_patch(
        "daily-work",
        pub1["config_revision"],
        [{"action": "unpin_from_overview", "target": "today-tokens"}],
        writer,
    )
    env.builder.publish(unpin_plan["plan_id"], "r2c-unpin-1", writer)
    ov_after = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    assert all((c.get("props") or {}).get("targetApp") != "daily-work" for c in ov_after["components"])
    assert env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS + 60)["metric"]["value"] == 1500

    # 8. Restart (new DB + PageStore + BuilderService) works with semantic_search disabled / no model
    db2 = LoomindDB(env.cfg.db_path, env.cfg)
    pages2 = PageStore(db2, env.pages.pages_dir)
    builder2 = BuilderService(db2, pages2, datasets_dir=env.root / "datasets")
    with patch("loomind_bench.semantic.index.SemanticIndex.search", side_effect=AssertionError("no model allowed")):
        assert builder2.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS + 60)["metric"]["value"] == 1500


def test_c1_publish_rejects_revoked_grant_or_changed_contract_atomically(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]

    # Case A: revoke usage read before publish -> 403, nothing created, overview untouched
    plan_a = env.builder.preview(DAILY_WORK_SPEC, writer)
    revoked_writer = replace(writer, resource_grants=frozenset({"dataset.daily_tasks", "page:overview"}))
    with pytest.raises(BuilderError) as exc_a:
        env.builder.publish(plan_a["plan_id"], "r2c-revoked", revoked_writer)
    assert exc_a.value.status == 403
    assert not (env.pages.pages_dir / "daily-work").exists()
    assert not (env.pages.pages_dir / "overview" / "page.json").exists()

    # Case B: disable usage module after preview -> 409 contract conflict, nothing created
    plan_b = env.builder.preview(DAILY_WORK_SPEC, writer)
    env.cfg.modules["usage"] = False
    with pytest.raises(BuilderError) as exc_b:
        env.builder.publish(plan_b["plan_id"], "r2c-contract-usage", writer)
    assert exc_b.value.status == 409
    assert not (env.pages.pages_dir / "daily-work").exists()

    # Case C: mutate dataset schema after preview -> 409 contract conflict
    env.cfg.modules["usage"] = True
    plan_c = env.builder.preview(DAILY_WORK_SPEC, writer)
    DatasetStore(env.root / "datasets").evolve_schema(
        "daily_tasks",
        [{"op": "add_field", "field": {"id": "priority", "type": "text", "default": "normal"}}],
    )
    with pytest.raises(BuilderError) as exc_c:
        env.builder.publish(plan_c["plan_id"], "r2c-contract-ds", writer)
    assert exc_c.value.status == 409
    assert not (env.pages.pages_dir / "daily-work").exists()


def test_c2_http_mcp_readonly_and_agent_disconnected_execution(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")

    async def exercise():
        headers_w = {"Authorization": f"Bearer {env.tokens['write']}"}
        headers_ro = {"Authorization": f"Bearer {env.tokens['agent_ro']}"}

        # Publish via MCP loomind_app
        tok = auth_principal_var.set(env.principals["write"])
        try:
            prev = _unwrap_mcp(await env.mcp.call_tool("loomind_app", {"action": "preview", "spec": DAILY_WORK_SPEC}))
            assert prev["ok"] is True
            pub = _unwrap_mcp(await env.mcp.call_tool("loomind_app", {"action": "publish", "plan_id": prev["plan_id"], "request_id": "mcp-r2c-1"}))
            assert pub["ok"] is True
        finally:
            auth_principal_var.reset(tok)

        # Read-only principal can read view-ref & datasets, but cannot mutate tasks
        with patch("loomind_bench.core.business_ops.observability.time.time", return_value=FROZEN_NOW_TS):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                vref = await client.get("/api/v1/builder/view-ref", params={"app_id": "daily-work", "view_id": "today-tokens"}, headers=headers_ro)
                assert vref.status_code == 200
                assert vref.json()["metric"]["value"] == 1200

                usage_http = await client.get("/api/v1/data/usage", headers=headers_ro)
                assert usage_http.status_code == 200
                assert usage_http.json()["data"]["projections"]["today_tokens"]["unit"] == "tokens"

                ro_write = await client.post(
                    "/api/v1/data/dataset.daily_tasks/operations",
                    headers=headers_ro,
                    json={"operation": "update", "id": "rec-0002", "expected_revision": 1, "request_id": "ro-1", "data": {"completed": True}},
                )
                assert ro_write.status_code == 403

                # Human/service write works independently without Agent
                human_write = await client.post(
                    "/api/v1/data/dataset.daily_tasks/operations",
                    headers=headers_w,
                    json={"operation": "update", "id": "rec-0002", "expected_revision": 1, "request_id": "hw-1", "data": {"completed": True}},
                )
                assert human_write.status_code == 200

    asyncio.run(exercise())
