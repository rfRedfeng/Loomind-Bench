"""R4.1-C acceptance tests: annotations storage, permissions and stale states."""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from tests.r3_fixtures import build_r3_workspace_alpha


def _seed_project(env, slug: str, name: str) -> None:
    with sqlite3.connect(env.cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO projects (slug, name, updated_at, revision) VALUES (?, ?, ?, 1)",
            (slug, name, "2026-12-23T10:00:00+08:00"),
        )


def _workspace(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env, "proj-a", "项目甲")
    _seed_project(env, "proj-b", "项目乙")
    store = DatasetStore(env.builder.datasets_dir)
    store.create_dataset({
        "id": "orders",
        "label": "订单",
        "project_slug": "proj-a",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "status", "type": "text"},
            {"id": "note", "type": "markdown"},
        ],
    })
    created = store.create(
        "orders",
        {"title": "首单", "status": "todo", "note": "原始正文内容"},
        principal_id="seed",
        request_id="orders-seed-1",
    )
    record_id = created["data"]["id"] if "data" in created else created["id"]
    store.create_dataset({
        "id": "foreign",
        "label": "别项目表",
        "project_slug": "proj-b",
        "fields": [{"id": "title", "type": "text", "role": "title", "required": True}],
    })
    store.create(
        "foreign",
        {"title": "外部记录"},
        principal_id="seed",
        request_id="foreign-seed-1",
    )
    ops = OperationService(env.db, env.pages)
    return env, store, ops, record_id


def _principal(principal_id: str, kind: str, *grants: str,
               permissions=("read", "write")) -> Principal:
    return Principal(
        principal_id, kind, frozenset(permissions), frozenset(grants), "cookie" if kind == "human" else "bearer",
    )


def _human(*grants: str, permissions=("read", "write")) -> Principal:
    return _principal("human:annotator", "human", *(grants or ("*",)), permissions=permissions)


def _writer() -> Principal:
    return _principal(
        "agent:writer", "agent", "annotations", "project:proj-a", "dataset.orders",
        permissions=("read", "write"),
    )


def _execute(ops, operation: str, principal: Principal, *, request_id: str | None = None,
             expected_revision: int | None = None, data: dict | None = None,
             extra: dict | None = None) -> dict:
    request = {"operation": operation}
    if request_id is not None:
        request["request_id"] = request_id
    if expected_revision is not None:
        request["expected_revision"] = expected_revision
    if data is not None:
        request["data"] = data
    if extra:
        request.update(extra)
    return ops.execute("annotations", request, principal)


def _locator(resource: str = "dataset.orders", record_id: str = "rec-0001",
             project_slug: str = "proj-a") -> dict:
    return {"project_slug": project_slug, "source_resource": resource, "record_id": record_id}


def _read(ops, principal: Principal, **data) -> dict:
    result = ops.execute("annotations", {"operation": "read", "data": data}, principal)
    assert result["ok"] is True, result
    return result["data"]["records"]


