"""Isolated acceptance checks for versioned built-in business operations."""
from __future__ import annotations

import json
from pathlib import Path

import asyncio
import httpx
import pytest

from loomind_bench.config import AuthConfig, load_config
from loomind_bench.core.connections import ConnectionConflict
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal, principal_for_role
from loomind_bench.core.operations import OperationService
from loomind_bench.seed import seed_from_json
from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server


ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "phase-c.sqlite")
    cfg.config_file = str(tmp_path / "site.json")
    db = LoomindDB(tmp_path / "phase-c.sqlite", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    principal = principal_for_role("write", "open")
    assert principal is not None
    return db, OperationService(db), principal


def _op(service, principal, resource, operation, *, id=None, slug=None,
        expected_revision=None, request_id, data=None):
    request = {"operation": operation, "request_id": request_id}
    if id is not None:
        request["id"] = id
    if slug is not None:
        request["slug"] = slug
    if expected_revision is not None:
        request["expected_revision"] = expected_revision
    if data is not None:
        request["data"] = data
    return service.execute(resource, request, principal)


def test_ideas_preserve_omitted_fields_and_notes_keep_original_ids(tmp_path: Path):
    db, service, principal = _workspace(tmp_path)
    created = _op(service, principal, "ideas", "create", request_id="idea-create", data={
        "title": "分阶段想法", "body": "先保留完整正文，再补充笔记。", "stage_code": "proposal",
    })
    assert created["ok"] and created["revision"] == 1
    slug = created["id"]
    note = _op(service, principal, "ideas", "add_note", id=slug,
               expected_revision=created["revision"], request_id="idea-note",
               data={"text": "只追加一条笔记"})
    note_id = note["data"]["id"]
    assert note["idea_revision"] == 2
    updated = _op(service, principal, "ideas", "update", id=slug,
                   expected_revision=note["idea_revision"], request_id="idea-update",
                   data={"title": "改标题但保留 slug"})
    assert updated["id"] == slug
    assert updated["data"]["body"] == "先保留完整正文，再补充笔记。"
    current_note = _op(service, principal, "ideas", "read", id=slug, request_id=None)
    assert current_note["data"]["notes"][0]["id"] == note_id
    assert current_note["data"]["notes"][0]["text"] == "只追加一条笔记"
    changed_note = _op(service, principal, "ideas", "update_note", id=slug,
                       expected_revision=1, request_id="note-update",
                       data={"note_id": note_id, "text": "修订笔记"})
    assert changed_note["revision"] == 2
    assert changed_note["data"]["source"] == "open"
    archived = _op(service, principal, "ideas", "archive", id=slug,
                    expected_revision=changed_note["idea_revision"], request_id="idea-archive")
    assert archived["data"]["shelved"] == 1
    assert next(idea for idea in db.list_ideas() if idea["slug"] == slug)["shelved"] == 1


def test_decision_transitions_keep_blocking_truth_and_confirmation(tmp_path: Path):
    db, service, principal = _workspace(tmp_path)
    created = _op(service, principal, "decisions", "create", request_id="decision-create", data={
        "question": "选择发布窗口？", "options": ["周一", "周二"],
        "project_slug": "atlas-core", "blocking": True,
    })
    decision_id = created["id"]
    blocked_claim = _op(service, principal, "claims", "claim", slug="atlas-core",
                        expected_revision=0, request_id="blocked-claim", data={})
    assert blocked_claim["reason"] == "blocked"
    missing_confirmation = _op(service, principal, "decisions", "resolve", id=decision_id,
                               expected_revision=1, request_id="resolve-missing",
                               data={"resolution": "周一"})
    assert missing_confirmation["reason"] == "validation_failed"
    resolved = _op(service, principal, "decisions", "resolve", id=decision_id,
                   expected_revision=1, request_id="resolve-ok",
                   data={"resolution": "周一", "confirmation": "负责人确认"})
    assert resolved["data"]["status"] == "resolved"
    assert resolved["data"]["resolution_evidence"] == "负责人确认"
    claimed = _op(service, principal, "claims", "claim", slug="atlas-core",
                  expected_revision=0, request_id="claim-after-resolution", data={})
    assert claimed["ok"]
    reopened = _op(service, principal, "decisions", "reopen", id=decision_id,
                   expected_revision=resolved["revision"], request_id="reopen-decision")
    assert reopened["data"]["status"] == "open"
    assert db.get_status()["claimed"]


def test_claim_owner_and_admin_override_are_distinct_permissions(tmp_path: Path):
    _, service, _ = _workspace(tmp_path)
    agent_a = Principal("agent:a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "mcp", "a")
    agent_b = Principal("agent:b", "agent", frozenset({"read", "write"}), frozenset({"*"}), "mcp", "b")
    human = principal_for_role("write", "cookie")
    assert human is not None
    claim = _op(service, agent_a, "claims", "claim", slug="atlas-core", expected_revision=0,
                request_id="agent-a-claim", data={})
    assert claim["ok"]
    other_release = _op(service, agent_b, "claims", "release", slug="atlas-core",
                        expected_revision=claim["revision"], request_id="agent-b-release")
    assert other_release["reason"] == "held_by_other"
    non_admin_override = _op(service, agent_b, "claims", "override_release", slug="atlas-core",
                             expected_revision=claim["revision"], request_id="agent-b-override")
    assert non_admin_override["reason"] == "forbidden"
    override = _op(service, human, "claims", "override_release", slug="atlas-core",
                   expected_revision=claim["revision"], request_id="human-override")
    assert override["ok"] and override["data"]["active"] is False


def test_schedules_actions_and_project_archive_keep_identity_and_versions(tmp_path: Path):
    db, service, principal = _workspace(tmp_path)
    schedule_read = _op(service, principal, "schedules", "read", request_id=None)
    revision = schedule_read["revision"]
    first = _op(service, principal, "schedules", "create", expected_revision=revision,
                request_id="schedule-one", data={"date": "2026-12-07", "title": "Review",
                                                  "time": "10:30", "note": "bring notes"})
    assert first.get("ok"), first
    second = _op(service, principal, "schedules", "create", expected_revision=first["revision"],
                 request_id="schedule-two", data={"date": "2026-12-07", "title": "Review"})
    assert first["id"] != second["id"]
    moved = _op(service, principal, "schedules", "update", id=first["id"],
                expected_revision=second["revision"], request_id="schedule-move",
                data={"date": "2026-12-08"})
    assert moved["data"]["id"] == first["id"]
    assert moved["data"]["title"] == "Review"
    cancelled = _op(service, principal, "schedules", "cancel", id=first["id"],
                    expected_revision=moved["revision"], request_id="schedule-cancel")
    assert cancelled["data"]["status"] == "cancelled"
    assert cancelled["data"]["source"] == "open"

    action = _op(service, principal, "actions", "create", request_id="action-create",
                 data={"title": "核对项目详情", "project_slug": "atlas-core"})
    completed = _op(service, principal, "actions", "complete", id=action["id"],
                     expected_revision=action["revision"], request_id="action-complete")
    assert completed["data"]["status"] == "completed"

    project = _op(service, principal, "projects", "read", slug="atlas-core", request_id=None)
    details = _op(service, principal, "projects", "detail_update", slug="atlas-core",
                  expected_revision=project["revision"], request_id="project-details",
                  data={"blocks": {"delivery": {"state": "ready"}},
                        "issues": [{"title": "待复核"}], "resources": [{"title": "规范"}]})
    assert details["data"]["issues"][0]["id"] == "issue-0001"
    assert details["data"]["resources"][0]["id"] == "resource-0001"
    detail_removed = _op(service, principal, "projects", "detail_delete", slug="atlas-core",
                         expected_revision=details["revision"], request_id="detail-delete-issue",
                         data={"collection": "issues", "id": "issue-0001"})
    assert detail_removed["data"]["issues"] == []
    archived = _op(service, principal, "projects", "archive", slug="atlas-core",
                   expected_revision=detail_removed["revision"], request_id="project-archive")
    assert archived["data"]["extra"]["archived"] is True
    assert all(item["slug"] != "atlas-core" for item in db.get_status()["available"])
    denied = _op(service, principal, "claims", "claim", slug="atlas-core",
                 expected_revision=0, request_id="archived-claim", data={})
    assert denied["reason"] == "project_archived"


def test_startup_migration_assigns_schedule_ids_once(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "legacy.sqlite")
    db = LoomindDB(tmp_path / "legacy.sqlite", cfg)
    db.set_kv("schedule", {"items": [
        {"date": "2026-12-07", "title": "同名"},
        {"date": "2026-12-07", "title": "同名"},
    ]})
    db.init_schema()
    first = db.get_kv("schedule", {})["items"]
    db.init_schema()
    second = db.get_kv("schedule", {})["items"]
    assert [item["id"] for item in first] == ["schedule-0001", "schedule-0002"]
    assert [item["id"] for item in second] == [item["id"] for item in first]
    assert all(item["status"] == "scheduled" and item["source"] == "legacy" for item in second)


def test_collector_receipt_survives_report_history_cleanup_and_detects_reuse(tmp_path: Path):
    db, _, _ = _workspace(tmp_path)
    body = {"report_id": "stable-report", "payload": {"value": 1}, "status": "ok"}
    first = db.ingest_plugin("demo-collector", **body, principal_id="collector:demo-collector")
    with db._connect() as conn:
        conn.execute("DELETE FROM plugin_reports WHERE plugin_id='demo-collector'")
    retry = db.ingest_plugin("demo-collector", **body, principal_id="collector:demo-collector")
    assert retry["duplicate"] is True
    with pytest.raises(ConnectionConflict, match="different content"):
        db.ingest_plugin("demo-collector", report_id="stable-report", payload={"value": 2},
                         status="ok", principal_id="collector:demo-collector")
    assert first["duplicate"] is False


def test_collector_token_is_scoped_to_one_ingest_resource(tmp_path: Path):
    from loomind_bench.web.server import create_app

    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "collector-auth.sqlite")
    cfg.config_file = str(tmp_path / "site.json")
    cfg.auth = AuthConfig(enabled=True, read_token="reader", write_token="owner",
                          collector_tokens={"sample": "sample-secret"})
    db = LoomindDB(tmp_path / "collector-auth.sqlite", cfg)
    db.register_plugin("sample", {"schema_version": "1.0", "name": "Sample", "sources": [
        {"id": "sample-source", "name": "Sample source"},
    ]})
    app = create_app(cfg, db)

    async def request(method, path, token, body=None):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers={"Authorization": "Bearer " + token}, json=body)

    payload = {"report_id": "sample-1", "status": "ok", "payload": {"value": 1},
               "source_results": [{"source_id": "sample-source", "status": "ok", "count": 1}]}
    accepted = asyncio.run(request("POST", "/api/v1/ingest/sample", "sample-secret", payload))
    assert accepted.status_code == 200, accepted.text
    wrong_plugin = asyncio.run(request("POST", "/api/v1/ingest/another", "sample-secret", payload))
    assert wrong_plugin.status_code == 403
    cannot_register = asyncio.run(request("POST", "/api/v1/plugins/sample/register", "sample-secret", {
        "schema_version": "1.0", "name": "replacement", "sources": [],
    }))
    assert cannot_register.status_code == 401
    business_write = asyncio.run(request("POST", "/api/v1/data/projects/operations", "sample-secret", {
        "operation": "progress", "slug": "atlas-core", "text": "collector cannot mutate project",
        "expected_revision": 1, "request_id": "collector-business-write",
    }))
    assert business_write.status_code == 401


