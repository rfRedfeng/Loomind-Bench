"""R4.1-A acceptance tests: project organization rules maintenance and authorized discovery."""
from __future__ import annotations

import asyncio
import io
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.config import AgentCredential
from loomind_bench.core.builder import BuilderError
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.sdk import Client, OperationError
from tests.r3_fixtures import build_r3_workspace_alpha


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _seed_project(env, slug: str, name: str) -> None:
    with sqlite3.connect(env.cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO projects (slug, name, updated_at, revision) VALUES (?, ?, ?, 1)",
            (slug, name, "2026-12-23T10:00:00+08:00"),
        )


def _project_workspace(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=False)
    _seed_project(env, "demo-proj", "演示项目")
    _seed_project(env, "other-proj", "其他项目")

    store = DatasetStore(env.builder.datasets_dir)
    store.create_dataset({
        "id": "orders_demo",
        "label": "订单",
        "project_slug": "demo-proj",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "status", "type": "text"},
            {"id": "owner", "type": "text"},
        ],
    })
    store.create(
        "orders_demo",
        {"title": "首单", "status": "todo", "owner": "alice"},
        principal_id="seed",
        request_id="demo-order-1",
    )
    store.create_dataset({
        "id": "archive_demo",
        "label": "归档",
        "project_slug": "demo-proj",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "note", "type": "text"},
        ],
    })
    store.create_dataset({
        "id": "foreign_demo",
        "label": "别项目的表",
        "project_slug": "other-proj",
        "fields": [{"id": "title", "type": "text", "role": "title", "required": True}],
    })

    spec = {
        "id": "demo-workbench",
        "label": "演示工作台",
        "purpose": "项目协作",
        "project_slug": "demo-proj",
        "views": [
            {
                "id": "orders",
                "type": "RecordTable",
                "heading": "订单",
                "source": "dataset.orders_demo",
                "columns": ["title", "status", "owner"],
                "actions": ["create", "update", "delete"],
            },
            {
                "id": "archive",
                "type": "RecordTable",
                "heading": "归档",
                "source": "dataset.archive_demo",
                "columns": ["title", "note"],
                "actions": [],
            },
        ],
    }
    writer = env.principals["write"]
    preview = env.builder.preview(spec, writer)
    published = env.builder.publish(preview["plan_id"], "r4-a-app", writer)
    assert published["ok"] is True
    return env, store


def _definition(*, include_archive: bool = True) -> dict:
    areas = [
        {
            "id": "orders",
            "label": "订单处理",
            "purpose": "查看和处理当前订单",
            "app": "demo-workbench",
            "view": "orders",
            "resource": "dataset.orders_demo",
            "match_by": ["title", "status", "owner"],
            "sync": {"create": True, "update": True, "delete": True},
        },
        {
            "id": "archive",
            "label": "归档记录",
            "purpose": "只读查看历史归档",
            "app": "demo-workbench",
            "view": "archive",
            "resource": "dataset.archive_demo",
            "match_by": ["title"],
            "sync": {"create": False, "update": False, "delete": False},
        },
    ]
    if not include_archive:
        areas = areas[:1]
    return {
        "version": 1,
        "project_slug": "demo-proj",
        "purpose": "围绕演示项目组织订单与归档区域",
        "areas": areas,
        "sync_rules": {"default": "explicit", "conflict": "server_wins"},
    }


def _update(env, definition: dict, *, expected_revision: int, request_id: str, principal=None, wrapped: bool = False):
    ops = OperationService(env.db, env.pages)
    data = {"organization": definition} if wrapped else definition
    return ops.execute(
        "projects",
        {
            "operation": "organization_update",
            "slug": "demo-proj",
            "expected_revision": expected_revision,
            "request_id": request_id,
            "data": data,
        },
        principal or env.principals["human"],
    )


def _principal(*grants: str, permissions=("read",)) -> Principal:
    return Principal(
        "agent:r4-scoped",
        "agent",
        frozenset(permissions),
        frozenset(grants),
        "bearer",
    )


def _human(*grants: str, permissions=("read", "write")) -> Principal:
    return Principal(
        "human:r4-org-admin",
        "human",
        frozenset(permissions),
        frozenset(grants),
        "cookie",
    )