def test_c1_flag_note_conflict_retry_unflag_clear_and_persistence(tmp_path: Path):
    env, store, ops, record_id = _workspace(tmp_path)
    writer = _writer()
    loc = _locator(record_id=record_id)

    data = {**loc, "note": "请优先联系客户"}
    first = _execute(ops, "flag", writer, request_id="ann-1", expected_revision=0, data=data)
    assert first["ok"] is True, first
    assert first["revision"] == 1
    assert first["data"]["flagged"] is True
    assert first["data"]["note"] == "请优先联系客户"
    assert first["data"]["source_status"] == "active"
    assert first["data"]["valid"] is True
    assert first["data"]["author_id"] == "agent:writer"

    retry = _execute(ops, "flag", writer, request_id="ann-1", expected_revision=0, data=data)
    assert retry["ok"] is True and retry["duplicate"] is True
    assert retry["revision"] == 1

    conflict = _execute(ops, "note", writer, request_id="ann-2", expected_revision=0,
                        data={**loc, "note": "新备注"})
    assert conflict["ok"] is False
    assert conflict["reason"] == "revision_conflict"
    assert conflict["status"] == 409
    assert conflict["current_revision"] == 1

    noted = _execute(ops, "note", writer, request_id="ann-2", expected_revision=1,
                     data={**loc, "note": "第二次跟进"})
    assert noted["ok"] is True and noted["revision"] == 2
    assert noted["data"]["flagged"] is True and noted["data"]["note"] == "第二次跟进"

    unflagged = _execute(ops, "unflag", writer, request_id="ann-3", expected_revision=2, data=loc)
    assert unflagged["ok"] is True and unflagged["revision"] == 3
    assert unflagged["data"]["flagged"] is False
    assert unflagged["data"]["note"] == "第二次跟进"

    cleared = _execute(ops, "update", writer, request_id="ann-4", expected_revision=3,
                       data={**loc, "note": ""})
    assert cleared["ok"] is True and cleared["revision"] == 4
    assert cleared["data"]["flagged"] is False and cleared["data"]["note"] == ""
    assert _read(ops, writer, project_slug="proj-a") == []
    included = _read(ops, writer, project_slug="proj-a", include_cleared=True)
    assert len(included) == 1 and included[0]["note"] == ""

    # Read again via a fresh service instance (same database/filesystem).
    fresh_ops = OperationService(env.db, env.pages)
    restored = _execute(
        ops, "update", writer, request_id="ann-5", expected_revision=4,
        data={**loc, "flagged": True, "note": "恢复备注"},
    )
    assert restored["ok"] is True and restored["revision"] == 5
    rows = _read(fresh_ops, writer, project_slug="proj-a")
    assert len(rows) == 1
    assert rows[0]["flagged"] is True and rows[0]["note"] == "恢复备注"
    assert rows[0]["revision"] == 5
    # Same record and source, unique annotation row per author.
    assert rows[0]["location"]["record_id"] == record_id
    # Reads expose only a bounded source summary, never full record fields/bodies.
    assert "fields" not in rows[0] and "fields" not in rows[0]["source"]
    assert set(rows[0]["source"]) >= {"resource", "record_id", "title", "snippet", "status", "valid"}


def test_c1_source_update_version_gap_delete_recreate_and_replace(tmp_path: Path):
    env, store, ops, record_id = _workspace(tmp_path)
    writer = _writer()
    loc = _locator(record_id=record_id)
    created = _execute(ops, "flag", writer, request_id="ver-1", expected_revision=0,
                       data={**loc, "note": "原文更新后核对"})
    assert created["data"]["source"]["revision"] == 1

    updated = store.update(
        "orders", record_id, 1, {"title": "首单（新）", "status": "doing", "note": "更新后的正文"},
        principal_id="seed", request_id="orders-update-1",
    )
    new_rev = updated["revision"]
    rows = _read(ops, writer, project_slug="proj-a")
    assert len(rows) == 1
    row = rows[0]
    assert row["valid"] is True
    assert row["version_changed"] is True
    assert row["source"]["revision"] == 1
    assert row["source"]["stored_revision"] == 1
    assert row["source"]["current_revision"] == new_rev
    assert row["source"]["title"] == "首单（新）"
    assert row["flagged"] is True and row["note"] == "原文更新后核对"
    assert "更新后的正文" in row["source"]["snippet"]
    assert row["author_id"] == "agent:writer"

    # Deleting the source shows an unmistakable invalid state; notes remain recoverable.
    store.delete("orders", record_id, new_rev, principal_id="seed", request_id="orders-delete-1")
    missing = _read(ops, writer, project_slug="proj-a")
    assert len(missing) == 1
    assert missing[0]["valid"] is False
    assert missing[0]["stale"] is True
    assert missing[0]["source_status"] == "missing"
    assert missing[0]["note"] == "原文更新后核对"
    assert missing[0]["source"]["snippet"] is None
    assert missing[0]["source"]["title"] == "首单"

    # Recreate a same-titled record: new ID must not inherit the old annotation.
    recreated = store.create(
        "orders", {"title": "首单（新）", "status": "todo", "note": "重建正文"},
        principal_id="seed", request_id="orders-create-2",
    )
    new_id = recreated["data"]["id"] if "data" in recreated else recreated["id"]
    assert new_id != record_id
    all_rows = _read(ops, writer, project_slug="proj-a")
    assert len(all_rows) == 1 and all_rows[0]["record_id"] == record_id
    new_rows = _read(ops, writer, project_slug="proj-a", record_id=new_id)
    assert new_rows == []

    # Simulate a source replaced under the same record ID (created_at changes):
    # association must stop instead of showing the new content.
    store.update(
        "orders", new_id, 1, {"title": "同名重建", "status": "todo", "note": "x"},
        principal_id="seed", request_id="orders-update-2",
    )
    # Create an annotation on the new record first, then replace the stored identity.
    new_loc = _locator(record_id=new_id)
    _execute(ops, "flag", writer, request_id="ver-2", expected_revision=0,
             data={**new_loc, "note": "第二条"})
    records_path = Path(env.builder.datasets_dir) / "orders" / "records.json"
    doc = json.loads(records_path.read_text(encoding="utf-8"))
    for rec in doc["records"]:
        if rec["id"] == new_id:
            rec["created_at"] = "2099-01-01T00:00:00+00:00"
    records_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    rows2 = _read(ops, writer, project_slug="proj-a", record_id=new_id)
    assert len(rows2) == 1
    assert rows2[0]["valid"] is False
    assert rows2[0]["source_status"] == "replaced"
    assert rows2[0]["source"]["snippet"] is None
    assert rows2[0]["source"]["title"] is None
    assert rows2[0]["note"] == "第二条"


