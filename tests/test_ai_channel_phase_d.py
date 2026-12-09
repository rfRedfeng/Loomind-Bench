"""Isolated checks for context snapshots, page versions and observability reads."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from loomind_bench.config import AuthConfig, load_config
from loomind_bench.core.business_ops.observability import usage_snapshot
from loomind_bench.core.context_snapshot import build_context
from loomind_bench.core.db import LoomindDB, iso_from_ts
from loomind_bench.core.identity import Principal, principal_for_role
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_store import PageStore
from loomind_bench.seed import seed_from_json
from loomind_bench.web.server import create_app
from loomind_bench.web.viewmodels import build_calendar_viewmodel


ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "phase-d.sqlite")
    cfg.config_file = str(tmp_path / "site.json")
    cfg.auth = AuthConfig(enabled=True, read_token="reader", write_token="writer")
    db = LoomindDB(tmp_path / "phase-d.sqlite", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    pages = PageStore(db, tmp_path / "pages")
    return cfg, db, pages


def test_context_respects_resource_grants_and_paginates_full_records(tmp_path: Path):
    _, db, pages = _workspace(tmp_path)
    writer = principal_for_role("write", "open")
    assert writer is not None
    service = OperationService(db, pages)
    created = [service.execute("custom.reading", {
        "operation": "create", "collection": "/records", "request_id": f"reading-{i}",
        "data": {"title": f"读物 {i}", "note": f"原始笔记 {i}"},
    }, writer) for i in range(3)]
    assert all(item["ok"] for item in created)

    scoped = Principal("agent:ideas", "agent", frozenset({"read"}),
                       frozenset({"ideas"}), "bearer", "ideas-agent")
    scoped_context = build_context(db, pages, scoped, mode="full")
    assert scoped_context["authorization"]["resource_ids"] == ["ideas"]
    assert set(scoped_context["resources"]) == {"ideas"}
    assert "pages" not in scoped_context

    context = build_context(db, pages, writer, mode="full", resource_id="custom.reading",
                            offset=1, limit=1)
    result = context["resources"]["custom.reading"]
    assert result["pagination"] == {"offset": 1, "limit": 1, "total": 3, "next_offset": 2}
    assert result["data"]["records"][0]["note"] == "原始笔记 1"


def test_pages_catalog_has_source_and_revision_without_paths(tmp_path: Path):
    _, db, pages = _workspace(tmp_path)
    principal = principal_for_role("read", "bearer")
    assert principal is not None
    result = OperationService(db, pages).execute("pages", {"operation": "read"}, principal)
    assert result["ok"]
    project_page = next(item for item in result["data"]["records"] if item["id"] == "projects")
    assert project_page["source"] == "builtin"
    assert project_page["definition_revision"]
    assert project_page["layout_revision"] is not None
    assert project_page["data_sources"]
    assert "path" not in project_page


def test_usage_snapshot_distinguishes_empty_failed_and_stale(tmp_path: Path):
    cfg, db, _ = _workspace(tmp_path)
    assert usage_snapshot(db)["health"] == "empty"
    now = datetime.now().astimezone()
    timestamp = now.isoformat(timespec="seconds")
    db.ingest_plugin(cfg.usage_plugin_id, {"totals": {"tokens": 42}, "days": {}},
                     report_id="usage-ok", collected_at=timestamp, data_at=timestamp)
    healthy = usage_snapshot(db)
    assert healthy["health"] == "ok"
    assert healthy["raw"]["totals"]["tokens"] == 42
    db.ingest_plugin(cfg.usage_plugin_id, {}, status="failed", error="collector offline",
                     report_id="usage-failed", collected_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    failed = usage_snapshot(db)
    assert failed["health"] == "failed"
    assert failed["retained_snapshot"] is True
    assert failed["raw"]["totals"]["tokens"] == 42

    with db._connect() as conn:
        old = iso_from_ts(datetime.now().timestamp() - 2 * 86400)
        conn.execute("UPDATE plugin_runtime SET collection_status='ok',report_status='ok',error='',data_at=? WHERE plugin_id=?",
                     (old, cfg.usage_plugin_id))
    stale = usage_snapshot(db)
    assert stale["health"] == "stale"
    assert stale["retained_snapshot"] is True


@pytest.mark.parametrize("mode", ["summary", "full"])
def test_context_filters_nested_secrets_and_preserves_usage_projection(tmp_path: Path, mode: str):
    cfg, db, pages = _workspace(tmp_path)
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    db.ingest_plugin(cfg.usage_plugin_id, {
        "totals": {"tokens": 42, "Api_Key": "private-total-marker"},
        "days": {"2026-12-09": {"tokens": 42}},
        "sources": [{"key": "synthetic", "name": "Synthetic source", "tokens": 42,
                     "credentials": {"token": "private-source-marker"}}],
        "details": [{"note": "Public detail", "db_path": "private-path-marker"}],
        "authorization": "private-auth-marker",
    }, report_id="sensitive-context", collected_at=timestamp, data_at=timestamp)
    principal = principal_for_role("read", "bearer")
    assert principal is not None

    result = build_context(db, pages, principal, mode=mode, resource_id="usage")["resources"]["usage"]
    serialized = json.dumps(result)
    assert "private-" not in serialized
    assert result["revision"] is None
    assert result["as_of"]
    assert result["data"]["plugin_id"] == cfg.usage_plugin_id
    if mode == "summary":
        assert "raw" not in result["data"]
        assert result["data"]["raw_summary"]["totals"] == {"tokens": 42}
        assert result["data"]["raw_summary"]["days_count"] == 1
        assert result["data"]["raw_summary"]["sources"] == [
            {"key": "synthetic", "name": "Synthetic source", "tokens": 42},
        ]
    else:
        assert result["data"]["raw"]["totals"] == {"tokens": 42}
        assert result["data"]["raw"]["details"] == [{"note": "Public detail"}]
        assert result["data"]["raw"]["sources"][0]["name"] == "Synthetic source"


def test_context_json_and_text_routes_filter_secrets_and_preserve_spa(tmp_path: Path):
    cfg, db, _ = _workspace(tmp_path)
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    db.ingest_plugin(cfg.usage_plugin_id, {
        "totals": {"tokens": 42, "secret": "private-http-marker"},
        "details": [{"note": "Public HTTP detail", "access_key": "private-nested-marker"}],
    }, report_id="sensitive-http-context", collected_at=timestamp, data_at=timestamp)
    app = create_app(cfg, db)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            for path, content_type in (
                ("/api/v1/context?mode=summary&resource=usage", "application/json"),
                ("/api/v1/context?mode=full&resource=usage", "application/json"),
                ("/llms.txt?resource=usage", "text/plain"),
                ("/llms-full.txt?resource=usage", "text/plain"),
            ):
                assert (await client.get(path)).status_code == 401
                response = await client.get(path, headers={"Authorization": "Bearer reader"})
                assert response.status_code == 200, response.text
                assert response.headers["content-type"].startswith(content_type)
                assert "private-" not in response.text
                assert "42" in response.text
                assert "<!doctype html" not in response.text.lower()
                if "mode=full" in path or path.startswith("/llms-full.txt"):
                    assert "Public HTTP detail" in response.text
            response = await client.get("/projects")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert 'id="root"' in response.text

    asyncio.run(exercise())


def test_context_http_auth_full_schedule_details_and_summary_text(tmp_path: Path):
    cfg, db, pages = _workspace(tmp_path)
    writer = principal_for_role("write", "open")
    assert writer is not None
    service = OperationService(db, pages)
    before = service.execute("schedules", {"operation": "read"}, writer)
    created = service.execute("schedules", {
        "operation": "create", "expected_revision": before["revision"],
        "request_id": "phase-d-schedule", "data": {
            "date": "2026-12-09", "time": "09:30", "timezone": "Asia/Shanghai",
            "title": "阶段 D 核对", "note": "保留原始备注", 
        },
    }, writer)
    assert created["ok"]
    app = create_app(cfg, db)

    async def request(path: str, token: str | None = None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            return await client.get(path, headers=headers)

    async def exercise():
        assert (await request("/api/v1/context?mode=full")).status_code == 401
        full = await request("/api/v1/context?mode=full&resource=schedules", "reader")
        assert full.status_code == 200, full.text
        record = next(item for item in full.json()["resources"]["schedules"]["data"]["items"]
                      if item["id"] == created["id"])
        assert record["note"] == "保留原始备注"
        assert record["timezone"] == "Asia/Shanghai"
        assert record["source"] == "open"
        summary = await request("/llms.txt", "reader")
        assert summary.status_code == 200
        assert "Scope: authenticated principal grants only." in summary.text
        assert (await request("/llms-full.txt", "reader")).status_code == 200

    asyncio.run(exercise())


def test_calendar_projection_keeps_schedule_details_and_hides_cancelled():
    view = build_calendar_viewmodel([], {"items": [
        {"id": "schedule-0001", "date": "2026-12-09", "time": "09:30",
         "timezone": "Asia/Shanghai", "title": "复核", "note": "需要带材料",
         "status": "scheduled", "source": "open"},
        {"id": "schedule-0002", "date": "2026-12-09", "title": "取消的事件",
         "status": "cancelled", "source": "legacy"},
    ]})
    detail = next(item for item in view["details"] if item["id"] == "schedule-0001")
    assert detail["note"] == "需要带材料"
    assert detail["timezone"] == "Asia/Shanghai"
    assert detail["date"] == "2026-12-09"
    assert len(view["details"]) == 1