def test_a1_organization_update_validation_idempotency_revision_and_preserves_rules(tmp_path: Path):
    env, _ = _project_workspace(tmp_path)

    # Missing fields / malformed areas rejected without touching the project.
    bad = _update(env, {"version": 1, "purpose": "x"}, expected_revision=1, request_id="bad-1")
    assert bad["ok"] is False and bad["reason"] == "validation_failed" and bad["status"] == 422

    # Ownership mismatch is rejected before writing.
    mismatch = _definition()
    mismatch["areas"][0]["resource"] = "dataset.foreign_demo"
    mismatch["areas"][0]["match_by"] = ["title"]
    foreign = _update(env, mismatch, expected_revision=1, request_id="bad-foreign")
    assert foreign["ok"] is False and foreign["status"] == 409

    # A real View whose source differs from the area resource is rejected.
    wrong_mapping = _definition()
    wrong_mapping["areas"][0]["view"] = "orders"
    wrong_mapping["areas"][0]["resource"] = "dataset.archive_demo"
    wrong_mapping["areas"][0]["match_by"] = ["title"]
    mapping = _update(env, wrong_mapping, expected_revision=1, request_id="bad-mapping")
    assert mapping["ok"] is False and mapping["status"] == 422 and mapping["reason"] == "mapping_mismatch"

    # A project-scoped writer (no global projects grant) can maintain its own project.
    scoped_writer = _human("project:demo-proj")
    saved = _update(env, _definition(), expected_revision=1, request_id="org-save-1", principal=scoped_writer, wrapped=True)
    assert saved["ok"] is True
    assert saved["changed"] is True
    assert saved["revision"] == 2
    assert saved["organization_revision"] == 1
    assert saved["organization"]["project_slug"] == "demo-proj"
    assert len(saved["organization"]["areas"]) == 2
    assert saved["data"]["extra"]["organization"]["revision"] == 1

    # Retry with the same request_id is idempotent and does not bump revisions again.
    retry = _update(env, _definition(), expected_revision=1, request_id="org-save-1", principal=scoped_writer, wrapped=True)
    assert retry["ok"] is True
    assert retry["organization_revision"] == 1

    # Stale expected revision is rejected with current revisions.
    stale = _update(env, _definition(include_archive=False), expected_revision=1, request_id="org-stale")
    assert stale["ok"] is False and stale["status"] == 409 and stale["reason"] == "revision_conflict"
    assert stale["current_revision"] == 2
    assert stale["organization_revision"] == 1

    # A no-op update does not create a new organization revision.
    same = _update(env, _definition(), expected_revision=2, request_id="org-same")
    assert same["ok"] is True and same["changed"] is False
    assert same["organization_revision"] == 1 and same["revision"] == 2

    # Ordinary project updates preserve managed organization rules.
    ops = OperationService(env.db, env.pages)
    ordinary = ops.execute(
        "projects",
        {
            "operation": "update",
            "slug": "demo-proj",
            "expected_revision": 2,
            "request_id": "ordinary-update",
            "data": {"name": "演示项目（改名）", "extra": {"note": "keep"}},
        },
        env.principals["human"],
    )
    assert ordinary["ok"] is True
    assert ordinary["revision"] == 3
    assert ordinary["data"]["extra"]["organization"]["revision"] == 1
    # Writing extra.organization through generic update remains forbidden.
    generic = ops.execute(
        "projects",
        {
            "operation": "update",
            "slug": "demo-proj",
            "expected_revision": 3,
            "request_id": "generic-org-write",
            "data": {"extra": {"organization": {"version": 1}}},
        },
        env.principals["human"],
    )
    assert generic["ok"] is False and generic["status"] == 422

    # Update only purpose/areas -> organization revision increments; stale version still rejected.
    changed_def = _definition(include_archive=False)
    changed_def["purpose"] = "只保留订单区域"
    changed = _update(env, changed_def, expected_revision=3, request_id="org-save-2")
    assert changed["ok"] is True and changed["changed"] is True
    assert changed["revision"] == 4 and changed["organization_revision"] == 2
    assert len(changed["organization"]["areas"]) == 1

    # Unauthorized principal cannot update.
    denied = _update(env, changed_def, expected_revision=4, request_id="org-denied", principal=_principal("dataset.orders_demo"))
    assert denied["ok"] is False and denied["status"] == 403


