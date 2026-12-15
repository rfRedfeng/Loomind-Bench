"""File-first publication: recovery, authorization and schema consistency."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core import builder as module
from loomind_bench.core.builder import BuilderError
from loomind_bench.core.datasets import DatasetError
from loomind_bench.core.identity import principal_for_token
from test_builder_minimal import TODO_APP_SPEC, _setup, _unwrap_mcp


@pytest.fixture
def workspace(tmp_path):
    cfg, _, _, builder, app, _ = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    plan = builder.preview(TODO_APP_SPEC, writer)
    rev = builder.publish(plan["plan_id"], "create", writer)["config_revision"]
    builder._dataset_store().create("todos", {"title": "existing"}, principal_id="u", request_id="record")
    return builder, writer, rev, app


def test_delete_requires_bool_and_confirmation(workspace, tmp_path):
    builder, writer, rev, app = workspace

    async def check_http():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                     headers={"Authorization": "Bearer write-tok"}) as client:
            for value in ("false", "true", 1, 0, None, []):
                response = await client.post("/api/v1/builder/preview", json={
                    "app_id": "todos", "expected_revision": rev, "mode": "delete", "delete_datasets": value,
                })
                assert response.status_code == 422

    asyncio.run(check_http())
    plan = builder.preview_delete("todos", rev, writer, delete_datasets=True)
    for confirmation in (None, [], ["dataset.other"]):
        with pytest.raises(BuilderError) as exc:
            builder.publish(plan["plan_id"], "delete", writer, confirm_delete_datasets=confirmation)
        assert exc.value.reason == "confirmation_required"
    limited = replace(writer, resource_grants=frozenset({"page:todos"}))
    with pytest.raises(BuilderError) as exc:
        builder.publish(plan["plan_id"], "delete", limited, confirm_delete_datasets=plan["datasets_to_delete"])
    assert exc.value.status == 403
    assert (tmp_path / "pages/todos/app.json").exists()
    assert (tmp_path / "datasets/todos/records.json").exists()


@pytest.mark.parametrize("purge", [False, True])
@pytest.mark.parametrize("stage", ["after_delete_stage", "receipt_failure", "after_receipt"])
def test_delete_recovery_and_retry(workspace, tmp_path, monkeypatch, stage, purge):
    builder, writer, rev, _ = workspace
    patch = builder.preview_patch("todos", rev, [
        {"action": "add", "view": {"id": "total", "type": "Metric", "source": "dataset.todos",
                                   "metric": {"op": "count"}}},
        {"action": "pin_to_overview", "target": "total"},
    ], writer)
    rev = builder.publish(patch["plan_id"], "pin", writer)["config_revision"]
    plan = builder.preview_delete("todos", rev, writer, delete_datasets=purge)
    assert plan["cascade_unpinned"]
    write = module._atomic_write

    def fail_receipt(path, text):
        if stage == "receipt_failure" and path.name == ".builder_receipts.json":
            raise OSError("simulated receipt failure")
        write(path, text)

    def interrupt(point):
        if point == stage:
            raise SystemExit()

    def run(hook=None):
        return builder.publish(plan["plan_id"], "delete", writer, fault_hook=hook,
                               confirm_delete_datasets=plan["datasets_to_delete"])

    with monkeypatch.context() as m:
        m.setattr(module, "_atomic_write", fail_receipt)
        with pytest.raises(BuilderError if stage == "receipt_failure" else SystemExit):
            run(interrupt)
    builder.recover_unpublished()
    committed = stage == "after_receipt"
    assert (tmp_path / "pages/todos/app.json").exists() == (not committed)
    assert (tmp_path / "datasets/todos/schema.json").exists() == (not committed or not purge)
    overview = tmp_path / "pages/overview/page.json"
    assert ("ref_todos_total" in overview.read_text()) == (not committed)
    if not committed:
        assert builder._dataset_store().read("todos")["data"]["records"][0]["fields"]["title"] == "existing"
    assert run()["ok"] and run() == run()
    assert "ref_todos_total" not in overview.read_text()
    assert (tmp_path / "datasets/todos/schema.json").exists() == (not purge)
    assert not list(tmp_path.rglob(".delete-*"))


def test_schema_only_revision_and_protection(workspace, tmp_path):
    builder, writer, rev, _ = workspace
    plan = builder.preview_patch("todos", rev, [{
        "action": "evolve_dataset", "dataset": "todos", "changes": [
            {"op": "add_field", "field": {"id": "stage", "type": "enum",
                                          "options": ["start", "done"], "default": "start"}},
        ],
    }], writer)
    response = builder.publish(plan["plan_id"], "schema", writer)
    assert response["config_revision"] != rev
    app = json.loads((tmp_path / "pages/todos/app.json").read_text())
    assert app["datasets"]["todos"]["schema"] == json.loads((tmp_path / "datasets/todos/schema.json").read_text())
    store = builder._dataset_store()
    assert "stage" not in store.read("todos")["data"]["records"][0]["fields"]
    for name, kind, field in [
        ("notes", "documents", {"id": "body", "type": "markdown", "role": "body"}),
        ("progress", "append_log", {"id": "parent", "type": "ref", "ref_target": "dataset.todos", "role": "parent_ref"}),
    ]:
        store.create_dataset({"id": name, "storage_kind": kind, "label": name,
                              "fields": [{"id": "title", "type": "text"}, field]})
        for dry in (True, False):
            for op in ("archive_field", "update_field"):
                with pytest.raises(DatasetError) as exc:
                    store.evolve_schema(name, [{"op": op, "id": field["id"], "patch": {"archived": True}}], dry_run=dry)
                assert exc.value.reason == "protected_field"
        assert store.describe(name)["version"] == 1


def test_http_delete_confirmation_and_mcp_strict_bool(tmp_path):
    cfg, _, _, builder, app, mcp = _setup(tmp_path)
    writer = principal_for_token("write-tok", cfg, "bearer")
    plan = builder.preview(TODO_APP_SPEC, writer)
    rev = builder.publish(plan["plan_id"], "create", writer)["config_revision"]

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg, "mcp"))
        try:
            with pytest.raises(Exception) as exc_info:
                await mcp.call_tool("loomind_app", {
                    "action": "preview",
                    "mode": "delete",
                    "app_id": "todos",
                    "expected_revision": rev,
                    "delete_datasets": "false",
                })
            assert "delete_datasets" in str(exc_info.value)
        finally:
            auth_principal_var.reset(tok)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                     headers={"Authorization": "Bearer write-tok"}) as client:
            prev = await client.post("/api/v1/builder/preview", json={
                "app_id": "todos",
                "expected_revision": rev,
                "mode": "delete",
                "delete_datasets": True,
            })
            assert prev.status_code == 200
            pjson = prev.json()
            assert pjson["datasets_to_delete"] == ["dataset.todos"]

            for bad_confirm in (None, ["dataset.other"]):
                body = {"plan_id": pjson["plan_id"], "request_id": f"bad-{bad_confirm}"}
                if bad_confirm is not None:
                    body["confirm_delete_datasets"] = bad_confirm
                resp = await client.post("/api/v1/builder/publish", json=body)
                assert resp.status_code == 409
                assert resp.json()["reason"] == "confirmation_required"
            assert (tmp_path / "pages/todos/app.json").exists()
            assert (tmp_path / "datasets/todos/schema.json").exists()

            ok_resp = await client.post("/api/v1/builder/publish", json={
                "plan_id": pjson["plan_id"],
                "request_id": "ok-del",
                "confirm_delete_datasets": pjson["datasets_to_delete"],
            })
            assert ok_resp.status_code == 200
            assert ok_resp.json()["ok"] is True
            assert not (tmp_path / "pages/todos").exists()
            assert not (tmp_path / "datasets/todos").exists()

    asyncio.run(exercise())


def test_shared_dataset_prevents_delete_preview_and_publish(workspace, tmp_path):
    builder, writer, rev, _ = workspace
    del_plan = builder.preview_delete("todos", rev, writer, delete_datasets=True)

    reuse_spec = {
        "id": "todos_view",
        "label": "待办复用视图",
        "views": [
            {"id": "t2", "type": "RecordTable", "source": "dataset.todos", "actions": ["create"]},
        ],
    }
    p2 = builder.preview(reuse_spec, writer)
    builder.publish(p2["plan_id"], "reuse-create", writer)

    with pytest.raises(BuilderError) as prev_exc:
        builder.preview_delete("todos", rev, writer, delete_datasets=True)
    assert prev_exc.value.status == 409
    assert prev_exc.value.reason == "dataset_in_use"

    with pytest.raises(BuilderError) as pub_exc:
        builder.publish(del_plan["plan_id"], "del-toctou", writer,
                        confirm_delete_datasets=del_plan["datasets_to_delete"])
    assert pub_exc.value.status == 409
    assert pub_exc.value.reason == "dataset_in_use"
    assert (tmp_path / "pages/todos/app.json").exists()
    assert (tmp_path / "datasets/todos/records.json").exists()


def test_rollback_permissions_and_overview_declaration(workspace):
    builder, writer, rev, _ = workspace
    patch = builder.preview_patch("todos", rev, [
        {"action": "add", "view": {"id": "total", "type": "Metric", "source": "dataset.todos",
                                   "metric": {"op": "count"}}},
        {"action": "pin_to_overview", "target": "total"},
    ], writer)
    rev2 = builder.publish(patch["plan_id"], "pin", writer)["config_revision"]

    no_page_write = replace(writer, resource_grants=frozenset({"dataset.todos"}))
    with pytest.raises(BuilderError) as exc:
        builder.preview_rollback("todos", rev2, no_page_write)
    assert exc.value.status == 403
    assert exc.value.reason == "forbidden"

    rb = builder.preview_rollback("todos", rev2, writer)
    assert rb["ok"] is True
    assert "page:todos:write" in rb["permissions_required"]
    assert "page:overview:write" in rb["permissions_required"]
