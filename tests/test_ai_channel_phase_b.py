"""Isolated acceptance checks for the shared Stage B operation service."""
from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import mcp.types as mcp_types
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AuthConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import principal_for_role
from loomind_bench.core.operations import OperationService
from loomind_bench.sdk import Client
from loomind_bench.seed import seed_from_json
from loomind_bench.web.server import create_app


ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path, *, auth: AuthConfig | None = None):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "phase-b.sqlite")
    cfg.config_file = str(tmp_path / "site.json")
    if auth is not None:
        cfg.auth = auth
    db = LoomindDB(tmp_path / "phase-b.sqlite", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    return cfg, db, create_app(cfg, db)


def _mcp_call(mcp, name: str, arguments: dict, principal):
    async def invoke():
        token = auth_principal_var.set(principal)
        try:
            result = await mcp.call_tool(name, arguments)
            if isinstance(result, tuple):
                return result[1]["result"]
            content = result.content if hasattr(result, "content") else result
            return json.loads(content[0].text)
        finally:
            auth_principal_var.reset(token)

    return asyncio.run(invoke())


def _http_request(app, method: str, path: str, *, headers=None, json_body=None):
    async def request():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, headers=headers, json=json_body)

    return asyncio.run(request())


def _sdk_for_asgi(app, token: str) -> Client:
    sdk = Client(endpoint="http://testserver", token=token)

    def sdk_request(method, path, *, query=None, body=None):
        async def request():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                params = {key: value for key, value in (query or {}).items() if value is not None}
                return await client.request(method, path, params=params, json=body,
                                            headers={"Authorization": f"Bearer {token}"})

        response = asyncio.run(request())
        if response.status_code >= 400:
            raise AssertionError(response.text)
        return response.json()

    sdk._request = sdk_request  # type: ignore[method-assign]
    return sdk


def test_resource_crud_receipt_and_revision_conflict(tmp_path: Path):
    _, db, _ = _workspace(tmp_path)
    principal = principal_for_role("write", "open")
    assert principal is not None
    service = OperationService(db)

    created = service.execute("custom.reading", {
        "operation": "create", "collection": "/records", "request_id": "create-1",
        "data": {"title": "事务操作"},
    }, principal)
    assert created["ok"] and created["id"] == "reading-0001"
    assert created["revision"] == 1
    assert created["duplicate"] is False

    replay = service.execute("custom.reading", {
        "operation": "create", "collection": "/records", "request_id": "create-1",
        "data": {"title": "事务操作"},
    }, principal)
    assert replay["id"] == created["id"]
    assert replay["duplicate"] is True
    reused = service.execute("custom.reading", {
        "operation": "create", "collection": "/records", "request_id": "create-1",
        "data": {"title": "不同内容"},
    }, principal)
    assert reused["reason"] == "request_id_conflict"

    def update(request_id: str, note: str):
        return service.execute("custom.reading", {
            "operation": "update", "collection": "/records", "id": created["id"],
            "expected_revision": created["revision"], "request_id": request_id,
            "data": {"note": note},
        }, principal)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: update(*item), [("update-a", "A"), ("update-b", "B")]))
    assert sum(result.get("ok", False) for result in results) == 1
    assert sum(result.get("reason") == "revision_conflict" for result in results) == 1
    current = service.execute("custom.reading", {"operation": "read", "id": created["id"]}, principal)
    assert current["revision"] == 2
    assert current["data"]["note"] in {"A", "B"}
    deleted = service.execute("custom.reading", {
        "operation": "delete", "collection": "/records", "id": created["id"],
        "expected_revision": current["revision"], "request_id": "delete-1",
    }, principal)
    assert deleted["ok"] and deleted["revision"] == 3 and deleted["data"] is None
    missing = service.execute("custom.reading", {"operation": "read", "id": created["id"]}, principal)
    assert missing["reason"] == "record_not_found"


def test_resource_and_receipt_roll_back_with_event(tmp_path: Path):
    _, db, _ = _workspace(tmp_path)
    principal = principal_for_role("write", "open")
    assert principal is not None
    service = OperationService(db)
    with db._connect() as conn:
        initial_events = conn.execute("SELECT count(*) FROM events").fetchone()[0]

    def fail_receipt(*_args, **_kwargs):
        raise RuntimeError("injected receipt failure")

    service._store_receipt = fail_receipt  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="injected"):
        service.execute("custom.reading", {
            "operation": "create", "collection": "/records", "request_id": "rollback-1",
            "data": {"title": "不会提交"},
        }, principal)
    with db._connect() as conn:
        row = conn.execute("SELECT value_json,revision FROM site_kv WHERE key='resource:custom.reading'").fetchone()
        receipt_count = conn.execute("SELECT count(*) FROM operation_receipts WHERE request_id='rollback-1'").fetchone()[0]
        sequence_count = conn.execute("SELECT count(*) FROM resource_sequences WHERE resource_id='custom.reading'").fetchone()[0]
        event_count = conn.execute("SELECT count(*) FROM events").fetchone()[0]
    assert row is None
    assert receipt_count == 0
    assert sequence_count == 0
    assert event_count == initial_events


