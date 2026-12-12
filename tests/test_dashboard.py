import asyncio
import json

import httpx

from plugins.collector_sdk import build_report

from loomind_bench.config import load_config
from loomind_bench.dashboard.importer import initialize
from loomind_bench.web.server import create_app


def test_dashboard_import_keeps_both_ideas_with_the_same_legacy_slug(tmp_path):
    source = tmp_path / "original"
    content = source / "content"
    content.mkdir(parents=True)
    (content / "projects.json").write_text(json.dumps({
        "projects": [{"slug": "probe", "name": "Project", "status": "进行"}],
    }))
    (content / "evidence.json").write_text(json.dumps({
        "ideas": {"items": [
            {"slug": "same", "title": "First draft", "date": "2026-12-01"},
            {"slug": "same", "title": "Second draft", "date": "2026-12-02"},
        ]},
    }))
    app_dir = tmp_path / "instance"
    initialize(app_dir, source)
    cfg = load_config(str(app_dir / "site.json"))
    app = create_app(cfg)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get("/ideas.html")).status_code == 303
            assert (await client.get("/llms.txt")).status_code == 401
            headers = {"Authorization": f"Bearer {cfg.auth.read_token}"}
            page = await client.get("/ideas.html", headers=headers)
            assert 'id="art-same"' in page.text and 'id="art-same-2"' in page.text
            assert "First draft" in page.text and "Second draft" in page.text
            assert (await client.get("/ideas/same-2.html", headers=headers)).headers["location"] == "/ideas.html#same-2"

    asyncio.run(exercise())


def test_demo_index_is_public_but_mcp_and_authorized_context_require_credentials(tmp_path):
    app_dir = tmp_path / "instance"
    initialize(app_dir, None)
    app = create_app(load_config(str(app_dir / "site.json")))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            assert (await client.get("/")).status_code == 200
            index = await client.get("/llms.txt")
            assert index.status_code == 200 and "[MCP](/mcp)" in index.text
            assert "[标准用量页](/usage)" in index.text
            assert "Atlas Core" not in index.text
            assert (await client.get("/llms-full.txt")).status_code == 401
            assert (await client.post("/mcp")).status_code == 401

    asyncio.run(exercise())


def test_scoped_report_drives_dashboard_and_standard_usage_from_one_snapshot(tmp_path):
    app_dir = tmp_path / "instance"
    initialize(app_dir, None)
    cfg = load_config(str(app_dir / "site.json"))
    app = create_app(cfg)
    plugin = cfg.usage_plugin_id
    write = {"Authorization": f"Bearer {cfg.auth.write_token}"}
    read = {"Authorization": f"Bearer {cfg.auth.read_token}"}
    collector = {"Authorization": f"Bearer {cfg.auth.collector_tokens[plugin]}"}
    marker = "SDK integration marker"

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            register = f"/api/v1/plugins/{plugin}/register"
            ingest = f"/api/v1/ingest/{plugin}"
            registration = {"name": marker, "sources": [{"id": "sdk-source", "name": marker}]}
            assert (await client.post(register, headers=collector, json=registration)).status_code == 401
            assert (await client.post(register, headers=write, json=registration)).status_code == 200
            snapshot = build_report({
                "totals": {"tokens": 345000, "cost": 0.35},
                "sources": [{"key": "sdk-source", "name": marker, "tokens": 345000, "cost": 0.35}],
            })
            snapshot["source_results"] = [{"source_id": "sdk-source", "status": "ok", "count": 1}]
            assert (await client.post("/api/v1/ingest/other", headers=collector, json=snapshot)).status_code == 403
            assert (await client.post(ingest, headers=collector, json=snapshot)).json()["duplicate"] is False
            assert (await client.post(ingest, headers=collector, json=snapshot)).json()["duplicate"] is True

            page = "/api/v1/pages/usage"
            result = (await client.get(page, headers=read)).json()
            assert result["bindings"]["sources"]["data"] == "/sources"
            assert result["capabilities"]["writeData"] is False
            assert result["data"]["totals"]["tokens"] == 345000
            assert result["data"]["snapshot"]["health"] == "ok"
            assert (await client.get(page, headers=collector)).status_code == 401
            assert (await client.get(page)).status_code == 401
            for url in ("/usage.html", "/connections.html"):
                assert marker in (await client.get(url, headers=read)).text
                assert marker not in (await client.get(url)).text

            failure = build_report({}, "failed", "demo test failure")
            assert (await client.post(ingest, headers=collector, json=failure)).status_code == 200
            after = (await client.get(page, headers=read)).json()["data"]
            assert after["totals"]["tokens"] == 345000
            assert after["snapshot"]["health"] == "failed"
            assert after["tiles"][0]["value"] == "采集失败"
            assert "正在显示上次可用快照" in (await client.get("/usage.html", headers=read)).text
            machine = (await client.get("/llms.txt?resource=usage", headers=read)).text
            assert "345000" in machine and "failed" in machine

    asyncio.run(exercise())