def test_a2_project_discovery_visibility_missing_rules_revocation_and_versioning(tmp_path: Path):
    env, _ = _project_workspace(tmp_path)
    saved = _update(env, _definition(), expected_revision=1, request_id="discover-seed")
    org_revision = saved["organization_revision"]
    assert org_revision == 1

    scoped_orders = _principal("project:demo-proj", "dataset.orders_demo")
    writer = env.principals["write"]

    # Missing rules: authorized principal gets build-rule entry; editing project also blocked from bypass.
    _seed_project(env, "empty-proj", "空项目")
    no_rules = env.builder.discover(_principal("project:empty-proj"), view="project", project_slug="empty-proj")
    assert no_rules["ok"] is True
    assert no_rules["organization"] is None
    assert no_rules["status"] == "organization_missing"
    assert no_rules["visible_areas"] == []
    assert no_rules["setup"]["operation"] == "organization_update"

    # Project exists with rules but caller has no grant: forbidden, never treated as rebuild candidate.
    with pytest.raises(BuilderError) as forbidden:
        env.builder.discover(_principal("dataset.unrelated"), view="project", project_slug="demo-proj")
    assert forbidden.value.status == 403
    # Unknown project: not found.
    with pytest.raises(BuilderError) as missing:
        env.builder.discover(writer, view="project", project_slug="no-such-project")
    assert missing.value.status == 404

    # Scoped discovery returns only readable areas; no unauthorized archive leakage.
    full = env.builder.discover(writer, view="project", project_slug="demo-proj")
    assert full["ok"] is True
    assert full["organization"]["revision"] == 1
    assert {a["id"] for a in full["visible_areas"]} == {"orders", "archive"}
    assert full["authorization_signature"]

    scoped = env.builder.discover(scoped_orders, view="project", project_slug="demo-proj")
    assert scoped["ok"] is True
    assert [a["id"] for a in scoped["visible_areas"]] == ["orders"]
    assert all(a["id"] != "archive" for a in scoped.get("areas", []))
    assert "dataset.archive_demo" not in json.dumps(scoped, ensure_ascii=False)
    assert scoped["visible_areas"][0]["app_info"]["id"] == "demo-workbench"
    assert scoped["operations"]

    # Slug omission resolves the only visible project.
    by_slug = env.builder.discover(scoped_orders, view="project")
    assert by_slug["project"]["slug"] == "demo-proj"

    # Known revision + matching authorization signature returns compact unchanged result.
    compact = env.builder.discover(
        scoped_orders,
        view="project",
        project_slug="demo-proj",
        known_revision=org_revision,
        known_authorization=scoped["authorization_signature"],
    )
    assert compact["ok"] is True and compact["unchanged"] is True
    assert compact["organization"]["revision"] == org_revision
    assert "visible_areas" not in compact

    # Revocation invalidates cached discovery: server recomputes and hides the dataset.
    revoked = Principal(
        "agent:r4-scoped", "agent", frozenset({"read"}),
        frozenset({"project:demo-proj"}), "bearer",
    )
    after_revoke = env.builder.discover(
        revoked,
        view="project",
        project_slug="demo-proj",
        known_revision=org_revision,
        known_authorization=scoped["authorization_signature"],
    )
    assert after_revoke.get("unchanged") is not True
    assert after_revoke["visible_areas"] == []
    assert "dataset.orders_demo" not in json.dumps(after_revoke, ensure_ascii=False)

    # Organization update changes rules_version and invalidates old known version.
    new_def = _definition()
    new_def["purpose"] = "调整后的项目组织说明"
    changed = _update(env, new_def, expected_revision=2, request_id="discover-update")
    assert changed["organization_revision"] == 2
    newer = env.builder.discover(
        writer,
        view="project",
        project_slug="demo-proj",
        known_revision=org_revision,
        known_authorization=full["authorization_signature"],
    )
    assert newer.get("unchanged") is not True
    assert newer["organization"]["revision"] == 2
    assert newer["rules_version"] == 2
    assert {a["id"] for a in newer["visible_areas"]} == {"orders", "archive"}

    # Ordinary project progress changes the project revision but not organization
    # rules, so a known-rule discovery remains compact and valid.
    ops = OperationService(env.db, env.pages)
    ordinary = ops.execute(
        "projects",
        {
            "operation": "update",
            "slug": "demo-proj",
            "expected_revision": 3,
            "request_id": "discover-progress",
            "data": {"extra": {"progress": "phase-2"}},
        },
        env.principals["human"],
    )
    assert ordinary["ok"] is True and ordinary["revision"] == 4
    assert ordinary["data"]["extra"]["organization"]["revision"] == 2
    still_compact = env.builder.discover(
        writer,
        view="project",
        project_slug="demo-proj",
        known_revision=2,
        known_authorization=newer["authorization_signature"],
    )
    assert still_compact["ok"] is True and still_compact["unchanged"] is True
    assert still_compact["organization"]["revision"] == 2
    assert still_compact["project"]["revision"] == 4

    # Legacy app discovery for unowned old projects remains readable.
    legacy = env.builder.discover(env.principals["write"])
    assert legacy["ok"] is True
    assert "datasets" in legacy and "components" in legacy