def test_http_mcp_and_sdk_share_reading_resource(tmp_path: Path):
    cfg, db, app = _workspace(tmp_path)
    # Route the SDK through the ASGI HTTP transport; no external socket is used.
    sdk = _sdk_for_asgi(app, "local-open-mode")
    definition = sdk.data.describe("custom.reading")
    assert definition["resource"]["id"] == "custom.reading"
    created = sdk.data.create("custom.reading", collection="/records", data={
        "title": "三入口一致读回", "note": "HTTP SDK 写入",
    }, request_id="sdk-create-1")
    assert created["id"] == "reading-0001"

    protocol = str(mcp_types.LATEST_PROTOCOL_VERSION)

    async def streamable_mcp_read():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                list_response = await client.post("/mcp", headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "MCP-Protocol-Version": protocol,
                    "Mcp-Method": "tools/list",
                }, json={
                    "jsonrpc": "2.0", "id": 0, "method": "tools/list",
                    "params": {"_meta": {
                        "io.modelcontextprotocol/protocolVersion": protocol,
                        "io.modelcontextprotocol/clientCapabilities": {},
                    }},
                })
                assert list_response.status_code == 200, list_response.text
                listed = [tool["name"] for tool in list_response.json()["result"]["tools"]]
                assert "loomind_data" in listed
                response = await client.post("/mcp", headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "MCP-Protocol-Version": protocol,
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "loomind_data",
                }, json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {
                        "name": "loomind_data",
                        "arguments": {
                            "resource_id": "custom.reading", "operation": "read",
                            "collection": "/records", "id": created["id"],
                        },
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": protocol,
                            "io.modelcontextprotocol/clientCapabilities": {},
                        },
                    },
                })
                assert response.status_code == 200, response.text
                return json.loads(response.json()["result"]["content"][0]["text"])

    mcp_read = asyncio.run(streamable_mcp_read())
    assert mcp_read["data"] == created["data"]
    assert mcp_read["revision"] == created["revision"]
    with db._connect() as conn:
        audit = conn.execute(
            "SELECT actor,source,actor_label FROM events WHERE kind='resource' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert tuple(audit) == ("service:open", "http", "local-service")

    http_read = sdk.data.read("custom.reading", collection="/records", id=created["id"])
    assert http_read["data"] == mcp_read["data"]
    assert http_read["revision"] == mcp_read["revision"]


def test_project_progress_requires_revision_and_request_id_and_is_idempotent(tmp_path: Path):
    cfg, db, app = _workspace(tmp_path, auth=AuthConfig(
        enabled=True, read_token="reader", write_token="writer", cookie_name="loomind_k",
    ))
    db.claim("atlas-core", by="agent-label", principal_id="legacy:writer")
    read = OperationService(db).execute("projects", {"operation": "read", "slug": "atlas-core"},
                                        principal_for_role("write", "bearer"))
    revision = read["revision"]
    no_revision = _http_request(app, "POST", "/api/v1/progress", headers={"Authorization": "Bearer writer"}, json_body={
            "slug": "atlas-core", "text": "阶段 B 更新", "request_id": "missing-revision",
        })
    assert no_revision.status_code == 422
    body = {
        "slug": "atlas-core", "text": "阶段 B 更新", "expected_revision": revision,
        "request_id": "progress-once",
    }
    first = _http_request(app, "POST", "/api/v1/progress", headers={"Authorization": "Bearer writer"}, json_body=body)
    assert first.status_code == 200, first.text
    with db._connect() as conn:
        audit = conn.execute(
            "SELECT actor,source,actor_label FROM events WHERE kind='progress' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert tuple(audit) == ("legacy:writer", "http", "web")
    sdk = _sdk_for_asgi(app, "writer")
    sdk_replay = sdk.projects.progress("atlas-core", "阶段 B 更新", expected_revision=revision,
                                       request_id="progress-once")
    assert sdk_replay["duplicate"] is True
    assert sdk_replay["revision"] == first.json()["revision"]
    mcp = create_mcp_server(db, cfg)
    mcp_replay = _mcp_call(mcp, "loomind_data", {
        "resource_id": "projects", "operation": "progress", "slug": "atlas-core",
        "text": "阶段 B 更新", "expected_revision": revision, "request_id": "progress-once",
    }, principal_for_role("write", "bearer"))
    assert mcp_replay["duplicate"] is True
    assert mcp_replay["revision"] == first.json()["revision"]
    legacy_mcp_replay = _mcp_call(mcp, "loomind_progress", {
        "slug": "atlas-core", "text": "阶段 B 更新", "expected_revision": revision,
        "request_id": "progress-once", "by": "mcp-label",
    }, principal_for_role("write", "bearer"))
    assert legacy_mcp_replay["duplicate"] is True
    assert legacy_mcp_replay["revision"] == first.json()["revision"]
    denied = _http_request(app, "POST", "/api/v1/data/custom.reading/operations", headers={
            "Authorization": "Bearer reader",
        }, json_body={"operation": "create", "collection": "/records", "request_id": "reader-write",
                     "data": {"title": "拒绝"}})
    assert denied.status_code == 403


def test_browser_user_session_can_use_data_operations(tmp_path: Path):
    _, _, app = _workspace(tmp_path, auth=AuthConfig(
        enabled=True, read_token="reader", write_token="writer", user_token="human-user",
        cookie_name="loomind_k",
    ))
    async def browser_flow():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            login = await client.post("/api/v1/login", json={"token": "human-user"})
            assert login.status_code == 200
            return await client.post("/api/v1/data/custom.reading/operations", headers={
                "X-Loomind-CSRF": "1",
            }, json={"operation": "create", "collection": "/records", "request_id": "browser-1",
                    "data": {"title": "浏览器用户"}})

    result = asyncio.run(browser_flow())
    assert result.status_code == 200, result.text
    assert result.json()["data"]["title"] == "浏览器用户"