def test_dashboard_tasks_share_records_and_preserve_draft_on_conflict(tmp_path):
    import re
    from uuid import uuid4

    app_dir = tmp_path / "instance"
    initialize(app_dir, None)
    cfg = load_config(str(app_dir / "site.json"))
    app = create_app(cfg)
    path = "/tasks.html"
    api = "/api/v1/data/actions"
    writer = {"Authorization": f"Bearer {cfg.auth.write_token}"}

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with (httpx.AsyncClient(transport=transport, base_url="http://localhost") as human,
                    httpx.AsyncClient(transport=transport, base_url="http://localhost") as agent):
            assert (await human.get(path)).headers["location"] == "/dashboard-login?return_to=/tasks.html"
            assert (await agent.get("/api/v1/dashboard/tasks-summary")).status_code == 401
            login = await human.post("/dashboard-login", data={"token": cfg.auth.user_token, "return_to": path})
            assert login.status_code == 303 and login.headers["location"] == path
            form = await human.get(path)
            csrf = re.search(r'name="csrf_token" value="([0-9a-f]{64})"', form.text)[1]
            create = {"operation": "create", "request_id": uuid4().hex, "csrf_token": csrf,
                      "title": "检查数据导入", "why": "先用样例测试"}
            assert (await human.post(path, data={**create, "csrf_token": "invalid"})).status_code == 403
            assert (await human.post(path, headers={"Origin": "https://example.invalid"}, data=create)).status_code == 403
            assert (await human.post(path, data=create)).status_code == 303
            assert (await human.post(path, data=create)).status_code == 303

            records = (await agent.get(api, headers=writer)).json()["data"]["records"]
            matching = [record for record in records if record["title"] == create["title"]]
            assert len(matching) == 1
            task_id = matching[0]["id"]
            draft = {"operation": "update", "id": task_id, "expected_revision": matching[0]["revision"],
                     "request_id": uuid4().hex, "csrf_token": csrf, "title": "检查实际导入", "why": "我的备注"}
            fresh = await agent.post(api + "/operations", headers=writer, json={
                "operation": "update", "id": task_id, "expected_revision": matching[0]["revision"],
                "request_id": uuid4().hex, "data": {"title": "Agent 最新标题"},
            })
            conflict = await human.post(path, data=draft)
            assert conflict.status_code == 409
            assert "Agent 最新标题" in conflict.text
            assert 'value="检查实际导入"' in conflict.text and "我的备注" in conflict.text
            latest_revision = fresh.json()["revision"]
            assert (await human.post(path, data={**draft, "expected_revision": latest_revision})).status_code == 303

            record_path = api + "/records/" + task_id
            for operation, expected in (("complete", "completed"), ("reopen", "open")):
                before = (await agent.get(record_path, headers=writer)).json()
                reply = await human.post(path, data={
                    "operation": operation, "id": task_id, "expected_revision": before["revision"],
                    "request_id": uuid4().hex, "csrf_token": csrf,
                })
                assert reply.status_code == 303
                after = (await agent.get(record_path, headers=writer)).json()
                assert after["data"]["status"] == expected
                assert after["data"]["title"] == draft["title"]
            overview = await human.get("/")
            assert 'id="ov-tasks"' in overview.text and "检查实际导入" in overview.text
            assert "检查实际导入" not in (await agent.get("/")).text

    asyncio.run(exercise())