def test_c1_permissions_project_ownership_and_revocation(tmp_path: Path):
    env, store, ops, record_id = _workspace(tmp_path)
    writer = _writer()
    loc = _locator(record_id=record_id)
    created = _execute(ops, "flag", writer, request_id="perm-1", expected_revision=0,
                       data={**loc, "note": "受保护备注"})
    assert created["ok"] is True

    # Read-only agent cannot mutate notes or flags.
    reader = _principal("agent:reader", "agent", "annotations", "project:proj-a",
                        "dataset.orders", permissions=("read",))
    for op, data in (
        ("flag", {**loc, "note": "x"}),
        ("unflag", loc),
        ("note", {**loc, "note": "x"}),
        ("update", {**loc, "flagged": True}),
    ):
        denied = _execute(ops, op, reader, request_id="deny-" + op, expected_revision=1, data=data)
        assert denied["ok"] is False and denied["status"] == 403, (op, denied)
    # Human with read-only permissions is equally denied.
    readonly_human = _human(permissions=("read",))
    denied = _execute(ops, "note", readonly_human, request_id="deny-human", expected_revision=1,
                      data={**loc, "note": "x"})
    assert denied["ok"] is False and denied["status"] == 403

    # Direct data access cannot cross project ownership, even for a wildcard human.
    human = _human()
    cross = _execute(ops, "flag", human, request_id="cross-1", expected_revision=0,
                     data=_locator(record_id=record_id, project_slug="proj-b"))
    assert cross["ok"] is False and cross["status"] == 403 and cross["reason"] == "project_mismatch"
    foreign_record = store.read("foreign", view="compact")["data"]["records"][0]["id"]
    cross2 = _execute(ops, "flag", human, request_id="cross-2", expected_revision=0,
                      data=_locator("dataset.foreign", foreign_record, "proj-a"))
    assert cross2["ok"] is False and cross2["status"] == 403 and cross2["reason"] == "project_mismatch"
    # Annotations cannot target non-dataset resources.
    non_dataset = _execute(ops, "flag", human, request_id="bad-1", expected_revision=0,
                           data={"project_slug": "proj-a", "source_resource": "projects",
                                 "record_id": "proj-a"})
    assert non_dataset["ok"] is False and non_dataset["status"] == 422
    # Agent with annotations write and source read but no project grant is rejected.
    no_project = _principal("agent:no-project", "agent", "annotations", "dataset.orders")
    no_proj = _execute(ops, "note", no_project, request_id="no-proj", expected_revision=1,
                       data={**loc, "note": "越权"})
    assert no_proj["ok"] is False and no_proj["status"] == 403

    # Authorized reader sees the annotation.
    rows = _read(ops, reader, project_slug="proj-a")
    assert len(rows) == 1 and rows[0]["note"] == "受保护备注"
    assert "受保护备注" in json.dumps(rows, ensure_ascii=False)

    # Revoking dataset access makes direct source queries forbidden and hides the row.
    revoked_source = _principal("agent:reader", "agent", "annotations", "project:proj-a",
                                 permissions=("read",))
    direct = ops.execute("annotations", {"operation": "read", "data": {
        "project_slug": "proj-a", "source_resource": "dataset.orders", "record_id": record_id,
    }}, revoked_source)
    assert direct["ok"] is False and direct["status"] == 403
    assert _read(ops, revoked_source, project_slug="proj-a") == []
    assert _read(ops, revoked_source, project_slug="proj-a", include_cleared=True) == []

    # Revoking project visibility also hides old summaries and notes.
    revoked_project = _principal("agent:reader", "agent", "annotations", "dataset.orders",
                                 permissions=("read",))
    explicit = ops.execute("annotations", {"operation": "read", "data": {"project_slug": "proj-a"}},
                           revoked_project)
    assert explicit["ok"] is False and explicit["status"] == 403
    broad = ops.execute("annotations", {"operation": "read"}, revoked_project)
    assert broad["ok"] is True and broad["data"]["records"] == []

    # Source remains untouched by denied writes.
    record = store.read("orders", record_id=record_id, view="full")["data"]
    assert record["fields"]["note"] == "原始正文内容"


