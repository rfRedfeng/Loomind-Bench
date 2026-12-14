"""Milestone 1 tests: enum/tags/date fields, safe schema evolution, filter/sort, and sum/avg/group_by."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AuthConfig, load_config
from loomind_bench.core.datasets import DatasetError, DatasetStore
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


def test_enum_tags_date_validation_filter_sort_and_aggregations(tmp_path: Path):
    store = DatasetStore(tmp_path / "datasets")
    store.create_dataset({
        "id": "tasks_p1",
        "label": "P1 任务",
        "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "status", "type": "enum", "label": "状态", "options": ["待办", "进行中", "已完成"], "default": "待办"},
            {"id": "tags", "type": "tags", "label": "标签"},
            {"id": "due", "type": "date", "label": "截止日"},
            {"id": "hours", "type": "number", "label": "工时"},
        ],
    })

    # Reject invalid date, invalid enum, non-list tags
    with pytest.raises(DatasetError):
        store.create("tasks_p1", {"title": "Bad", "due": "2026-02-30"}, principal_id="u1", request_id="bad-1")
    with pytest.raises(DatasetError):
        store.create("tasks_p1", {"title": "Bad", "status": "未知"}, principal_id="u1", request_id="bad-2")
    with pytest.raises(DatasetError):
        store.create("tasks_p1", {"title": "Bad", "tags": "not-list"}, principal_id="u1", request_id="bad-3")

    r1 = store.create("tasks_p1", {"title": "写接口", "status": "进行中", "tags": ["后端", "P1", "后端"], "due": "2026-12-20", "hours": 4}, principal_id="u1", request_id="r1")
    assert r1["data"]["fields"]["tags"] == ["后端", "P1"]
    store.create("tasks_p1", {"title": "做界面", "status": "待办", "tags": ["前端", "P1"], "due": "2026-12-18", "hours": 6}, principal_id="u1", request_id="r2")
    store.create("tasks_p1", {"title": "写文档", "status": "已完成", "tags": ["文档"], "due": "2026-12-15", "hours": 2}, principal_id="u1", request_id="r3")
    store.create("tasks_p1", {"title": "无日期任务", "status": "已完成", "hours": None}, principal_id="u1", request_id="r4")

    # Structured filter + sort (nulls last)
    filtered = store.read(
        "tasks_p1",
        filter_map={"tags": {"contains": "P1"}, "hours": {"gte": 4}},
        sort=[{"field": "due", "dir": "asc"}],
    )
    assert filtered["data"]["total"] == 2
    assert [r["fields"]["title"] for r in filtered["data"]["records"]] == ["做界面", "写接口"]

    sorted_nulls_last = store.read("tasks_p1", sort=[{"field": "due", "dir": "asc"}])
    assert sorted_nulls_last["data"]["records"][-1]["fields"]["title"] == "无日期任务"

    # sum & avg
    s_res = store.aggregate("tasks_p1", op="sum", field="hours")
    assert s_res["data"]["value"] == 12
    assert s_res["data"]["count"] == 3
    a_res = store.aggregate("tasks_p1", op="avg", field="hours")
    assert a_res["data"]["value"] == 4.0
    assert a_res["data"]["defined"] is True

    # group_by enum preserves declared options order and computes sum
    g_res = store.aggregate("tasks_p1", op="group_by", group_by="status", metric_op="sum", metric_field="hours")
    assert [b["key"] for b in g_res["data"]["buckets"]] == ["待办", "进行中", "已完成"]
    assert [b["value"] for b in g_res["data"]["buckets"]] == [6, 4, 2]
    assert [b["count"] for b in g_res["data"]["buckets"]] == [1, 1, 2]

    # group_by tags
    gt_res = store.aggregate("tasks_p1", op="group_by", group_by="tags", metric_op="count")
    by_tag = {b["key"]: b["count"] for b in gt_res["data"]["buckets"]}
    assert by_tag["P1"] == 2 and by_tag["后端"] == 1 and by_tag["__empty__"] == 1


def test_safe_schema_evolution_rules_and_http_mcp_parity(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(enabled=True, user_token="human-tok", write_token="write-tok", read_token="read-tok")
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg)

    store = DatasetStore(tmp_path / "datasets")
    store.create_dataset({
        "id": "orders",
        "label": "订单",
        "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "required": True},
            {"id": "stage", "type": "enum", "options": ["草稿", "已确认"], "default": "草稿"},
        ],
    })
    store.create("orders", {"title": "Order 1", "stage": "已确认"}, principal_id="u1", request_id="o1")

    # dry_run does not mutate schema.json
    dry = store.evolve_schema(
        "orders",
        [{"op": "add_field", "field": {"id": "amount", "type": "number", "label": "金额", "required": True, "default": 0}}],
        dry_run=True,
    )
    assert dry["schema_version"] == 2
    assert store.describe("orders")["version"] == 1

    # Reject removing in-use enum option, immutable type, drop_field, required without default
    with pytest.raises(DatasetError) as e_opt:
        store.evolve_schema("orders", [{"op": "update_field", "id": "stage", "options": ["草稿"]}])
    assert e_opt.value.reason == "option_in_use"

    with pytest.raises(DatasetError) as e_type:
        store.evolve_schema("orders", [{"op": "update_field", "id": "title", "type": "number"}])
    assert e_type.value.reason == "immutable_field_type"

    with pytest.raises(DatasetError) as e_drop:
        store.evolve_schema("orders", [{"op": "drop_field", "id": "stage"}])
    assert e_drop.value.reason == "unsupported_schema_op"

    with pytest.raises(DatasetError) as e_req:
        store.evolve_schema("orders", [{"op": "add_field", "field": {"id": "owner", "type": "text", "required": True}}])
    assert e_req.value.status == 422

    # Valid evolution: add_field + update_field + archive_field
    evolved = store.evolve_schema(
        "orders",
        [
            {"op": "add_field", "field": {"id": "amount", "type": "number", "label": "金额"}},
            {"op": "update_field", "id": "stage", "options": ["草稿", "已确认", "已完成"]},
            {"op": "archive_field", "id": "stage"},
        ],
        expected_schema_version=1,
    )
    assert evolved["schema_version"] == 2

    # Archived field is no longer required on create, while old records retain their value
    rec2 = store.create("orders", {"title": "Order 2", "amount": 50}, principal_id="u1", request_id="o2")
    assert rec2["ok"] is True

    async def verify_http_mcp():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                http_read = (await client.get(
                    "/api/v1/data/dataset.orders?sort=title:desc",
                    headers={"Authorization": "Bearer read-tok"},
                )).json()
                assert [r["fields"]["title"] for r in http_read["data"]["records"]] == ["Order 2", "Order 1"]

                http_agg = (await client.post(
                    "/api/v1/data/dataset.orders/operations",
                    headers={"Authorization": "Bearer read-tok"},
                    json={"operation": "aggregate", "data": {"op": "sum", "field": "amount"}},
                )).json()
                mcp_agg = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                    "resource_id": "dataset.orders",
                    "operation": "aggregate",
                    "data": {"op": "sum", "field": "amount"},
                }))
                assert http_agg["data"]["value"] == 50
                assert mcp_agg["data"]["value"] == 50
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(verify_http_mcp())