def test_legacy_http_and_mcp_writes_delegate_to_business_operations(tmp_path: Path):
    from loomind_bench.web.server import create_app

    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "legacy-adapters.sqlite")
    cfg.config_file = str(tmp_path / "site.json")
    db = LoomindDB(tmp_path / "legacy-adapters.sqlite", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    app = create_app(cfg, db)

    async def http_post(path, body):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(path, json=body)

    claim = asyncio.run(http_post("/api/v1/claim", {"slug": "atlas-core", "note": "compat"}))
    assert claim.status_code == 200, claim.text
    assert claim.json()["resource"] == "claims"
    progress = asyncio.run(http_post("/api/v1/progress", {
        "slug": "atlas-core", "text": "旧进度入口写入共享操作服务", "release": True,
    }))
    assert progress.status_code == 200, progress.text
    assert progress.json()["released"] is True
    claim_again = asyncio.run(http_post("/api/v1/claim", {"slug": "atlas-core", "note": "compat release"}))
    assert claim_again.status_code == 200, claim_again.text
    released = asyncio.run(http_post("/api/v1/release", {"slug": "atlas-core"}))
    assert released.status_code == 200, released.text

    idea = asyncio.run(http_post("/api/v1/ideas", {
        "title": "兼容路径想法", "stage": "方案", "body": "旧接口仍经统一服务写入。",
    }))
    assert idea.status_code == 200, idea.text
    assert idea.json()["resource"] == "ideas"
    decision = asyncio.run(http_post("/api/v1/decisions", {
        "question": "旧接口创建的待决？", "options": ["保留", "调整"],
        "project": "atlas-core", "blocking": False,
    }))
    assert decision.status_code == 200, decision.text
    assert decision.json()["resource"] == "decisions"

    principal = principal_for_role("write", "open")
    assert principal is not None
    mcp = create_mcp_server(db, cfg)
    async def call_legacy_schedule():
        token = auth_principal_var.set(principal)
        try:
            first = await mcp.call_tool("loomind_schedule", {
                "date": "2026-12-07", "title": "旧工具日程", "time": "09:15",
            })
            second = await mcp.call_tool("loomind_schedule", {
                "date": "2026-12-07", "title": "旧工具日程", "time": "10:15",
            })
            def payload(result):
                if isinstance(result, tuple):
                    return result[1]["result"]
                return json.loads(result.content[0].text)
            return payload(first), payload(second)
        finally:
            auth_principal_var.reset(token)
    first, second = asyncio.run(call_legacy_schedule())
    assert first["ok"] and second["ok"]
    assert first["id"] == second["id"]
    assert second["data"]["time"] == "10:15"