def test_c1_batch_query_per_source_and_dedupe(tmp_path: Path):
    env, store, ops, record_id = _workspace(tmp_path)
    writer = _writer()
    loc = _locator(record_id=record_id)
    _execute(ops, "flag", writer, request_id="batch-1", expected_revision=0,
             data={**loc, "note": "批量读取"})
    res = ops.execute("annotations", {"operation": "read", "data": {
        "project_slug": "proj-a",
        "sources": [{"resource": "dataset.orders", "record_ids": [record_id]}],
    }}, writer)
    assert res["ok"] is True
    rows = res["data"]["records"]
    assert len(rows) == 1 and rows[0]["id"].startswith("ann-")
    # Missing record id in visible batch returns nothing.
    none = ops.execute("annotations", {"operation": "read", "data": {
        "project_slug": "proj-a",
        "sources": [{"resource": "dataset.orders", "record_ids": ["rec-9999"]}],
    }}, writer)
    assert none["ok"] is True and none["data"]["records"] == []


def test_c2_http_session_actor_and_annotation_operations(tmp_path: Path):
    env, store, ops, record_id = _workspace(tmp_path)
    loc = _locator(record_id=record_id)

    async def run_http():
        async with env.app.router.lifespan_context(env.app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=env.app), base_url="http://localhost"
            ) as client:
                write_headers = {"Authorization": f"Bearer {env.tokens['write']}"}
                read_headers = {"Authorization": f"Bearer {env.tokens['read']}"}

                session_write = (await client.get("/api/v1/session", headers=write_headers)).json()
                assert session_write["role"] == "write"
                assert session_write["principal_id"] == "legacy:writer"
                assert session_write["principal_kind"] == "agent"
                assert session_write["can_read_annotations"] is True
                assert session_write["can_write_annotations"] is True

                session_read = (await client.get("/api/v1/session", headers=read_headers)).json()
                assert session_read["principal_id"] == "legacy:reader"
                assert session_read["can_read_annotations"] is True
                assert session_read["can_write_annotations"] is False

                # Write through the same POST operations endpoint used by the SPA.
                created = await client.post(
                    "/api/v1/data/annotations/operations",
                    headers=write_headers,
                    json={
                        "operation": "flag",
                        "request_id": "http-flag-1",
                        "expected_revision": 0,
                        "data": {
                            "project_slug": "proj-a",
                            "source_resource": "dataset.orders",
                            "record_id": record_id,
                            "note": "页面备注",
                        },
                    },
                )
                assert created.status_code == 200
                created_body = created.json()
                assert created_body["ok"] is True
                assert created_body["data"]["flagged"] is True
                assert created_body["data"]["note"] == "页面备注"

                # Batch read with author filter as sent by useAnnotations.
                read = await client.post(
                    "/api/v1/data/annotations/operations",
                    headers=read_headers,
                    json={"operation": "read", "data": {
                        "project_slug": "proj-a",
                        "sources": [{"source_resource": "dataset.orders", "record_ids": [record_id]}],
                        "include_inactive": True,
                    }},
                )
                assert read.status_code == 200
                records = read.json()["data"]["records"]
                assert len(records) == 1 and records[0]["note"] == "页面备注"

                denied = await client.post(
                    "/api/v1/data/annotations/operations",
                    headers=read_headers,
                    json={
                        "operation": "note",
                        "request_id": "http-note-denied",
                        "expected_revision": 1,
                        "data": {
                            "project_slug": "proj-a",
                            "source_resource": "dataset.orders",
                            "record_id": record_id,
                            "note": "越权修改",
                        },
                    },
                )
                assert denied.status_code == 403
                assert denied.json().get("ok") is not True

    asyncio.run(run_http())
    rows = _read(ops, _writer(), project_slug="proj-a", record_id=record_id)
    assert len(rows) == 1 and rows[0]["note"] == "页面备注" and rows[0]["flagged"] is True
