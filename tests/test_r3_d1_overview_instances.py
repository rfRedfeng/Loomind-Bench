"""R3 D1 tests: semantic overview instances, migration, isolation, atomic source+overview updates."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.builder import BuilderError, BuilderService
from loomind_bench.core.identity import Principal
from loomind_bench.core import page_txn
from loomind_bench.core.page_store import PageStore
from loomind_bench.core.providers import default_provider_registry
from loomind_bench.sdk import Client
from tests.r3_fixtures import build_r3_workspace_alpha
from tests.test_r3_a2_provider_flow import AcmeProvider


def _setup(tmp_path: Path):
    provider = AcmeProvider()
    registry = default_provider_registry([provider])
    env = build_r3_workspace_alpha(tmp_path, provider_registry=registry, publish_legacy_r2=False)
    writer = env.principals["write"]
    spec1 = {
        "id": "card-app", "label": "卡片源", "route": "/card-app", "purpose": "提供构建指标视图",
        "views": [
            {"id": "builds", "type": "Metric", "heading": "构建数",
             "capability_id": "acme.telemetry:projection:daily_builds",
             "params": {"env": "prod"}, "actions": ["read"]},
        ],
        "pin_to_overview": ["builds"],
    }
    p1 = env.builder.preview(spec1, writer)
    pub1 = env.builder.publish(p1["plan_id"], "d1-setup-card-app", writer)
    spec2 = {
        "id": "second-app", "label": "第二来源", "route": "/second-app", "purpose": "第二个指标视图",
        "views": [
            {"id": "other", "type": "Metric", "heading": "第二指标",
             "capability_id": "acme.telemetry:projection:daily_builds",
             "params": {"env": "staging"}, "actions": ["read"]},
        ],
        "pin_to_overview": ["other"],
    }
    p2 = env.builder.preview(spec2, writer)
    pub2 = env.builder.publish(p2["plan_id"], "d1-setup-second-app", writer)
    reader = Principal("agent:d1-reader", "agent", frozenset({"read"}), frozenset({"telemetry.acme"}), "bearer")
    return env, provider, writer, reader, pub1, pub2


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _instance_by_id(summary: Dict[str, Any], iid: str) -> Dict[str, Any]:
    return next(i for i in summary["instances"] if i["id"] == iid)


def _overview_box(env, iid: str) -> Dict[str, Any]:
    page, _binding, layout = env.builder._load_page_state("overview")
    for region in layout["desktop"]:
        if region.get("mode") == "grid":
            for item in region.get("items") or []:
                if item.get("id") == iid:
                    return item
    raise AssertionError(iid)


def test_d1_overview_instances_add_update_reorder_remove_and_params(tmp_path: Path):
    env, provider, writer, reader, _pub1, _pub2 = _setup(tmp_path)
    builder = env.builder

    summary = builder.overview_summary(writer)
    assert summary["revision"]
    assert summary["instances"] == []
    assert len(summary["legacy_cards"]) == 2
    legacy_ids = {c["id"] for c in summary["legacy_components"]}
    assert "summary" in legacy_ids and "focus" in legacy_ids
    cards = {(c["app_id"], c["view_id"]): c for c in summary["available_cards"]}
    assert ("card-app", "builds") in cards and ("second-app", "other") in cards
    assert cards[("card-app", "builds")]["unit"] == "builds"
    assert cards[("card-app", "builds")]["time_window"] == "today"
    rev0 = summary["revision"]

    # Add two instances of the same definition with independent params and widths.
    preview = builder.preview_overview([
        {"action": "add", "target_app": "card-app", "target_view": "builds", "heading": "卡片A",
         "params": {"env": "prod"}, "width": "half"},
        {"action": "add", "target_app": "card-app", "target_view": "builds", "heading": "卡片B",
         "params": {"env": "prod"}, "width": "full", "instance_id": "card-b"},
    ], writer, expected_revision=rev0)
    assert preview["ok"] is True and preview["mode"] == "overview"
    assert preview["affected_pages"] == ["overview"]
    assert preview["overview_diff"] == ["add_instance:inst-1->card-app.builds", "add_instance:card-b->card-app.builds"]
    assert len(preview["reused_capabilities"]) == 2
    assert all(c["unit"] == "builds" and c["time_window"] == "today" for c in preview["reused_capabilities"])
    assert builder.overview_summary(writer)["instances"] == []  # preview has no side effects
    pub = builder.publish(preview["plan_id"], "d1-add-1", writer)
    assert pub["ok"] is True and pub["mode"] == "overview"
    assert pub["affected_pages"] == ["overview"] and pub["overview_revision"]

    summary1 = builder.overview_summary(writer)
    assert [i["id"] for i in summary1["instances"]] == ["inst-1", "card-b"]
    inst1 = _instance_by_id(summary1, "inst-1")
    assert inst1["width"] == "half" and inst1["params"] == {"env": "prod"} and inst1["heading"] == "卡片A"
    assert _instance_by_id(summary1, "card-b")["width"] == "full"
    box1 = _overview_box(env, "inst-1")
    boxb = _overview_box(env, "card-b")
    assert box1["w"] == 6 and box1["h"] == 2 and boxb["w"] == 12
    assert (box1["x"], box1["y"], boxb["x"], boxb["y"]) == (0, 0, 0, 2)  # full card wraps to next row
    page_doc = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    comp_b = next(c for c in page_doc["components"] if c["id"] == "card-b")
    assert comp_b["type"] == "ViewRef" and comp_b["props"]["managedInstance"] is True
    assert comp_b["props"]["params"] == {"env": "prod"}
    # Legacy fixed components are untouched.
    after_fixed = {c["id"] for c in summary1["legacy_components"]}
    assert legacy_ids <= after_fixed

    # Same definition, two instances: params override isolates reads.
    v_a = builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "prod"})
    v_staging = builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "staging"})
    assert v_a["metric"]["value"] == 14 and v_staging["metric"]["value"] == 6
    assert v_a["params"] == {"env": "prod"} and v_staging["params"] == {"env": "staging"}

    # Update one instance params/width; sibling stays untouched.
    summary2 = builder.overview_summary(writer)
    upd = builder.preview_overview([
        {"action": "update", "instance_id": "inst-1", "heading": "卡片A改", "params": {"env": "staging"}, "width": "third"},
    ], writer, expected_revision=summary2["revision"])
    assert upd["overview_diff"] == ["update_instance:inst-1"]
    builder.publish(upd["plan_id"], "d1-update-1", writer)
    summary3 = builder.overview_summary(writer)
    assert _instance_by_id(summary3, "inst-1")["params"] == {"env": "staging"}
    assert _instance_by_id(summary3, "inst-1")["width"] == "third"
    assert _instance_by_id(summary3, "card-b")["params"] == {"env": "prod"}
    assert _instance_by_id(summary3, "card-b")["width"] == "full"
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override=_instance_by_id(summary3, "inst-1")["params"])["metric"]["value"] == 6
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override=_instance_by_id(summary3, "card-b")["params"])["metric"]["value"] == 14
    # Source app view default params untouched.
    app_doc = json.loads((env.pages.pages_dir / "card-app" / "app.json").read_text(encoding="utf-8"))
    assert app_doc["views"][0]["params"] == {"env": "prod"}

    # Reorder semantically; layout boxes are recomputed deterministically.
    reord = builder.preview_overview([
        {"action": "reorder", "order": ["card-b", "inst-1"]},
    ], writer, expected_revision=summary3["revision"])
    builder.publish(reord["plan_id"], "d1-reorder", writer)
    summary4 = builder.overview_summary(writer)
    assert [i["id"] for i in summary4["instances"]] == ["card-b", "inst-1"]
    box_b = _overview_box(env, "card-b")
    box_1 = _overview_box(env, "inst-1")
    assert box_b["y"] == 0 and box_1["y"] == box_b["h"]

    # Remove only removes the overview instance; source view and data remain.
    rm = builder.preview_overview([
        {"action": "remove", "instance_id": "inst-1"},
    ], writer, expected_revision=summary4["revision"])
    assert rm["overview_diff"] == ["remove_instance:inst-1"]
    builder.publish(rm["plan_id"], "d1-remove", writer)
    summary5 = builder.overview_summary(writer)
    assert [i["id"] for i in summary5["instances"]] == ["card-b"]
    page_after = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    assert all(c["id"] != "inst-1" for c in page_after["components"])
    assert (env.pages.pages_dir / "card-app" / "app.json").is_file()
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "prod"})["metric"]["value"] == 14

    # Validation errors: bad width, duplicate id, unknown instance, wrong grants.
    with pytest.raises(BuilderError) as bad_width:
        builder.preview_overview([{"action": "update", "instance_id": "card-b", "width": "giant"}], writer, expected_revision=summary5["revision"])
    assert bad_width.value.reason == "invalid_width" and bad_width.value.status == 422
    with pytest.raises(BuilderError) as dup_id:
        builder.preview_overview([{"action": "add", "target_app": "card-app", "target_view": "builds", "instance_id": "card-b"}], writer, expected_revision=summary5["revision"])
    assert dup_id.value.reason == "instance_exists" and dup_id.value.status == 422
    with pytest.raises(BuilderError) as missing:
        builder.preview_overview([{"action": "remove", "instance_id": "ghost"}], writer, expected_revision=summary5["revision"])
    assert missing.value.reason == "unknown_instance" and missing.value.status == 404
    read_only = Principal("agent:d1-ro", "agent", frozenset({"read"}), frozenset({"telemetry.acme", "page:overview"}), "bearer")
    with pytest.raises(BuilderError) as no_write:
        builder.preview_overview([{"action": "remove", "instance_id": "card-b"}], read_only, expected_revision=summary5["revision"])
    assert no_write.value.status == 403
    limited_writer = Principal("agent:d1-limited", "agent", frozenset({"read", "write"}), frozenset({"page:overview"}), "bearer")
    with pytest.raises(BuilderError) as no_source:
        builder.preview_overview([{"action": "add", "target_app": "card-app", "target_view": "builds"}], limited_writer, expected_revision=summary5["revision"])
    assert no_source.value.status == 403
    limited_summary = builder.overview_summary(limited_writer)
    assert limited_summary["available_cards"] == []


def test_d1_migration_preserves_legacy_fixed_components_and_preferences(tmp_path: Path):
    env, provider, writer, reader, _pub1, _pub2 = _setup(tmp_path)
    builder = env.builder
    summary0 = builder.overview_summary(writer)
    legacy_cards = {c["id"]: c for c in summary0["legacy_cards"]}
    assert len(legacy_cards) == 2
    migrated_id = sorted(legacy_cards)[0]
    other_legacy = next(cid for cid in legacy_cards if cid != migrated_id)
    fixed_before = {c["id"]: c for c in summary0["legacy_components"]}
    legacy_page, legacy_binding, legacy_layout = builder._load_page_state("overview")
    # Mark the target legacy card hidden and keep its existing width box; fixed boxes stay as-is.
    for region in legacy_layout["desktop"]:
        if region.get("mode") == "grid":
            for item in region.get("items") or []:
                if item.get("id") == migrated_id:
                    item["hidden"] = True
    page_txn.commit_state(env.pages.pages_dir, "overview", {
        "page.json": legacy_page, "binding.json": legacy_binding, "layout.json": legacy_layout,
    })
    before_fixed_boxes = {}
    _p, _b, layout_after_hidden = builder._load_page_state("overview")
    for region in layout_after_hidden["desktop"]:
        if region.get("mode") == "grid":
            for item in region.get("items") or []:
                if item.get("id") in fixed_before:
                    before_fixed_boxes[item["id"]] = dict(item)
    summary_before = builder.overview_summary(writer)

    # Migrate one block first, explicitly via preview/publish.
    prev = builder.preview_overview([
        {"action": "migrate_legacy", "component_id": migrated_id},
    ], writer, expected_revision=summary_before["revision"])
    assert prev["overview_diff"] == [f"migrate_legacy:{migrated_id}"]
    assert builder.overview_summary(writer)["instances"] == []  # no silent overwrite before publish
    builder.publish(prev["plan_id"], "d1-migrate-one", writer)
    summary1 = builder.overview_summary(writer)
    assert [i["id"] for i in summary1["instances"]] == [migrated_id]
    inst = summary1["instances"][0]
    assert inst["hidden"] is True and inst["legacy_migrated"] is True
    assert inst["width"] == "third"  # legacy pinned Metric box width 4 -> third
    assert migrated_id not in {c["id"] for c in summary1["legacy_cards"]}
    assert other_legacy in {c["id"] for c in summary1["legacy_cards"]}
    assert {c["id"]: c for c in summary1["legacy_components"]} == fixed_before
    # Fixed components' boxes are exactly preserved; hidden preference stays on the migrated box.
    _p, _b, layout1 = builder._load_page_state("overview")
    for region in layout1["desktop"]:
        if region.get("mode") == "grid":
            for item in region.get("items") or []:
                if item.get("id") in before_fixed_boxes:
                    assert item == before_fixed_boxes[item["id"]]
    assert _overview_box(env, migrated_id).get("hidden") is True

    # Migrate the remaining legacy card (still explicit), preserving order/visibility.
    summary2 = builder.overview_summary(writer)
    prev_all = builder.preview_overview([
        {"action": "migrate_legacy", "all": True},
    ], writer, expected_revision=summary2["revision"])
    assert prev_all["overview_diff"] == [f"migrate_legacy:{other_legacy}"]
    builder.publish(prev_all["plan_id"], "d1-migrate-all", writer)
    summary3 = builder.overview_summary(writer)
    assert {i["id"] for i in summary3["instances"]} == {migrated_id, other_legacy}
    assert summary3["legacy_cards"] == []
    assert {c["id"]: c for c in summary3["legacy_components"]} == fixed_before
    # Source views remain readable after migration.
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "prod"})["metric"]["value"] == 14


def test_d1_combined_source_overview_atomic_and_conflicts(tmp_path: Path):
    env, provider, writer, reader, pub1, _pub2 = _setup(tmp_path)
    builder = env.builder
    summary = builder.overview_summary(writer)
    add = builder.preview_overview([
        {"action": "add", "target_app": "card-app", "target_view": "builds", "heading": "卡片", "params": {"env": "prod"}},
    ], writer, expected_revision=summary["revision"])
    builder.publish(add["plan_id"], "d1-combined-init", writer)
    summary2 = builder.overview_summary(writer)
    inst_id = summary2["instances"][0]["id"]

    app_doc = json.loads((env.pages.pages_dir / "card-app" / "app.json").read_text(encoding="utf-8"))
    app_rev = json.loads((env.pages.pages_dir / "card-app" / "page.json").read_text(encoding="utf-8")) and None
    app_rev = builder.discover(writer, app_id="card-app")["config_revision"]
    combined = builder.preview_overview(
        [{"action": "update", "instance_id": inst_id, "heading": "总览新标题", "params": {"env": "staging"}}],
        writer,
        expected_revision=summary2["revision"],
        source_patch={
            "app_id": "card-app",
            "expected_revision": app_rev,
            "operations": [{"action": "update", "target": "builds", "heading": "源视图新标题"}],
        },
    )
    assert combined["affected_pages"] == ["card-app", "overview"]
    assert combined["overview_diff"] == [f"update_instance:{inst_id}"]
    assert any("update:builds" in d for d in combined["source_patch"]["diff_summary"])
    # Contract change between preview and publish rejects the whole batch: neither side changes.
    provider.marker = "v2"
    with pytest.raises(BuilderError) as conflict:
        builder.publish(combined["plan_id"], "d1-combined-conflict", writer)
    assert conflict.value.status == 409
    assert builder.overview_summary(writer)["instances"][0]["heading"] == "卡片"
    assert json.loads((env.pages.pages_dir / "card-app" / "app.json").read_text(encoding="utf-8"))["views"][0]["heading"] == "构建数"
    provider.marker = "v1"
    combined2 = builder.preview_overview(
        [{"action": "update", "instance_id": inst_id, "heading": "总览新标题", "params": {"env": "staging"}}],
        writer,
        expected_revision=summary2["revision"],
        source_patch={
            "app_id": "card-app",
            "expected_revision": app_rev,
            "operations": [{"action": "update", "target": "builds", "heading": "源视图新标题"}],
        },
    )
    pub = builder.publish(combined2["plan_id"], "d1-combined-ok", writer)
    assert pub["ok"] is True and pub["affected_pages"] == ["card-app", "overview"]
    assert builder.overview_summary(writer)["instances"][0]["heading"] == "总览新标题"
    assert json.loads((env.pages.pages_dir / "card-app" / "app.json").read_text(encoding="utf-8"))["views"][0]["heading"] == "源视图新标题"
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "staging"})["metric"]["value"] == 6

    # Concurrent overview modification invalidates pending plan (CAS).
    summary3 = builder.overview_summary(writer)
    pending = builder.preview_overview([
        {"action": "add", "target_app": "second-app", "target_view": "other", "heading": "并发新增"},
    ], writer, expected_revision=summary3["revision"])
    other = builder.preview_overview([
        {"action": "update", "instance_id": inst_id, "heading": "并发修改"},
    ], writer, expected_revision=summary3["revision"])
    builder.publish(other["plan_id"], "d1-concurrent-win", writer)
    with pytest.raises(BuilderError) as stale:
        builder.publish(pending["plan_id"], "d1-concurrent-stale", writer)
    assert stale.value.status == 409
    summary4 = builder.overview_summary(writer)
    assert [i["id"] for i in summary4["instances"]] == [inst_id]
    assert summary4["instances"][0]["heading"] == "并发修改"

    # Degrade/recover and revoke/regrant keep configuration references.
    builder.provider_registry.disable("acme.telemetry")
    disabled = builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "staging"})
    assert disabled["metric"]["status"] == "capability_unavailable" and disabled["metric"]["reason"] == "disabled"
    assert disabled["metric"]["value"] is None
    assert len(builder.overview_summary(writer)["instances"]) == 1
    builder.provider_registry.enable("acme.telemetry")
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "staging"})["metric"]["value"] == 6
    revoked = Principal("agent:d1-revoked", "agent", frozenset({"read"}), frozenset(), "bearer")
    with pytest.raises(BuilderError) as revoke_exc:
        builder.resolve_view_ref("card-app", "builds", revoked, params_override={"env": "staging"})
    assert revoke_exc.value.status == 403

    # Restart (new BuilderService/PageStore instances) preserves instances.
    restarted = BuilderService(
        env.db,
        PageStore(env.db, env.pages.pages_dir),
        provider_registry=builder.provider_registry,
    )
    restarted_summary = restarted.overview_summary(writer)
    assert [i["id"] for i in restarted_summary["instances"]] == [inst_id]
    assert restarted_summary["instances"][0]["heading"] == "并发修改"


def test_d1_simulated_uninstall_keeps_placeholder_and_recovers(tmp_path: Path):
    env, provider, writer, reader, _pub1, _pub2 = _setup(tmp_path)
    builder = env.builder
    summary = builder.overview_summary(writer)
    preview = builder.preview_overview([
        {"action": "add", "target_app": "card-app", "target_view": "builds", "heading": "保留卡片"},
    ], writer, expected_revision=summary["revision"])
    builder.publish(preview["plan_id"], "d1-uninstall-init", writer)
    inst_id = builder.overview_summary(writer)["instances"][0]["id"]

    builder.provider_registry.unregister("acme.telemetry")
    # Configuration reference stays; reading reports source unavailable without silent rebind.
    kept = builder.overview_summary(writer)
    assert [i["id"] for i in kept["instances"]] == [inst_id]
    assert kept["instances"][0]["heading"] == "保留卡片"
    with pytest.raises(BuilderError) as gone:
        builder.resolve_view_ref("card-app", "builds", reader)
    assert gone.value.status == 404 and gone.value.details.get("preserved_source") == "telemetry.acme"
    # Re-registering the same provider restores the original reference.
    builder.provider_registry.register(provider)
    assert builder.resolve_view_ref("card-app", "builds", reader, params_override={"env": "prod"})["metric"]["value"] == 14


def test_d1_http_mcp_sdk_overview_interfaces(tmp_path: Path):
    env, provider, writer, reader, _pub1, _pub2 = _setup(tmp_path)
    writer_token = env.tokens["write"]
    env2 = build_r3_workspace_alpha(tmp_path / "http-env", provider_registry=env.builder.provider_registry, publish_legacy_r2=False)
    builder = env2.builder
    writer2 = env2.principals["write"]
    # Create the same source app through MCP/intended public paths.
    app_spec = {
        "id": "mcp-app", "label": "MCP 卡片源", "route": "/mcp-app", "purpose": "接口测试",
        "views": [{"id": "builds", "type": "Metric", "heading": "构建数",
                   "capability_id": "acme.telemetry:projection:daily_builds",
                   "params": {"env": "prod"}, "actions": ["read"]}],
    }
    p = builder.preview(app_spec, writer2)
    builder.publish(p["plan_id"], "d1-mcp-app", writer2)

    # HTTP overview summary + preview/publish with write token (auth disabled uses open principal; use env app).
    env_http = build_r3_workspace_alpha(tmp_path / "http-env2", provider_registry=env.builder.provider_registry, publish_legacy_r2=False)
    b_http = env_http.builder
    p_http = b_http.preview({**app_spec, "id": "http-app", "route": "/http-app"}, env_http.principals["write"])
    b_http.publish(p_http["plan_id"], "d1-http-app", env_http.principals["write"])

    async def exercise_http():
        async with env_http.app.router.lifespan_context(env_http.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env_http.app), base_url="http://localhost") as client:
                headers = {"Authorization": "Bearer " + env_http.tokens["write"], "X-Loomind-CSRF": "1"}
                got = await client.get("/api/v1/builder/overview", headers=headers)
                assert got.status_code == 200
                rev = got.json()["revision"]
                assert any(c["app_id"] == "http-app" for c in got.json()["available_cards"])
                prev = await client.post("/api/v1/builder/preview", headers=headers, json={
                    "mode": "overview", "expected_revision": rev,
                    "operations": [{"action": "add", "target_app": "http-app", "target_view": "builds"}],
                })
                assert prev.status_code == 200 and prev.json()["mode"] == "overview"
                pub = await client.post("/api/v1/builder/publish", headers=headers, json={
                    "plan_id": prev.json()["plan_id"], "request_id": "d1-http-pub",
                })
                assert pub.status_code == 200 and pub.json()["overview_revision"]
                ref = await client.get("/api/v1/builder/view-ref", headers=headers, params={
                    "app_id": "http-app", "view_id": "builds", "params": json.dumps({"env": "staging"}),
                })
                assert ref.status_code == 200 and ref.json()["metric"]["value"] == 6
                bad_ref = await client.get("/api/v1/builder/view-ref", headers=headers, params={
                    "app_id": "http-app", "view_id": "builds", "params": "[]",
                })
                assert bad_ref.status_code == 422
    asyncio.run(exercise_http())

    # MCP loomind_app overview preview/publish.
    tok = auth_principal_var.set(writer)
    try:
        mcp_disc = _unwrap_mcp(asyncio.run(env.mcp.call_tool("loomind_app", {"action": "discover", "view": "overview"})))
        mcp_prev = _unwrap_mcp(asyncio.run(env.mcp.call_tool("loomind_app", {
            "action": "preview", "mode": "overview", "expected_revision": mcp_disc["revision"],
            "operations": [{"action": "add", "target_app": "card-app", "target_view": "builds", "heading": "MCP卡片"}],
        })))
        mcp_pub = _unwrap_mcp(asyncio.run(env.mcp.call_tool("loomind_app", {
            "action": "publish", "plan_id": mcp_prev["plan_id"], "request_id": "d1-mcp-overview-pub",
        })))
    finally:
        auth_principal_var.reset(tok)
    assert mcp_pub["mode"] == "overview" and mcp_pub["overview_revision"]
    assert env.builder.overview_summary(writer)["instances"][0]["heading"] == "MCP卡片"

    # SDK overview()/preview_overview() with ASGI patched urlopen.
    def _sdk_urlopen(req, timeout=15.0):
        async def _send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as c:
                return await c.request(req.get_method(), req.full_url.replace("http://localhost", ""), headers=dict(req.header_items()), content=req.data)
        resp = asyncio.run(_send())
        if resp.status_code >= 400:
            from urllib.error import HTTPError
            import io
            raise HTTPError(req.full_url, resp.status_code, resp.reason_phrase, resp.headers, io.BytesIO(resp.content))
        class _R:
            status = resp.status_code
            def read(self): return resp.content
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _R()
    from unittest.mock import patch
    with patch("loomind_bench.sdk.urlopen", side_effect=_sdk_urlopen):
        client = Client("http://localhost", env.tokens["write"])
        sdk_overview = client.builder.overview()
        assert "revision" in sdk_overview and "instances" in sdk_overview
        sdk_prev = client.builder.preview_overview(
            [{"action": "update", "instance_id": sdk_overview["instances"][0]["id"], "heading": "SDK标题"}],
            expected_revision=sdk_overview["revision"],
        )
        assert sdk_prev["ok"] is True and sdk_prev["overview_diff"]
        sdk_pub = client._request("POST", "/api/v1/builder/publish", body={"plan_id": sdk_prev["plan_id"], "request_id": "d1-sdk-overview-pub"})
        assert sdk_pub["ok"] is True