def test_a2_mcp_http_sdk_project_discovery_parity(tmp_path: Path):
    env, _ = _project_workspace(tmp_path)
    _update(env, _definition(), expected_revision=1, request_id="parity-seed")

    env.cfg.auth.agents = {
        **env.cfg.auth.agents,
        "r4_proj": AgentCredential(token="r4-proj-tok", role="read", resources=["project:demo-proj", "dataset.orders_demo"]),
        "r4_none": AgentCredential(token="r4-none-tok", role="read", resources=["dataset.unrelated"]),
    }
    env.tokens["r4_proj"] = "r4-proj-tok"
    env.tokens["r4_none"] = "r4-none-tok"

    async def exercise():
        headers = {"Authorization": "Bearer r4-proj-tok"}
        headers_none = {"Authorization": "Bearer r4-none-tok"}
        async with env.app.router.lifespan_context(env.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                http_res = (await client.get(
                    "/api/v1/builder/discover",
                    params={"view": "project", "project_slug": "demo-proj"},
                    headers=headers,
                )).json()
                assert http_res["ok"] is True
                assert [a["id"] for a in http_res["visible_areas"]] == ["orders"]
                compact_http = await client.get(
                    "/api/v1/builder/discover",
                    params={"view": "project_compact", "project_slug": "demo-proj"},
                    headers=headers,
                )
                assert compact_http.status_code == 200
                denied = await client.get(
                    "/api/v1/builder/discover",
                    params={"view": "project", "project_slug": "demo-proj"},
                    headers=headers_none,
                )
                assert denied.status_code == 403

        scoped_principal = Principal(
            "agent:r4_proj", "agent", frozenset({"read"}),
            frozenset({"project:demo-proj", "dataset.orders_demo"}), "bearer",
        )
        token = auth_principal_var.set(scoped_principal)
        try:
            mcp_res = _unwrap_mcp(await env.mcp.call_tool(
                "loomind_app",
                {"action": "discover", "view": "project", "project_slug": "demo-proj"},
            ))
            compact_mcp = _unwrap_mcp(await env.mcp.call_tool(
                "loomind_app",
                {"action": "discover", "view": "project_compact", "project_slug": "demo-proj"},
            ))
        finally:
            auth_principal_var.reset(token)
        assert mcp_res["ok"] is True
        assert [a["id"] for a in mcp_res["visible_areas"]] == ["orders"]
        assert mcp_res["organization"]["revision"] == http_res["organization"]["revision"]
        assert compact_mcp == compact_http.json()
        assert set(compact_mcp["area_access"]) == {"orders"}
        assert "dataset.archive_demo" not in json.dumps(compact_mcp)

        token_none = auth_principal_var.set(Principal(
            "agent:r4_none", "agent", frozenset({"read"}),
            frozenset({"dataset.unrelated"}), "bearer",
        ))
        try:
            mcp_denied = _unwrap_mcp(await env.mcp.call_tool(
                "loomind_app",
                {"action": "discover", "view": "project", "project_slug": "demo-proj"},
            ))
        finally:
            auth_principal_var.reset(token_none)
        assert mcp_denied["status"] == 403

    asyncio.run(exercise())

    def _sdk_urlopen(req, timeout=15.0):
        async def _send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                return await client.request(
                    req.get_method(),
                    req.full_url.replace("http://localhost", ""),
                    headers=dict(req.header_items()),
                    content=req.data,
                )
        resp = asyncio.run(_send())
        if resp.status_code >= 400:
            from urllib.error import HTTPError
            raise HTTPError(req.full_url, resp.status_code, resp.reason_phrase, resp.headers, io.BytesIO(resp.content))
        class _R:
            status = resp.status_code
            def read(self): return resp.content
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _R()

    with patch("loomind_bench.sdk.urlopen", side_effect=_sdk_urlopen):
        sdk = Client("http://localhost", "r4-proj-tok")
        sdk_res = sdk.builder.discover(view="project", project_slug="demo-proj")
        assert sdk_res["ok"] is True
        assert [a["id"] for a in sdk_res["visible_areas"]] == ["orders"]
        compact_sdk = sdk.builder.discover(view="project_compact", project_slug="demo-proj")
        assert [a["id"] for a in compact_sdk["organization"]["areas"]] == ["orders"]
        assert compact_sdk["setup"]["blocked_reason"] == "project_write_required"
        with pytest.raises(OperationError) as err:
            Client("http://localhost", "r4-none-tok").builder.discover(view="project", project_slug="demo-proj")
        assert err.value.status == 403


def test_a2_builder_blocks_cross_project_and_unowned_bindings(tmp_path: Path):
    env, store = _project_workspace(tmp_path)
    writer = env.principals["write"]

    # Unrelated app cannot bind another project's dataset.
    spec = {
        "id": "other-workbench",
        "label": "别的工作台",
        "project_slug": "other-proj",
        "views": [{
            "id": "orders",
            "type": "RecordTable",
            "heading": "订单",
            "source": "dataset.orders_demo",
            "columns": ["title"],
            "actions": [],
        }],
    }
    with pytest.raises(BuilderError) as cross:
        env.builder.preview(spec, writer)
    assert cross.value.status == 409

    # Unscoped old app cannot bind a project-owned dataset merely by naming it.
    legacy_spec = {
        "id": "legacy-workbench",
        "label": "旧工作台",
        "views": [{
            "id": "orders",
            "type": "RecordTable",
            "heading": "订单",
            "source": "dataset.orders_demo",
            "columns": ["title"],
            "actions": [],
        }],
    }
    with pytest.raises(BuilderError) as unowned:
        env.builder.preview(legacy_spec, writer)
    assert unowned.value.status == 409

    # Writer without project grant cannot publish into the project.
    agent = _principal("dataset.orders_demo", permissions=("read", "write"))
    with pytest.raises(BuilderError) as denied:
        env.builder.preview({
            "id": "new-demo-app",
            "label": "新页",
            "project_slug": "demo-proj",
            "views": [{
                "id": "orders",
                "type": "RecordTable",
                "heading": "订单",
                "source": "dataset.orders_demo",
                "columns": ["title"],
                "actions": [],
            }],
        }, agent)
    assert denied.value.status == 403
    # A project-scoped writer can publish inside its own project.
    scoped = _principal("project:demo-proj", "dataset.orders_demo", permissions=("read", "write"))
    spec_ok = env.builder.preview({
        "id": "new-demo-app",
        "label": "新页",
        "project_slug": "demo-proj",
        "views": [{
            "id": "orders",
            "type": "RecordTable",
            "heading": "订单",
            "source": "dataset.orders_demo",
            "columns": ["title"],
            "actions": [],
        }],
    }, scoped)
    assert spec_ok["ok"] is True
    # And writing into another project's slug is denied even if it tries.
    with pytest.raises(BuilderError) as wrong_project:
        env.builder.preview({
            "id": "evil-app",
            "label": "越权页",
            "project_slug": "other-proj",
            "views": [{
                "id": "orders",
                "type": "RecordTable",
                "heading": "订单",
                "source": "dataset.orders_demo",
                "columns": ["title"],
                "actions": [],
            }],
        }, agent)
    assert wrong_project.value.status == 403
