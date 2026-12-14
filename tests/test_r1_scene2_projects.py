"""Step 05 tests: documents, append_log, ref deletion guards, and Scene 2 E2E."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.datasets import DatasetError, DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.seed import seed_records
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _env_with_root() -> dict[str, str]:
    env = dict(os.environ)
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{prev}" if prev else str(ROOT)
    return env


def test_documents_crash_recovery_external_conflict_and_append_log_refs(tmp_path: Path):
    ds_root = tmp_path / "datasets"
    store = DatasetStore(ds_root)
    store.create_dataset({
        "id": "notes",
        "label": "笔记",
        "storage_kind": "documents",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "body", "type": "markdown", "role": "body", "default": ""},
        ],
    })
    store.create_dataset({
        "id": "logs",
        "label": "日志",
        "storage_kind": "append_log",
        "fields": [
            {"id": "note_id", "type": "ref", "role": "parent_ref", "ref_target": "dataset.notes", "required": True},
            {"id": "text", "type": "text", "role": "body", "required": True},
        ],
    })

    created = store.create("notes", {"title": "Plan A", "body": "# Initial\n\nhello"}, principal_id="human:workspace", request_id="n1")
    rec_id = created["id"]
    md_path = ds_root / "notes" / "docs" / f"{rec_id}.md"
    assert md_path.read_text(encoding="utf-8") == "# Initial\n\nhello"
    # records.json does NOT duplicate body text
    raw_rec = json.loads((ds_root / "notes" / "records.json").read_text(encoding="utf-8"))["records"][0]
    assert "body" not in raw_rec["fields"]

    # Hard crash mid-update restores original docs/<id>.md
    crash_doc = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from loomind_bench.core.datasets import DatasetStore\n"
        "s = DatasetStore(Path(sys.argv[1]))\n"
        "def hook(st):\n"
        "    if st == 'after_first_file':\n"
        "        os._exit(1)\n"
        "s.update('notes', sys.argv[2], 1, {'body': '# Corrupted?'}, principal_id='human:workspace', request_id='c-doc', fault_hook=hook)\n"
    )
    proc = subprocess.run([sys.executable, "-c", crash_doc, str(ds_root), rec_id], env=_env_with_root(), timeout=10)
    assert proc.returncode != 0
    assert store.read("notes", record_id=rec_id)["data"]["fields"]["body"] == "# Initial\n\nhello"

    # Non-body update does NOT touch docs/<id>.md
    before_bytes = md_path.read_bytes()
    upd_title = store.update("notes", rec_id, 1, {"title": "Plan A2"}, principal_id="human:workspace", request_id="t-only")
    assert upd_title["revision"] == 2
    assert md_path.read_bytes() == before_bytes

    # External edit on disk triggers external_file_conflict (409) preserving disk file
    md_path.write_text("# Edited outside", encoding="utf-8")
    with pytest.raises(DatasetError) as exc:
        store.update("notes", rec_id, 2, {"body": "# My browser draft"}, principal_id="human:workspace", request_id="ext-1")
    assert exc.value.reason == "external_file_conflict"
    assert exc.value.status == 409
    assert md_path.read_text(encoding="utf-8") == "# Edited outside"

    # append_log ref checks + append_only + parent deletion guard
    with pytest.raises(DatasetError) as exc:
        store.create("logs", {"note_id": "rec-9999", "text": "missing"}, principal_id="human:workspace", request_id="l-miss")
    assert exc.value.reason == "record_not_found"

    log1 = store.create("logs", {"note_id": rec_id, "text": "step 1"}, principal_id="human:workspace", request_id="l-1")
    assert log1["id"] == "ent-0001"

    with pytest.raises(DatasetError) as exc:
        store.update("logs", log1["id"], 1, {"text": "overwrite"}, principal_id="human:workspace", request_id="l-upd")
    assert exc.value.reason == "append_only"

    with pytest.raises(DatasetError) as exc:
        store.delete("notes", rec_id, 2, principal_id="human:workspace", request_id="del-parent")
    assert exc.value.reason == "ref_in_use"
    assert exc.value.status == 409


def test_scene2_project_hub_e2e_across_restart(tmp_path: Path):
    def boot():
        cfg = load_config(str(ROOT / "examples/demo/site.json"))
        cfg.config_file = str(tmp_path / "site.json")
        cfg.db_path = str(tmp_path / "workspace.sqlite")
        cfg.auth = AuthConfig(
            enabled=True,
            user_token="human-tok",
            read_token="read-tok",
            write_token="write-tok",
            agents={"logs_only": AgentCredential(token="logs-tok", role="write", resources=["dataset.project_progress"])},
        )
        db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
        return cfg, db, create_app(cfg, db), create_mcp_server(db, cfg)

    cfg1, db1, app1, mcp1 = boot()
    seed_records({"projects": [{"slug": "builtin-alpha", "name": "Builtin Alpha", "what": "keep untouched"}]}, db1)

    spec = {
        "id": "project_hub",
        "label": "项目笔记",
        "purpose": "管理项目介绍与进度记录",
        "datasets": {
            "projects_doc": {
                "label": "项目",
                "storage_kind": "documents",
                "fields": {"title": "text", "intro": "markdown"},
            },
            "project_progress": {
                "label": "进度",
                "storage_kind": "append_log",
                "fields": {
                    "project_id": {"type": "ref", "role": "parent_ref", "ref_target": "dataset.projects_doc", "required": True},
                    "note": {"type": "text", "role": "body", "required": True},
                },
            },
        },
        "views": [
            {
                "id": "projects-view",
                "type": "MasterDetail",
                "source": "projects_doc",
                "actions": ["create", "update", "delete"],
                "child_view": {"source": "project_progress", "actions": ["create"]},
            }
        ],
    }

    async def exercise():
        tok = auth_principal_var.set(principal_for_token("write-tok", cfg1, "mcp"))
        try:
            prev = _unwrap_mcp(await mcp1.call_tool("loomind_app", {"action": "preview", "spec": spec}))
            assert prev["ok"] is True
            pub = _unwrap_mcp(await mcp1.call_tool("loomind_app", {
                "action": "publish", "plan_id": prev["plan_id"], "request_id": "s2-pub",
            }))
            assert pub["ok"] is True
            assert pub["route"] == "/project_hub"
        finally:
            auth_principal_var.reset(tok)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://localhost") as client:
            await client.post("/api/v1/login", json={"token": "human-tok"})
            csrf = {"Origin": "http://localhost", "X-Loomind-CSRF": "1"}

            md_a = "# 项目甲\n\n第一段中文介绍。\n\n```python\nprint('alpha')\n```"
            md_b = "# 项目乙\n\n第二段中文介绍。\n\n```bash\necho beta\n```"

            pa = (await client.post("/api/v1/data/dataset.projects_doc/operations", headers=csrf, json={
                "operation": "create", "request_id": "pa-1", "data": {"title": "项目甲", "intro": md_a},
            })).json()
            pb = (await client.post("/api/v1/data/dataset.projects_doc/operations", headers=csrf, json={
                "operation": "create", "request_id": "pb-1", "data": {"title": "项目乙", "intro": md_b},
            })).json()
            assert pa["id"] == "rec-0001" and pb["id"] == "rec-0002"

            # Append progress entries to each project
            for idx, (pid, text) in enumerate([
                (pa["id"], "完成架构设计"),
                (pb["id"], "搭建测试环境"),
                (pa["id"], "通过单元测试"),
            ]):
                resp = await client.post("/api/v1/data/dataset.project_progress/operations", headers=csrf, json={
                    "operation": "create", "request_id": f"prog-{idx}", "data": {"project_id": pid, "note": text},
                })
                assert resp.status_code == 200

            # Agent without read permission on projects_doc cannot create ref entry
            denied_ref = await client.post(
                "/api/v1/data/dataset.project_progress/operations",
                headers={"Authorization": "Bearer logs-tok"},
                json={"operation": "create", "request_id": "unauth-ref", "data": {"project_id": pa["id"], "note": "x"}},
            )
            assert denied_ref.status_code == 403

            # Parent deletion blocked while progress references it
            del_blocked = await client.post("/api/v1/data/dataset.projects_doc/operations", headers=csrf, json={
                "operation": "delete", "id": pa["id"], "expected_revision": 1, "request_id": "del-pa",
            })
            assert del_blocked.status_code == 409
            assert del_blocked.json()["reason"] == "ref_in_use"

            # Save expected hashes for restart check
            return pa["id"], pb["id"], hashlib.sha256(md_a.encode()).hexdigest(), hashlib.sha256(md_b.encode()).hexdigest()

    pa_id, pb_id, sha_a, sha_b = asyncio.run(exercise())

    # Restart server & verify bodies, isolated histories, and untouched built-in projects
    cfg2, db2, app2, _ = boot()

    async def verify_after_restart():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://localhost") as client:
            r = {"Authorization": "Bearer read-tok"}
            got_a = (await client.get(f"/api/v1/data/dataset.projects_doc/records/{pa_id}", headers=r)).json()["data"]
            got_b = (await client.get(f"/api/v1/data/dataset.projects_doc/records/{pb_id}", headers=r)).json()["data"]
            assert hashlib.sha256(got_a["fields"]["intro"].encode()).hexdigest() == sha_a
            assert hashlib.sha256(got_b["fields"]["intro"].encode()).hexdigest() == sha_b

            hist_a = (await client.post("/api/v1/data/dataset.project_progress/operations", headers=r, json={
                "operation": "read", "data": {"filter": {"project_id": pa_id}},
            })).json()["data"]["records"]
            hist_b = (await client.post("/api/v1/data/dataset.project_progress/operations", headers=r, json={
                "operation": "read", "data": {"filter": {"project_id": pb_id}},
            })).json()["data"]["records"]
            assert [h["fields"]["note"] for h in hist_a] == ["完成架构设计", "通过单元测试"]
            assert [h["fields"]["note"] for h in hist_b] == ["搭建测试环境"]

            builtin = db2.list_projects()
            assert len(builtin) == 1 and builtin[0]["slug"] == "builtin-alpha"

    asyncio.run(verify_after_restart())
