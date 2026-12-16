"""R2d D1/D2 acceptance tests: card def vs instance, multi-instance, degradation, incompatible upgrade, uninstall, rollback, and no-model policy."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from loomind_bench.core.builder import BuilderError
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.operations import OperationService
from tests.r2_fixtures import FROZEN_NOW_TS, build_workspace_alpha, build_workspace_beta


def test_card_def_vs_instance_and_multi_instance(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    spec = {
        "id": "multi-inst-app",
        "label": "多实例工作台",
        "purpose": "同一能力多实例独立配置与总览引用",
        "views": [
            {
                "id": "tasks-open",
                "type": "TaskList",
                "heading": "待办事项",
                "source": "dataset.daily_tasks",
                "default_filter": {"completed": False},
                "actions": ["create", "update"],
            },
            {
                "id": "tasks-done",
                "type": "TaskList",
                "heading": "已完成归档",
                "source": "dataset.daily_tasks",
                "default_filter": {"completed": True},
                "actions": ["update"],
            },
            {
                "id": "tokens-today-a",
                "type": "Metric",
                "heading": "今日 Token（主卡）",
                "source": "usage:projection:today_tokens",
                "actions": ["read"],
            },
            {
                "id": "tokens-today-b",
                "type": "Metric",
                "heading": "今日 Token（对照卡）",
                "source": "usage:projection:today_tokens",
                "actions": ["read"],
            },
            {
                "id": "tokens-total",
                "type": "Metric",
                "heading": "累计 Token",
                "source": "usage:projection:total_tokens",
                "actions": ["read"],
            },
        ],
        "pin_to_overview": ["tokens-today-a", "tokens-total"],
    }

    prev = env.builder.preview(spec, writer)
    pub = env.builder.publish(prev["plan_id"], "r2d-multi-1", writer)
    assert pub["ok"] is True

    app_doc = json.loads((env.pages.pages_dir / "multi-inst-app" / "app.json").read_text(encoding="utf-8"))
    by_id = {v["id"]: v for v in app_doc["views"]}

    # Card definition is shared while instance_id and parameters remain independent
    assert by_id["tasks-open"]["card_def"] == "core.datasets:TaskList"
    assert by_id["tasks-done"]["card_def"] == "core.datasets:TaskList"
    assert by_id["tasks-open"]["instance_id"] == "tasks-open"
    assert by_id["tasks-done"]["instance_id"] == "tasks-done"
    assert by_id["tasks-open"]["default_filter"] == {"completed": False}
    assert by_id["tasks-done"]["default_filter"] == {"completed": True}

    assert by_id["tokens-today-a"]["card_def"] == "usage:Metric:today_tokens"
    assert by_id["tokens-today-b"]["card_def"] == "usage:Metric:today_tokens"
    assert by_id["tokens-today-a"]["instance_id"] != by_id["tokens-today-b"]["instance_id"]
    assert by_id["tokens-total"]["card_def"] == "usage:Metric:total_tokens"

    # Mutating one instance leaves sibling instance untouched
    patch_prev = env.builder.preview_patch(
        "multi-inst-app",
        pub["config_revision"],
        [
            {"action": "update", "target": "tasks-done", "heading": "已完成任务（只读）", "actions": []},
            {"action": "unpin_from_overview", "target": "tokens-total"},
        ],
        writer,
    )
    patch_pub = env.builder.publish(patch_prev["plan_id"], "r2d-multi-patch-1", writer)
    assert patch_pub["ok"] is True

    app_after = json.loads((env.pages.pages_dir / "multi-inst-app" / "app.json").read_text(encoding="utf-8"))
    after_by_id = {v["id"]: v for v in app_after["views"]}
    assert after_by_id["tasks-done"]["heading"] == "已完成任务（只读）"
    assert after_by_id["tasks-done"]["actions"] == []
    assert after_by_id["tasks-open"]["heading"] == "待办事项"
    assert after_by_id["tasks-open"]["actions"] == ["create", "update"]

    # Overview retains tokens-today-a while tokens-total ViewRef is removed
    ref_a = env.builder.resolve_view_ref("multi-inst-app", "tokens-today-a", reader, now_ts=FROZEN_NOW_TS)
    assert ref_a["card_def"] == "usage:Metric:today_tokens"
    assert ref_a["instance_id"] == "tokens-today-a"
    assert ref_a["metric"]["value"] == 1200


def test_disable_degradation_and_recovery(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    spec = {
        "id": "daily-work",
        "label": "每日工作",
        "purpose": "任务与今日 Token",
        "views": [
            {
                "id": "open-tasks",
                "type": "TaskList",
                "heading": "待完成任务",
                "source": "dataset.daily_tasks",
                "default_filter": {"completed": False},
                "actions": ["create", "update"],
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
    prev = env.builder.preview(spec, writer)
    env.builder.publish(prev["plan_id"], "r2d-deg-1", writer)

    # Disable Usage module: Usage card degrades cleanly, TaskList continues working, reference preserved
    env.cfg.modules["usage"] = False
    degraded_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert degraded_ref["metric"]["status"] == "capability_unavailable"
    assert degraded_ref["metric"]["reason"] == "disabled"
    assert degraded_ref["metric"]["data_available"] is False
    assert degraded_ref["metric"]["value"] is None

    disc = env.builder.discover(reader, app_id="daily-work", now_ts=FROZEN_NOW_TS)
    disc_views = {v["id"]: v for v in disc["views"]}
    assert disc_views["today-tokens"]["compatibility"] == "capability_unavailable"
    assert disc_views["open-tasks"]["compatibility"] == "compatible"

    ops = OperationService(env.db, env.pages)
    open_rows = ops.execute("dataset.daily_tasks", {"operation": "read", "data": {"filter": {"completed": False}}}, reader)
    assert len(open_rows["data"]["records"]) == 2
    first_rec = open_rows["data"]["records"][0]
    toggled = ops.execute(
        "dataset.daily_tasks",
        {
            "operation": "update",
            "id": first_rec["id"],
            "expected_revision": first_rec["revision"],
            "request_id": "r2d-deg-toggle-1",
            "data": {"completed": True},
        },
        writer,
    )
    assert toggled["ok"] is True

    # Re-enable Usage module: recovers automatically on original capability_id
    env.cfg.modules["usage"] = True
    recovered_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert recovered_ref["metric"]["status"] == "ready"
    assert recovered_ref["metric"]["value"] == 1200


def test_incompatible_upgrade_preserves_reference_no_silent_rebind(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    spec = {
        "id": "daily-work",
        "label": "每日工作",
        "purpose": "任务与今日 Token",
        "views": [
            {
                "id": "open-tasks",
                "type": "TaskList",
                "heading": "待完成任务",
                "source": "dataset.daily_tasks",
                "actions": ["update"],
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
    prev = env.builder.preview(spec, writer)
    pub = env.builder.publish(prev["plan_id"], "r2d-compat-1", writer)

    # Simulate incompatible api_version="2" on today-tokens
    app_path = env.pages.pages_dir / "daily-work" / "app.json"
    app_doc = json.loads(app_path.read_text(encoding="utf-8"))
    for v in app_doc["views"]:
        if v["id"] == "today-tokens":
            v["api_version"] = "2"
    app_path.write_text(json.dumps(app_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    disc = env.builder.discover(reader, app_id="daily-work", now_ts=FROZEN_NOW_TS)
    disc_views = {v["id"]: v for v in disc["views"]}
    assert disc_views["today-tokens"]["compatibility"] == "incompatible_version"
    assert disc_views["today-tokens"]["api_version"] == "2"

    with pytest.raises(BuilderError) as exc_info:
        env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert exc_info.value.reason == "incompatible_version"
    assert exc_info.value.status == 409
    assert exc_info.value.details["preserved_source"] == "usage"

    with pytest.raises(BuilderError) as patch_exc:
        env.builder.preview_patch(
            "daily-work",
            disc["config_revision"],
            [{"action": "update", "target": "open-tasks", "heading": "新标题"}],
            writer,
        )
    assert patch_exc.value.reason == "incompatible_version"

    # Simulate missing original dataset while similarly-named dataset exists: NEVER silently rebind
    ds_store = DatasetStore(env.builder.datasets_dir)
    ds_store.create_dataset({
        "id": "daily_tasks_v2",
        "label": "日常任务新版本",
        "version": 1,
        "fields": [
            {"id": "title", "type": "text", "label": "任务", "role": "title", "required": True},
            {"id": "completed", "type": "boolean", "label": "完成", "role": "completed", "default": False},
        ],
    })
    import shutil
    shutil.rmtree(ds_store.datasets_dir / "daily_tasks")

    # Add a Metric on dataset.daily_tasks into app.json (keeping api_version="1") to test resolve_view_ref
    app_doc["views"] = [
        {
            "id": "task-count",
            "type": "Metric",
            "source": "dataset.daily_tasks",
            "api_version": "1",
            "metric": {"op": "count", "label": "任务数"},
        }
    ]
    app_path.write_text(json.dumps(app_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    disc2 = env.builder.discover(reader, app_id="daily-work", now_ts=FROZEN_NOW_TS)
    assert disc2["views"][0]["source"] == "dataset.daily_tasks"
    assert disc2["views"][0]["compatibility"] == "source_unavailable"

    with pytest.raises(BuilderError) as missing_exc:
        env.builder.resolve_view_ref("daily-work", "task-count", reader, now_ts=FROZEN_NOW_TS)
    assert missing_exc.value.reason == "source_unavailable"
    assert missing_exc.value.details["preserved_source"] == "dataset.daily_tasks"


def test_uninstall_preserves_data(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    spec = {
        "id": "daily-work",
        "label": "每日工作",
        "purpose": "任务与今日 Token",
        "views": [
            {
                "id": "open-tasks",
                "type": "TaskList",
                "heading": "待完成任务",
                "source": "dataset.daily_tasks",
                "actions": ["create", "update"],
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
    prev = env.builder.preview(spec, writer)
    pub = env.builder.publish(prev["plan_id"], "r2d-uninst-1", writer)

    # Uninstall Usage plugin (clear plugin registry/runtime/data): app & tasks remain intact, Usage reports uninstalled
    with env.db._connect() as conn:
        conn.execute("DELETE FROM plugin_data WHERE plugin_id=?", (env.cfg.usage_plugin_id,))
        conn.execute("DELETE FROM plugin_runtime WHERE plugin_id=?", (env.cfg.usage_plugin_id,))
        conn.execute("DELETE FROM plugin_registry WHERE plugin_id=?", (env.cfg.usage_plugin_id,))
        conn.commit()

    uninst_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert uninst_ref["metric"]["status"] == "capability_unavailable"
    assert uninst_ref["metric"]["reason"] == "uninstalled"
    assert (env.builder.datasets_dir / "daily_tasks" / "records.json").is_file()

    # Delete the app without deleting datasets: overview unpinned, app removed, daily_tasks records preserved
    del_prev = env.builder.preview_delete("daily-work", pub["config_revision"], writer, delete_datasets=False)
    del_pub = env.builder.publish(del_prev["plan_id"], "r2d-del-app-1", writer)
    assert del_pub["ok"] is True
    assert not (env.pages.pages_dir / "daily-work").exists()

    ov_page = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    assert not any((c.get("props") or {}).get("targetApp") == "daily-work" for c in ov_page["components"])

    ops = OperationService(env.db, env.pages)
    rows = ops.execute("dataset.daily_tasks", {"operation": "read"}, reader)
    assert len(rows["data"]["records"]) == 3


def test_upgrade_failure_recovery_and_rollback(tmp_path: Path):
    env = build_workspace_alpha(tmp_path, usage_mode="ok")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]

    spec = {
        "id": "daily-work",
        "label": "每日工作",
        "purpose": "任务与今日 Token",
        "views": [
            {
                "id": "open-tasks",
                "type": "TaskList",
                "heading": "待完成任务",
                "source": "dataset.daily_tasks",
                "default_filter": {"completed": False},
                "actions": ["create", "update"],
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
    prev = env.builder.preview(spec, writer)
    pub_v1 = env.builder.publish(prev["plan_id"], "r2d-up-v1", writer)

    # 1. Fault during patch upgrade (evolve_dataset + view update + overview pin) rolls back cleanly
    bad_patch = env.builder.preview_patch(
        "daily-work",
        pub_v1["config_revision"],
        [
            {
                "action": "evolve_dataset",
                "dataset": "daily_tasks",
                "changes": [{"op": "add_field", "field": {"id": "priority", "type": "text", "default": "normal"}}],
            },
            {"action": "update", "target": "open-tasks", "heading": "待完成任务 v2"},
        ],
        writer,
    )

    def _boom(stage: str):
        if stage == "after_app_commit":
            raise RuntimeError("simulated crash during upgrade")

    with pytest.raises(BuilderError) as crash_exc:
        env.builder.publish(bad_patch["plan_id"], "r2d-up-crash", writer, fault_hook=_boom)
    assert crash_exc.value.reason == "publish_failed"

    # Schema version and app config remain at v1
    assert DatasetStore(env.builder.datasets_dir).describe("daily_tasks")["version"] == 1
    dw_page = json.loads((env.pages.pages_dir / "daily-work" / "page.json").read_text(encoding="utf-8"))
    assert next(c for c in dw_page["components"] if c["id"] == "open-tasks")["props"]["heading"] == "待完成任务"

    # 2. Successful v1 -> v2 patch, add a record during v2, then rollback to v1: record is preserved!
    ok_patch = env.builder.preview_patch(
        "daily-work",
        pub_v1["config_revision"],
        [
            {"action": "update", "target": "open-tasks", "heading": "待完成任务 v2"},
            {
                "action": "add",
                "view": {
                    "id": "total-tokens",
                    "type": "Metric",
                    "heading": "累计 Token",
                    "source": "usage:projection:total_tokens",
                    "actions": ["read"],
                },
            },
            {"action": "pin_to_overview", "target": "total-tokens"},
        ],
        writer,
    )
    pub_v2 = env.builder.publish(ok_patch["plan_id"], "r2d-up-v2", writer)
    assert pub_v2["ok"] is True

    ops = OperationService(env.db, env.pages)
    created = ops.execute(
        "dataset.daily_tasks",
        {
            "operation": "create",
            "request_id": "r2d-during-v2-create",
            "data": {"title": "v2 期间新增任务", "completed": False},
        },
        writer,
    )
    assert created["ok"] is True

    rb_prev = env.builder.preview_rollback("daily-work", pub_v2["config_revision"], writer)
    rb_pub = env.builder.publish(rb_prev["plan_id"], "r2d-rb-1", writer)
    assert rb_pub["ok"] is True

    dw_after_rb = json.loads((env.pages.pages_dir / "daily-work" / "page.json").read_text(encoding="utf-8"))
    comp_ids = [c["id"] for c in dw_after_rb["components"]]
    assert comp_ids == ["open-tasks", "today-tokens"]
    ov_after_rb = json.loads((env.pages.pages_dir / "overview" / "page.json").read_text(encoding="utf-8"))
    ov_targets = {(c.get("props") or {}).get("targetView") for c in ov_after_rb["components"] if c.get("type") == "ViewRef"}
    assert ov_targets == {"today-tokens"}

    # Task created during v2 is still present in dataset.daily_tasks
    rows = ops.execute("dataset.daily_tasks", {"operation": "read"}, reader)
    assert len(rows["data"]["records"]) == 4
    assert any(r["fields"]["title"] == "v2 期间新增任务" for r in rows["data"]["records"])


def test_d2_one_off_query_refusal_and_no_model(tmp_path: Path):
    env_a = build_workspace_alpha(tmp_path / "alpha", usage_mode="ok")
    assert env_a.cfg.semantic_search.enabled is False
    reader_a = env_a.principals["agent_ro"]

    # One-off query: discover -> loomind_data(usage, read) -> zero pages created, zero model calls
    cat = env_a.builder.discover(reader_a, view="catalog", time_window="today", unit="tokens", now_ts=FROZEN_NOW_TS)
    assert [c["capability_id"] for c in cat["capabilities"]] == ["usage:projection:today_tokens"]
    ops_a = OperationService(env_a.db, env_a.pages)
    with patch("loomind_bench.core.business_ops.observability.time.time", return_value=FROZEN_NOW_TS):
        res = ops_a.execute("usage", {"operation": "read"}, reader_a)
    assert res["ok"] is True
    assert res["data"]["projections"]["today_tokens"]["value"] == 1200
    assert not (env_a.pages.pages_dir / "daily-work").exists()

    # Ambiguous workspace beta: two task collections -> must present both without guessing
    env_b = build_workspace_beta(tmp_path / "beta")
    reader_b = env_b.principals["agent_both_tasks"]
    beta_cat = env_b.builder.discover(reader_b, view="catalog", object_type="task_collection")
    assert len(beta_cat["capabilities"]) == 2
    assert {c["capability_id"] for c in beta_cat["capabilities"]} == {
        "core.datasets:dataset:work_tasks",
        "core.datasets:dataset:personal_tasks",
    }
    assert beta_cat["selection_required"] is True
    assert beta_cat["auto_selectable"] is False

    # Revoked / read-only credential refusal on preview
    with pytest.raises(BuilderError) as ro_exc:
        env_a.builder.preview(
            {
                "id": "blocked-app",
                "label": "无权创建",
                "views": [{"id": "t", "type": "TaskList", "source": "dataset.daily_tasks", "actions": ["update"]}],
            },
            reader_a,
        )
    assert ro_exc.value.reason == "forbidden"
    assert ro_exc.value.status == 403
