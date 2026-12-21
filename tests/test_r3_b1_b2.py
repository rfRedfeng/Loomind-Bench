"""R3 B1/B2 tests: field labels/units, reference resolution, TaskList auth, usage states."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from loomind_bench.core.business_ops.observability import usage_snapshot
from loomind_bench.core.capabilities import DatasetCapabilityAdapter, UsageCapabilityAdapter
from loomind_bench.core.datasets import DatasetError, DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from tests.r2_fixtures import FROZEN_DATE, FROZEN_NOW_ISO, FROZEN_NOW_TS, FROZEN_PREV_DATE, FROZEN_PREV_ISO
from tests.r3_fixtures import build_r3_workspace_alpha


OLD_ISO = "2026-12-13T10:00:00+08:00"


def _reader(*grants: str) -> Principal:
    return Principal("agent:r3-b1-reader", "agent", frozenset({"read"}), frozenset(grants), "bearer")


def _writer(*grants: str) -> Principal:
    return Principal("agent:r3-b1-writer", "agent", frozenset({"read", "write"}), frozenset(grants), "bearer")


def _store_ops(store: DatasetStore) -> OperationService:
    ops = OperationService.__new__(OperationService)
    ops.db = SimpleNamespace(config=SimpleNamespace(agent_locale="zh-CN", semantic_search=SimpleNamespace(enabled=False, resources=[])))
    ops.page_store = None
    ops.locale = "zh-CN"
    ops.provider_registry = None
    ops._dataset_store = lambda: store
    return ops


def test_b1_field_labels_units_validate_and_preserve_underlying_fields(tmp_path: Path):
    store = DatasetStore(tmp_path / "datasets")
    for bad_unit in ("", "   ", "x" * 25, 12):
        with pytest.raises(DatasetError) as exc:
            store.create_dataset({
                "id": "bad_unit", "label": "坏单位",
                "fields": [{"id": "title", "type": "text", "role": "title", "label": "项目", "unit": bad_unit}],
            })
        assert exc.value.status == 422

    created = store.create_dataset({
        "id": "workout_log",
        "label": "健身打卡",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "运动项目", "required": True},
            {"id": "duration_min", "type": "number", "label": "运动时长", "unit": "分钟"},
            {"id": "date", "type": "date", "label": "打卡日期"},
            {"id": "note", "type": "text", "label": "备注", "maxLength": 100},
        ],
    })
    assert created["dataset_id"] == "workout_log"
    desc = store.describe("workout_log")
    by_id = {f["id"]: f for f in desc["fields"]}
    assert by_id["title"]["label"] == "运动项目"
    assert by_id["duration_min"]["unit"] == "分钟"
    assert by_id["date"]["label"] == "打卡日期"
    assert "duration_min" in by_id and "title" in by_id
    # Unit is provider-declared metadata; missing unit is never guessed.
    assert "unit" not in by_id["date"]

    rec = store.create("workout_log", {"title": "深蹲", "duration_min": 45, "date": "2026-12-15", "note": "力量"}, principal_id="seed", request_id="w1")
    assert rec["data"]["fields"] == {"title": "深蹲", "duration_min": 45, "date": "2026-12-15", "note": "力量"}
    # Old records remain readable through schema evolution; display metadata can change.
    store.evolve_schema("workout_log", [{"op": "update_field", "id": "duration_min", "unit": "秒"}])
    assert {f["id"]: f for f in store.describe("workout_log")["fields"]}["duration_min"]["unit"] == "秒"
    old = store.read("workout_log", record_id=rec["id"])
    assert old["data"]["fields"]["duration_min"] == 45
    assert old["data"]["fields"]["title"] == "深蹲"

    decl_entries, _ = DatasetCapabilityAdapter().collect(tmp_path / "datasets")
    workout = next(e for e in decl_entries if e["resource_id"] == "dataset.workout_log")
    decl_fields = {f["id"]: f for f in workout["declaration"]["fields"]}
    assert decl_fields["title"]["label"] == "运动项目"
    assert decl_fields["duration_min"]["unit"] == "秒"
    assert "unit" not in decl_fields["note"]


def test_b1_reference_batch_resolution_same_name_context_and_revocation(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    ops = OperationService(env.db, env.pages)
    reader = _reader("dataset.progress_log", "dataset.projects_ref")

    res = ops.execute("dataset.progress_log", {"operation": "read", "data": {"fields": ["title", "project"]}}, reader)
    assert res["ok"] is True
    assert len(res["data"]["records"]) == 7
    refs = [r["refs"]["project"] for r in res["data"]["records"]]
    assert all(ref["status"] == "ok" and ref["title"] == "核心引擎" for ref in refs)
    contexts = {ref.get("context") for ref in refs}
    assert any("项目甲 · 主工作台" in c for c in contexts) and any("项目乙 · 归档" in c for c in contexts)
    assert all("项目甲" in (r["refs"]["project"].get("context") or "") for r in res["data"]["records"][:6])
    assert "项目乙" in (res["data"]["records"][6]["refs"]["project"].get("context") or "")
    # Underlying ref field id stays intact when the target is authorized.
    assert res["data"]["records"][0]["fields"]["project"].startswith("rec-")

    # Revoking target grant hides both title/context and internal target id.
    revoked = _reader("dataset.progress_log")
    hidden = ops.execute("dataset.progress_log", {"operation": "read", "data": {"fields": ["title", "project"]}}, revoked)
    serialized = json.dumps(hidden, ensure_ascii=False)
    assert hidden["ok"] is True
    assert all(r["fields"]["project"] is None for r in hidden["data"]["records"])
    assert all(r["refs"]["project"] == {"status": "unauthorized"} for r in hidden["data"]["records"])
    assert "核心引擎" not in serialized and "项目甲" not in serialized and "项目乙" not in serialized

    # Target record removed externally (simulating a dangling ref) -> missing, not unauthorized.
    target_id = res["data"]["records"][0]["fields"]["project"]
    records_path = env.root / "datasets" / "projects_ref" / "records.json"
    target_doc = json.loads(records_path.read_text(encoding="utf-8"))
    target_doc["records"] = [r for r in target_doc["records"] if r["id"] != target_id]
    records_path.write_text(json.dumps(target_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    missing = ops.execute("dataset.progress_log", {"operation": "read", "data": {"filter": {"title": "里程碑进展 #1"}}}, reader)
    assert missing["data"]["records"][0]["refs"]["project"] == {"status": "missing"}


def test_b1_long_markdown_is_read_on_demand_not_in_list_payload(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    store = DatasetStore(env.root / "datasets")
    store.create_dataset({
        "id": "docs_repo", "label": "长文档库", "storage_kind": "documents",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "标题", "required": True},
            {"id": "body", "type": "markdown", "role": "body", "label": "正文"},
        ],
    })
    secret_tail = "结尾关键标记" * 1200
    store.create("docs_repo", {"title": "长文", "body": "开头\n\n## 结论\n" + secret_tail}, principal_id="seed", request_id="doc-1")
    ops = OperationService(env.db, env.pages)
    principal = _reader("dataset.docs_repo")

    list_res = ops.execute("dataset.docs_repo", {"operation": "read", "data": {"fields": ["title"]}}, principal)
    assert list_res["ok"] is True
    assert len(json.dumps(list_res, ensure_ascii=False, separators=(",", ":")).encode()) < 1000
    assert "结尾关键标记" not in json.dumps(list_res, ensure_ascii=False)
    # Searching the body still matches without returning full text in the list response.
    q_res = ops.execute("dataset.docs_repo", {"operation": "read", "data": {"q": "结尾关键标记", "fields": ["title"]}}, principal)
    assert [r["id"] for r in q_res["data"]["records"]] == ["rec-0001"]
    assert "结尾关键标记" not in json.dumps(q_res, ensure_ascii=False)
    # On-demand record read returns the full body for detail views; compact list does not.
    detail = ops.execute("dataset.docs_repo", {"operation": "read", "id": "rec-0001"}, principal)
    assert secret_tail in detail["data"]["fields"]["body"]
    compact = ops.execute("dataset.docs_repo", {"operation": "read", "data": {"view": "compact"}}, principal)
    rec_out = compact["data"]["records"][0]
    assert "body" not in rec_out["fields"]
    assert secret_tail not in json.dumps(compact, ensure_ascii=False)


def test_b1_tasklist_update_only_and_readonly_server_enforcement(tmp_path: Path):
    store = DatasetStore(tmp_path / "datasets")
    store.create_dataset({
        "id": "toggle_only", "label": "仅可勾选任务",
        "allowed_operations": ["describe", "read", "aggregate", "create", "update"],
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "任务", "required": True},
            {"id": "completed", "type": "boolean", "role": "completed", "label": "完成", "default": False},
        ],
    })
    rec = store.create("toggle_only", {"title": "既存任务", "completed": False}, principal_id="seed", request_id="t1")
    schema_path = tmp_path / "datasets" / "toggle_only" / "schema.json"
    schema_doc = json.loads(schema_path.read_text(encoding="utf-8"))
    schema_doc["allowed_operations"] = ["describe", "read", "aggregate", "update"]
    schema_path.write_text(json.dumps(schema_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    writer = _writer("dataset.toggle_only")
    reader = _reader("dataset.toggle_only")
    ops = _store_ops(store)

    desc = ops._execute_dataset("dataset.toggle_only", {"operation": "describe"}, writer)
    assert "update" in desc["resource"]["availableOperations"]
    assert "create" not in desc["resource"]["availableOperations"]
    assert "delete" not in desc["resource"]["availableOperations"]
    upd = ops._execute_dataset("dataset.toggle_only", {
        "operation": "update", "id": rec["id"], "expected_revision": 1, "request_id": "u1",
        "data": {"completed": True},
    }, writer)
    assert upd["ok"] is True and upd["data"]["fields"]["completed"] is True
    # Create/delete are refused by the server even for a write principal.
    denied_create = ops._execute_dataset("dataset.toggle_only", {
        "operation": "create", "request_id": "c1", "data": {"title": "新任务"},
    }, writer)
    assert denied_create["ok"] is False and denied_create["status"] == 422
    denied_delete = ops._execute_dataset("dataset.toggle_only", {
        "operation": "delete", "id": rec["id"], "expected_revision": 2, "request_id": "d1",
    }, writer)
    assert denied_delete["ok"] is False and denied_delete["status"] == 422
    # Read-only principal sees read-only operations and is refused writes with 403.
    ro_desc = ops._execute_dataset("dataset.toggle_only", {"operation": "describe"}, reader)
    assert set(ro_desc["resource"]["availableOperations"]) == {"describe", "read", "aggregate"}
    ro_try = ops._execute_dataset("dataset.toggle_only", {
        "operation": "update", "id": rec["id"], "expected_revision": 2, "request_id": "u2",
        "data": {"completed": False},
    }, reader)
    assert ro_try["ok"] is False and ro_try["status"] == 403


def _ingest_usage(env, payload, *, status="ok", report_id="usage-test", data_at=FROZEN_NOW_ISO, source_status="ok"):
    env.db.ingest_plugin(
        env.cfg.usage_plugin_id, payload, status=status,
        error=("collector timeout" if status == "failed" else ""),
        report_id=report_id, collected_at=FROZEN_NOW_ISO, data_at=data_at, now_ts=FROZEN_NOW_TS,
        source_results=[{"source_id": "usage-demo", "status": source_status, "count": 1, "data_at": data_at}],
    )


def test_b2_usage_states_zero_no_today_failed_stale_and_no_fallback(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    ops = OperationService(env.db, env.pages)
    reader = _reader("usage", "dataset.daily_tasks")

    # Zero is a real sample, not a missing value.
    _ingest_usage(env, {
        "generated": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai",
        "days": {FROZEN_PREV_DATE: {"total": 800}, FROZEN_DATE: {"total": 0}},
        "day_cost": {FROZEN_PREV_DATE: 0.08, FROZEN_DATE: 0.0},
        "totals": {"tokens": 800, "cost": 0.08},
    }, report_id="zero")
    zero = usage_snapshot(env.db, now_ts=FROZEN_NOW_TS)["projections"]["today_tokens"]
    assert zero["status"] == "ready" and zero["data_available"] is True
    assert zero["value"] == 0 and zero["value_is_zero"] is True

    # Healthy collector with only yesterday data: no sample today, never reuse cumulative total.
    _ingest_usage(env, {
        "generated": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai",
        "days": {FROZEN_PREV_DATE: {"total": 800}},
        "day_cost": {FROZEN_PREV_DATE: 0.08},
        "totals": {"tokens": 2020, "cost": 0.20},
    }, report_id="no-today")
    no_today = usage_snapshot(env.db, now_ts=FROZEN_NOW_TS)["projections"]
    assert no_today["today_tokens"]["status"] == "data_unavailable"
    assert no_today["today_tokens"]["reason"] == "no_data_for_window"
    assert no_today["today_tokens"]["value"] is None
    assert no_today["total_tokens"]["status"] == "ready" and no_today["total_tokens"]["value"] == 2020

    # Collector failure retains old snapshot but exposes collection_failed.
    _ingest_usage(env, {}, status="failed", report_id="failed", source_status="failed")
    failed = usage_snapshot(env.db, now_ts=FROZEN_NOW_TS)
    assert failed["health"] == "failed" and failed["retained_snapshot"] is True
    assert failed["projections"]["today_tokens"]["reason"] == "collection_failed"
    assert failed["projections"]["today_tokens"]["value"] is None

    # Stale data is a distinct unavailable state and never appears as ready.
    _ingest_usage(env, {
        "generated": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai",
        "days": {FROZEN_DATE: {"total": 1200}},
        "day_cost": {FROZEN_DATE: 0.12}, "totals": {"tokens": 2000, "cost": 0.20},
    }, report_id="stale-ok", data_at=OLD_ISO)
    stale_snap = usage_snapshot(env.db, now_ts=FROZEN_NOW_TS)
    assert stale_snap["health"] == "stale" and stale_snap["retained_snapshot"] is True
    stale_entry = stale_snap["projections"]["today_tokens"]
    assert stale_entry["status"] == "data_unavailable" and stale_entry["reason"] == "stale"
    assert stale_entry["value"] is None and stale_entry["data_available"] is False
    ctx = SimpleNamespace(db=env.db, datasets_dir=env.root / "datasets", config=env.cfg,
                          workspace_root=env.root, now_ts=FROZEN_NOW_TS, locale="zh-CN")
    cap_entries, _ = UsageCapabilityAdapter().list_capabilities(ctx)
    cap_today = next(e for e in cap_entries if e["declaration"]["capability_id"] == "usage:projection:today_tokens")
    assert cap_today["availability"]["status"] == "data_unavailable"
    assert cap_today["availability"]["reason"] == "stale"

    # Unauthorized usage reads are rejected instead of returning projections.
    no_usage = _reader("dataset.daily_tasks")
    denied = ops.execute("usage", {"operation": "read"}, no_usage)
    assert denied["ok"] is False and denied["status"] == 403


def test_b2_viewref_reports_ready_zero_and_stale_states(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=True)
    reader = _reader("usage", "dataset.daily_tasks")
    normal = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert normal["metric"]["status"] == "ready" and normal["metric"]["value"] == 1200

    # stale
    with env.db._connect() as conn:
        conn.execute("UPDATE plugin_runtime SET data_at=? WHERE plugin_id=?", (OLD_ISO, env.cfg.usage_plugin_id))
    ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert ref["metric"]["status"] == "data_unavailable"
    assert ref["metric"]["reason"] == "stale"
    assert ref["metric"]["value"] is None

    # zero (fresh ingest restores runtime)
    env.db.ingest_plugin(
        env.cfg.usage_plugin_id,
        {"generated": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai",
         "days": {FROZEN_PREV_DATE: {"total": 800}, FROZEN_DATE: {"total": 0}},
         "day_cost": {FROZEN_PREV_DATE: 0.08, FROZEN_DATE: 0.0},
         "totals": {"tokens": 800, "cost": 0.08}},
        status="ok", report_id="zero-ref", collected_at=FROZEN_NOW_ISO, data_at=FROZEN_NOW_ISO, now_ts=FROZEN_NOW_TS,
        source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1, "data_at": FROZEN_NOW_ISO}],
    )
    zero_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert zero_ref["metric"]["status"] == "ready" and zero_ref["metric"]["value"] == 0
    assert zero_ref["metric"]["value_is_zero"] is True and zero_ref["metric"]["data_available"] is True
