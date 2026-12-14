"""Cross-entry HTTP + MCP tests for minimal file-first dataset records & aggregate ops."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]

TODOS_SCHEMA = {
    "id": "todos",
    "label": "待办事项",
    "storage_kind": "records",
    "fields": [
        {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
        {"id": "completed", "type": "boolean", "role": "completed", "default": False},
    ],
}


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _setup(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        read_token="read-tok",
        write_token="write-tok",
        agents={
            "scoped_todos": AgentCredential(token="agent-todos-tok", role="write", resources=["dataset.todos"]),
            "scoped_other": AgentCredential(token="agent-other-tok", role="write", resources=["actions"]),
        },
    )
    bus = EventBus()
    db = LoomindDB(cfg.db_path, cfg, event_bus=bus)
    ds_store = DatasetStore(tmp_path / "datasets")
    ds_store.create_dataset(TODOS_SCHEMA)
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg)
    return cfg, db, bus, app, mcp


def test_http_and_mcp_share_dataset_records_and_enforce_auth(tmp_path: Path):
    cfg, db, bus, app, mcp = _setup(tmp_path)
    sub = bus.subscribe()

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            reader = {"Authorization": "Bearer read-tok"}
            writer = {"Authorization": "Bearer write-tok"}
            scoped_ok = {"Authorization": "Bearer agent-todos-tok"}
            scoped_no = {"Authorization": "Bearer agent-other-tok"}

            # Discovery reflects resource_grants
            list_ok = (await client.get("/api/v1/data", headers=scoped_ok)).json()["resources"]
            assert any(r["id"] == "dataset.todos" for r in list_ok)
            # React renders its action buttons from the single-resource definition.
            for headers in (reader, writer, scoped_ok):
                detail = (await client.get("/api/v1/data/dataset.todos/definition", headers=headers)).json()
                catalog = (await client.get("/api/v1/data", headers=headers)).json()["resources"]
                entry = next(r for r in catalog if r["id"] == "dataset.todos")
                assert detail["resource"]["availableOperations"] == entry["availableOperations"]
                if headers == writer:
                    assert {"create", "update", "delete"} <= set(entry["availableOperations"])
            for invalid in ({"offset": "bad"}, {"limit": -1}, {"filter": "bad"}):
                response = await client.post("/api/v1/data/dataset.todos/operations", headers=reader,
                                             json={"operation": "read", "data": invalid})
                assert response.status_code == 422
            list_no = (await client.get("/api/v1/data", headers=scoped_no)).json()["resources"]
            assert all(r["id"] != "dataset.todos" for r in list_no)

            # Scoped agent without grant is rejected on read/describe/aggregate/create
            assert (await client.get("/api/v1/data/dataset.todos", headers=scoped_no)).status_code == 403
            assert (await client.get("/api/v1/data/dataset.todos/definition", headers=scoped_no)).status_code == 403
            assert (await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=scoped_no,
                json={"operation": "aggregate", "data": {"op": "count"}},
            )).status_code == 403

            # Read-only bearer can describe, read, aggregate; rejected on create
            assert (await client.get("/api/v1/data/dataset.todos/definition", headers=reader)).status_code == 200
            empty_ratio = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=reader,
                json={"operation": "aggregate", "data": {"op": "ratio", "field": "completed"}},
            )
            assert empty_ratio.status_code == 200
            assert empty_ratio.json()["data"]["defined"] is False
            assert empty_ratio.json()["data"]["ratio"] is None

            assert (await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=reader,
                json={"operation": "create", "request_id": "ro-1", "data": {"title": "Denied"}},
            )).status_code == 403

            # Create via HTTP
            created = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=scoped_ok,
                json={"operation": "create", "request_id": "http-create-1", "data": {"title": "Buy milk"}},
            )
            assert created.status_code == 200
            rec_id = created.json()["id"]
            assert rec_id == "rec-0001"
            assert created.json()["revision"] == 1

            # Idempotent replay returns identical receipt and emits no extra event
            replay = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=scoped_ok,
                json={"operation": "create", "request_id": "http-create-1", "data": {"title": "Buy milk"}},
            )
            assert replay.status_code == 200
            assert replay.json()["id"] == rec_id

            # Same request_id with different params -> 409 idempotency_conflict
            conflict_idem = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=scoped_ok,
                json={"operation": "create", "request_id": "http-create-1", "data": {"title": "Changed"}},
            )
            assert conflict_idem.status_code == 409

            # Update via MCP loomind_data
            tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
            try:
                mcp_res = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                    "resource_id": "dataset.todos",
                    "operation": "update",
                    "id": rec_id,
                    "expected_revision": 1,
                    "request_id": "mcp-upd-1",
                    "data": {"completed": True},
                }))
                assert mcp_res["ok"] is True
                assert mcp_res["revision"] == 2
                assert mcp_res["data"]["fields"]["completed"] is True

                # Read-only MCP principal can run aggregate
                auth_principal_var.set(principal_for_token("read-tok", cfg, "mcp"))
                mcp_agg = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                    "resource_id": "dataset.todos",
                    "operation": "aggregate",
                    "data": {"op": "ratio", "field": "completed"},
                }))
                assert mcp_agg["ok"] is True
                assert mcp_agg["data"]["percent"] == 100.0
            finally:
                auth_principal_var.reset(tok)

            # Timeout retry of MCP update with same request_id & old expected_revision succeeds idempotently
            tok2 = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
            try:
                retry_res = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                    "resource_id": "dataset.todos",
                    "operation": "update",
                    "id": rec_id,
                    "expected_revision": 1,
                    "request_id": "mcp-upd-1",
                    "data": {"completed": True},
                }))
                assert retry_res["ok"] is True
                assert retry_res["revision"] == 2
            finally:
                auth_principal_var.reset(tok2)

            # Stale revision with new request_id -> 409 with current_record
            stale = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=writer,
                json={
                    "operation": "update",
                    "id": rec_id,
                    "expected_revision": 1,
                    "request_id": "stale-upd",
                    "data": {"title": "Stale"},
                },
            )
            assert stale.status_code == 409
            assert stale.json()["current_revision"] == 2
            assert stale.json()["current_record"]["fields"]["completed"] is True

            # Cookie CSRF boundary for human mutations
            login = await client.post("/api/v1/login", json={"token": "human-tok"})
            assert login.status_code == 200
            no_csrf = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers={"Origin": "http://localhost"},
                json={"operation": "create", "request_id": "cookie-1", "data": {"title": "From browser"}},
            )
            assert no_csrf.status_code == 403
            with_csrf = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers={"Origin": "http://localhost", "X-Loomind-CSRF": "1"},
                json={"operation": "create", "request_id": "cookie-1", "data": {"title": "From browser"}},
            )
            assert with_csrf.status_code == 200
            assert with_csrf.json()["id"] == "rec-0002"

            # Revoked credential cannot replay prior request_id (use fresh client without human cookie)
            cfg.auth.agents.pop("scoped_todos")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as anon_client:
                revoked = await anon_client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers=scoped_ok,
                    json={"operation": "create", "request_id": "http-create-1", "data": {"title": "Buy milk"}},
                )
                assert revoked.status_code == 401

            # Delete rec-0001 then create -> rec-0003 (never reuses rec-0001)
            deleted = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=writer,
                json={"operation": "delete", "id": rec_id, "expected_revision": 2, "request_id": "del-1"},
            )
            assert deleted.status_code == 200
            next_rec = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=writer,
                json={"operation": "create", "request_id": "after-del", "data": {"title": "Third"}},
            )
            assert next_rec.status_code == 200
            assert next_rec.json()["id"] == "rec-0003"

            # Read back single record via HTTP GET
            got = await client.get("/api/v1/data/dataset.todos/records/rec-0003", headers=reader)
            assert got.status_code == 200
            assert got.json()["data"]["fields"]["title"] == "Third"

    asyncio.run(exercise())

    # Verify EventBus received exact commit events (create, update, create, delete, create = 5)
    events = []
    while not sub.empty():
        events.append(json.loads(sub.get_nowait()))
    bus.unsubscribe(sub)
    assert [e["data"]["operation"] for e in events] == ["create", "update", "create", "delete", "create"]
    assert all(e["type"] == "dataset_changed" for e in events)


def test_pagination_total_and_ratio_aggregation(tmp_path: Path):
    _, _, _, app, _ = _setup(tmp_path)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            writer = {"Authorization": "Bearer write-tok"}
            reader = {"Authorization": "Bearer read-tok"}
            for i in range(5):
                resp = await client.post(
                    "/api/v1/data/dataset.todos/operations",
                    headers=writer,
                    json={
                        "operation": "create",
                        "request_id": f"item-{i}",
                        "data": {"title": f"Task {i}", "completed": i < 2},
                    },
                )
                assert resp.status_code == 200

            page = await client.get("/api/v1/data/dataset.todos?limit=2&offset=0", headers=reader)
            assert page.status_code == 200
            body = page.json()["data"]
            assert len(body["records"]) == 2
            assert body["total"] == 5
            assert body["has_more"] is True

            count_agg = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=reader,
                json={"operation": "aggregate", "data": {"op": "count"}},
            )
            assert count_agg.json()["data"]["count"] == 5

            ratio_agg = await client.post(
                "/api/v1/data/dataset.todos/operations",
                headers=reader,
                json={"operation": "aggregate", "data": {"op": "ratio", "field": "completed"}},
            )
            assert ratio_agg.json()["data"]["matched"] == 2
            assert ratio_agg.json()["data"]["total"] == 5
            assert ratio_agg.json()["data"]["percent"] == 40.0
            assert ratio_agg.json()["data"]["defined"] is True

    asyncio.run(exercise())


def test_write_only_ai_is_scoped_and_cannot_read_even_on_conflict(tmp_path):
    cfg, _, _, app, mcp = _setup(tmp_path)
    cfg.auth.agents["inbox"] = AgentCredential(token="inbox-token", role="write_only", resources=["dataset.todos"])

    async def exercise():
        path = "/api/v1/data/dataset.todos"
        auth = {"Authorization": "Bearer inbox-token"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.post("/api/v1/login", json={"token": "inbox-token"})).status_code == 401
            for url in (path, path + "/definition", "/api/v1/pages", "/api/v1/builder/discover"):
                assert (await client.get(url, headers=auth)).status_code == 403
            for op in ("read", "aggregate", "describe"):
                assert (await client.post(path + "/operations", headers=auth, json={"operation": op})).status_code == 403
            payload = {"operation": "create", "request_id": "new", "data": {"title": "Private content"}}
            result = (await client.post(path + "/operations", headers=auth, json=payload)).json()
            assert result["ok"] and "Private content" not in str(result)
            assert (await client.post("/api/v1/data/dataset.other/operations", headers=auth, json=payload)).status_code == 403
            token = auth_principal_var.set(principal_for_token("inbox-token", cfg, "mcp"))
            try:
                async def call(**args):
                    return _unwrap_mcp(await mcp.call_tool("loomind_data", {"resource_id": "dataset.todos", **args}))

                assert (await call(operation="read"))["status"] == 403
                update = {"operation": "update", "id": result["id"], "data": {"completed": True},
                          "expected_revision": result["revision"]}
                assert (await call(**update, request_id="edit"))["ok"]
                conflict = await call(**update, request_id="late")
                assert conflict["status"] == 409 and "Private content" not in str(conflict)
                assert "current_record" not in conflict
            finally:
                auth_principal_var.reset(token)

    asyncio.run(exercise())
