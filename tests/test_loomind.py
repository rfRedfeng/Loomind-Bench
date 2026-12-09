"""Comprehensive verification suite for Loomind v2 core, MCP, web, plugins, and OSS hygiene."""
from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import select
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from loomind_bench.config import AuthConfig, CustomPageConfig, SiteConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.agent.mcp import create_mcp_server
from loomind_bench.seed import seed_from_json
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _make_demo_app(tmp_path: Path, auth_enabled: bool = False, usage_enabled: bool = False):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "test.db")
    cfg.config_file = None
    if usage_enabled:
        cfg.modules["usage"] = True
    if auth_enabled:
        cfg.auth = AuthConfig(
            enabled=True,
            read_token="read-secret-tok",
            write_token="write-secret-tok",
            cookie_name="loomind_k",
        )
    db = LoomindDB(tmp_path / "test.db", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    app = create_app(cfg, db)
    return cfg, db, app


def _tool_result_dict(res) -> dict:
    """Extract JSON payload from both MCP v2 CallToolResult and v1 tuple responses."""
    if isinstance(res, tuple):
        return res[1]["result"]
    return json.loads(res.content[0].text)


def _mcp_call(client: TestClient, method: str, params: dict, headers: dict | None = None):
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if headers:
        hdrs.update(headers)
    return client.post(
        "/mcp",
        headers=hdrs,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def test_demo_boot_and_all_pages(tmp_path: Path):
    cfg, db, app = _make_demo_app(tmp_path)
    with TestClient(app) as client:
        for route in (
            "/healthz",
            "/now",
            "/now/fragment",
            "/",
            "/projects",
            "/projects/atlas-core",
            "/ideas",
            "/calendar",
            "/activity",
            "/connections",
            "/settings",
            "/now.json",
            "/llms.txt",
        ):
            r = client.get(route)
            assert r.status_code == 200, (route, r.text[:200])
        assert client.get("/usage").status_code == 404
        assert client.get("/courses").status_code == 404
        assert client.get("/finance").status_code == 404
        assert client.get("/letters").status_code == 404


def test_parallel_claim_exclusivity_db_and_http(tmp_path: Path):
    _, db, app = _make_demo_app(tmp_path)

    # 1. Multi-thread direct DB contention on atlas-core
    def _claim_db(actor: str):
        return db.claim("atlas-core", note="work-" + actor, by=actor)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_claim_db, "worker-1")
        f2 = pool.submit(_claim_db, "worker-2")
        r1, r2 = f1.result(), f2.result()

    wins = [r for r in (r1, r2) if r.get("ok")]
    losses = [r for r in (r1, r2) if not r.get("ok")]
    assert len(wins) == 1
    assert len(losses) == 1
    assert losses[0]["reason"] == "already_claimed"

    # Same actor renewal succeeds
    renew = db.claim("atlas-core", note="renewed", by=wins[0]["by"])
    assert renew["ok"] and renew["renewed"] is True

    # 2. Multi-thread HTTP /mcp contention on docs-portal
    with TestClient(app) as client:
        def _claim_http(actor: str):
            resp = _mcp_call(
                client,
                "tools/call",
                {
                    "name": "loomind_claim",
                    "arguments": {"slug": "docs-portal", "note": "http-" + actor, "by": actor},
                },
            )
            assert resp.status_code == 200
            body = resp.json()
            txt = body["result"]["content"][0]["text"]
            return json.loads(txt)

        with ThreadPoolExecutor(max_workers=2) as pool:
            h1 = pool.submit(_claim_http, "http-agent-a")
            h2 = pool.submit(_claim_http, "http-agent-b")
            hr1, hr2 = h1.result(), h2.result()

        hwins = [r for r in (hr1, hr2) if r.get("ok")]
        hlosses = [r for r in (hr1, hr2) if not r.get("ok")]
        assert len(hwins) == 1
        assert len(hlosses) == 1
        assert hlosses[0]["reason"] == "already_claimed"


def test_claim_30min_ttl_expiry_and_takeover(tmp_path: Path):
    _, db, _ = _make_demo_app(tmp_path)
    t0 = 1_700_000_000.0
    c1 = db.claim("atlas-core", note="long task", by="agent-alpha", ttl_min=30, now_ts=t0)
    assert c1["ok"] is True

    st_active = db.get_status(now_ts=t0 + 10 * 60)
    assert any(c["slug"] == "atlas-core" for c in st_active["claimed"])
    assert not any(a["slug"] == "atlas-core" for a in st_active["available"])

    # After 31 minutes, lock expires automatically and returns to available
    st_expired = db.get_status(now_ts=t0 + 31 * 60)
    assert not any(c["slug"] == "atlas-core" for c in st_expired["claimed"])
    assert any(a["slug"] == "atlas-core" for a in st_expired["available"])

    # Another agent can immediately take over
    c2 = db.claim("atlas-core", note="takeover", by="agent-beta", now_ts=t0 + 31 * 60)
    assert c2["ok"] is True
    assert c2["by"] == "agent-beta"


def test_style_gate_progress_and_release_flow(tmp_path: Path):
    _, db, app = _make_demo_app(tmp_path)
    assert db.claim("atlas-core", note="cli task", by="agent-x")["ok"]

    with TestClient(app) as client:
        # Reject HH:MM timestamp
        bad_time = client.post(
            "/api/v1/progress",
            json={"slug": "atlas-core", "text": "12:30 completed test run", "by": "agent-x"},
        )
        assert bad_time.status_code == 422
        assert bad_time.json()["reason"] == "validation_failed"

        # Reject banned conversational phrasing
        bad_phrase = client.post(
            "/api/v1/progress",
            json={"slug": "atlas-core", "text": "他说先把 compaction CLI 跑通", "by": "agent-x"},
        )
        assert bad_phrase.status_code == 422

        # Valid progress + release
        good = client.post(
            "/api/v1/progress",
            json={
                "slug": "atlas-core",
                "text": "Retention compaction CLI implemented and all replay tests pass.",
                "next": "Write deployment guide → Tag v1.0 release",
                "by": "agent-x",
                "release": True,
            },
        )
        assert good.status_code == 200
        assert good.json()["released"] is True

        st = client.get("/now.json").json()
        assert not any(c["slug"] == "atlas-core" for c in st["claimed"])
        assert any(a["slug"] == "atlas-core" for a in st["available"])
        assert any(
            r["slug"] == "atlas-core" and "Retention compaction CLI" in r["what"]
            for r in st["recent"]
        )

        # Reflected in project detail & timeline
        tl = client.get("/api/v1/timeline", params={"slug": "atlas-core", "days": 7}).json()
        assert any("Retention compaction CLI" in item["summary"] for item in tl["items"])
        detail_html = client.get("/projects/atlas-core").text
        assert "Retention compaction CLI implemented and all replay tests pass." in detail_html


def test_idea_and_decision_blocking_behavior(tmp_path: Path):
    _, db, app = _make_demo_app(tmp_path)
    mcp = create_mcp_server(db, db.config)

    async def _run():
        res_idea = await mcp.call_tool(
            "loomind_idea",
            {
                "title": "Unified WAL Snapshot Check",
                "type": "技术思考",
                "stage": "方案",
                "body": "## Design\n\nVerify checkpoint frames during shutdown.",
                "project": "atlas-core",
            },
        )
        assert _tool_result_dict(res_idea)["ok"] is True

        # Non-blocking decision leaves project available
        res_nb = await mcp.call_tool(
            "loomind_decision",
            {
                "question": "Choose compression codec for archive",
                "options": ["zstd", "lz4"],
                "project": "docs-portal",
                "blocking": False,
            },
        )
        assert _tool_result_dict(res_nb)["ok"] is True
        st1 = db.get_status()
        assert any(a["slug"] == "docs-portal" for a in st1["available"])

        # Blocking decision removes project from available and blocks claim
        res_blk = await mcp.call_tool(
            "loomind_decision",
            {
                "question": "Approve breaking schema migration",
                "options": ["Approve", "Defer"],
                "project": "docs-portal",
                "blocking": True,
            },
        )
        assert _tool_result_dict(res_blk)["ok"] is True
        st2 = db.get_status()
        assert not any(a["slug"] == "docs-portal" for a in st2["available"])
        claim_res = db.claim("docs-portal", by="agent-1")
        assert claim_res["ok"] is False
        assert claim_res["reason"] == "blocked"

    asyncio.run(_run())

    with TestClient(app) as client:
        ideas_html = client.get("/ideas").text
        assert "Unified WAL Snapshot Check" in ideas_html


def test_auth_csrf_sse_and_plugin_ingest(tmp_path: Path):
    cfg, db, app = _make_demo_app(tmp_path, auth_enabled=True, usage_enabled=True)

    with TestClient(app) as client:
        # Public health check
        assert client.get("/healthz").status_code == 200
        # Protected endpoints without auth
        assert client.get("/now", follow_redirects=False).status_code == 302
        assert client.get("/now.json").status_code == 401
        assert _mcp_call(client, "tools/list", {}).status_code == 401

        # Read token can read status & timeline, cannot mutate
        read_hdr = {"Authorization": "Bearer read-secret-tok"}
        assert client.get("/now.json", headers=read_hdr).status_code == 200
        assert client.post("/api/v1/claim", headers=read_hdr, json={"slug": "atlas-core"}).status_code == 403

        r_mcp_read = _mcp_call(
            client,
            "tools/call",
            {"name": "loomind_claim", "arguments": {"slug": "atlas-core"}},
            headers=read_hdr,
        )
        assert r_mcp_read.status_code == 200
        mcp_read_body = r_mcp_read.json()
        assert ("error" in mcp_read_body) or (mcp_read_body.get("result", {}).get("isError") is True)
        assert db.get_status()["claimed"] == []

        # Cookie login + CSRF check
        login_bad = client.post("/login", data={"token": "wrong", "next": "/now"})
        assert login_bad.status_code == 401
        login_ok = client.post("/login", data={"token": "write-secret-tok", "next": "/now"}, follow_redirects=False)
        assert login_ok.status_code == 303

        # Missing X-Loomind-CSRF header fails
        csrf_fail = client.post("/api/v1/claim", json={"slug": "atlas-core", "by": "browser"})
        assert csrf_fail.status_code == 403

        # Origin mismatch fails
        origin_fail = client.post(
            "/api/v1/claim",
            headers={"X-Loomind-CSRF": "1", "Origin": "https://evil.example"},
            json={"slug": "atlas-core", "by": "browser"},
        )
        assert origin_fail.status_code == 403

        # Valid CSRF header + matching Origin succeeds
        csrf_ok = client.post(
            "/api/v1/claim",
            headers={"X-Loomind-CSRF": "1", "Origin": "http://testserver"},
            json={"slug": "atlas-core", "by": "browser", "note": "via ui"},
        )
        assert csrf_ok.status_code == 200
        assert csrf_ok.json()["ok"] is True

        # Plugin ingest via Bearer write token
        write_hdr = {"Authorization": "Bearer write-secret-tok"}
        git_ingest = client.post(
            "/api/v1/ingest/git-tracker",
            headers=write_hdr,
            json={
                "status": "ok",
                "payload": {
                    "projects": {
                        "atlas-core": {
                            "is_repo": True,
                            "visibility": "public",
                            "commits": [{"h": "abc1234", "d": time.strftime("%Y-%m-%d"), "s": "feat: WAL metrics"}],
                        }
                    }
                },
            },
        )
        assert git_ingest.status_code == 200

        usage_ingest = client.post(
            "/api/v1/ingest/usage-tracker",
            headers=write_hdr,
            json={
                "status": "ok",
                "payload": {
                    "generated": "2026-12-04 12:00",
                    "pc_status": "ok",
                    "sources": [{"key": "agent-alpha", "name": "Agent Alpha", "tokens": 5000, "input": 3000, "output": 1000, "cache": 1000, "cost": 0.15}],
                    "days": {time.strftime("%Y-%m-%d"): {"total": 5000, "byd": {"agent-alpha": 5000}}},
                    "day_cost": {time.strftime("%Y-%m-%d"): 0.15},
                    "models": [{"name": "model-pro", "tokens": 5000, "cost": 0.15}],
                    "agent_models": [{"key": "agent-alpha", "models": [{"name": "model-pro", "tokens": 5000, "cost": 0.15}]}],
                    "totals": {"tokens": 5000, "cost": 0.15},
                },
            },
        )
        assert usage_ingest.status_code == 200
        assert "Agent Alpha" in client.get("/usage", headers=read_hdr).text
        assert "git-tracker" in client.get("/connections", headers=read_hdr).text
        assert "feat: WAL metrics" in client.get("/activity", headers=read_hdr).text


def test_sse_stream_and_export_oss(tmp_path: Path):
    _, db, app = _make_demo_app(tmp_path)

    async def _check_sse():
        async with app.router.lifespan_context(app):
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/api/v1/stream",
                "raw_path": b"/api/v1/stream",
                "query_string": b"",
                "headers": [(b"host", b"testserver")],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
            }
            disconnect_event = asyncio.Event()
            status_holder = {}
            chunks: asyncio.Queue[str] = asyncio.Queue()

            async def receive():
                await disconnect_event.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                if message["type"] == "http.response.start":
                    status_holder["status"] = message["status"]
                elif message["type"] == "http.response.body":
                    body = message.get("body", b"")
                    if body:
                        await chunks.put(body.decode("utf-8"))

            task = asyncio.create_task(app(scope, receive, send))
            try:
                first_chunk = await asyncio.wait_for(chunks.get(), timeout=2.0)
                assert status_holder.get("status") == 200
                assert "event: connected" in first_chunk

                # Trigger mutation on DB -> publishes SSE update
                res = db.claim("atlas-core", note="sse-test", by="sse-agent")
                assert res["ok"] is True

                buf = ""
                deadline = asyncio.get_running_loop().time() + 2.0
                while "event: update" not in buf or "atlas-core" not in buf:
                    remaining = max(0.05, deadline - asyncio.get_running_loop().time())
                    buf += await asyncio.wait_for(chunks.get(), timeout=remaining)

                assert "event: update" in buf
                data_line = next(ln for ln in buf.splitlines() if ln.startswith("data: "))
                payload = json.loads(data_line.removeprefix("data: "))
                assert payload["type"] == "claim"
                assert payload["data"]["slug"] == "atlas-core"
            finally:
                disconnect_event.set()
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    asyncio.run(_check_sse())

    # Test export-oss produces clean standalone directory without instance/ or content/
    oss_dir = tmp_path / "oss-bundle"
    proc = subprocess.run(
        [sys.executable, "-m", "loomind", "export-oss", "--out", str(oss_dir), "--force"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Exported clean open-source tree" in proc.stdout
    assert (oss_dir / "loomind" / "server.py").exists()
    assert (oss_dir / "plugins" / "git-tracker" / "collector.py").exists()
    assert (oss_dir / "skills" / "loomind-setup" / "SKILL.md").exists()
    assert not (oss_dir / "instance").exists()
    assert not (oss_dir / "content").exists()


def test_stdio_mcp_subprocess_7_tools(tmp_path: Path):
    cfg_path = tmp_path / "site.json"
    demo_cfg = json.loads((ROOT / "examples" / "demo" / "site.json").read_text(encoding="utf-8"))
    demo_cfg["db_path"] = str(tmp_path / "stdio.db")
    cfg_path.write_text(json.dumps(demo_cfg), encoding="utf-8")

    cfg = load_config(str(cfg_path))
    db = LoomindDB(tmp_path / "stdio.db", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)

    proc = subprocess.Popen(
        [sys.executable, "-m", "loomind", "mcp", "--config", str(cfg_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(ROOT),
        env={**os.environ, "LOOMIND_ACTOR": "stdio-tester"},
    )
    try:
        assert proc.stdin and proc.stdout
        messages = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest", "version": "1.0"},
                    },
                }
            ),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "loomind_status", "arguments": {}},
                }
            ),
        ]
        for line in messages:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()

        responses = {}
        while len(responses) < 3:
            ready, _, _ = select.select([proc.stdout], [], [], 35.0)
            assert ready, "Timed out waiting for stdio MCP response"
            out_line = proc.stdout.readline()
            if not out_line:
                break
            msg = json.loads(out_line)
            if "id" in msg:
                responses[msg["id"]] = msg

        assert 1 in responses
        assert responses[1]["result"]["protocolVersion"] == "2025-11-25"
        assert 2 in responses
        tool_names = [t["name"] for t in responses[2]["result"]["tools"]]
        assert tool_names == [
            "loomind_pages",
            "loomind_page",
            "loomind_components",
            "loomind_page_component",
            "loomind_page_write",
            "loomind_page_layout",
            "loomind_status",
            "loomind_data",
            "loomind_claim",
            "loomind_release",
            "loomind_progress",
            "loomind_timeline",
            "loomind_idea",
            "loomind_decision",
            "loomind_connections",
            "loomind_schedule",
            "loomind_project_detail",
        ]
        assert 3 in responses
        status_payload = json.loads(responses[3]["result"]["content"][0]["text"])
        assert status_payload["focus"]["slug"] == "atlas-core"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_plugins_git_tracker_and_usage_aggregator(tmp_path: Path):
    # Test git-tracker collector dry-run against a real temp git repo
    repo_dir = tmp_path / "sample-repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    (repo_dir / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", "feat: initial commit"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE)

    p_cfg = tmp_path / "git-tracker.json"
    p_cfg.write_text(
        json.dumps(
            {
                "server_url": "http://127.0.0.1:8130",
                "repos": [
                    {"slug": "sample-pub", "mode": "local", "path": str(repo_dir), "visibility": "public"},
                    {"slug": "sample-int", "mode": "local", "path": str(repo_dir), "visibility": "internal"},
                ],
            }
        ),
        encoding="utf-8",
    )
    res = subprocess.run(
        [sys.executable, str(ROOT / "plugins" / "git-tracker" / "collector.py"), "--config", str(p_cfg), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(res.stdout)
    pub = out["payload"]["projects"]["sample-pub"]
    prv = out["payload"]["projects"]["sample-int"]
    assert pub["is_repo"] is True
    assert pub["commits"][0]["s"] == "feat: initial commit"
    assert prv["commits"][0]["s"] == "内部项目提交（细节不公开）"
    assert prv["commits"][0]["h"] == ""

    # Test usage-tracker aggregator with both breakdown and per-model payload shapes
    spec = importlib.util.spec_from_file_location("usage_col", str(ROOT / "plugins" / "usage-tracker" / "collector.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    agg = mod.aggregate_usage(
        {"sources": []},
        raw_samples=[
            (
                "agent-alpha",
                "Agent Alpha",
                {
                    "totals": {"totalTokens": 1000, "inputTokens": 400, "outputTokens": 200, "cacheReadTokens": 400, "totalCost": 0.05},
                    "daily": [
                        {
                            "date": "2026-12-04",
                            "totalTokens": 1000,
                            "totalCost": 0.05,
                            "modelBreakdowns": [{"modelName": "model-alpha", "inputTokens": 400, "outputTokens": 200, "cacheReadTokens": 400, "cost": 0.05}],
                        }
                    ],
                },
            ),
            (
                "agent-beta",
                "Agent Beta",
                {
                    "totals": {"totalTokens": 500, "inputTokens": 300, "outputTokens": 200, "costUSD": 0.02},
                    "daily": [
                        {
                            "date": "2026-12-04",
                            "totalTokens": 500,
                            "costUSD": 0.02,
                            "models": {"model-beta": {"inputTokens": 300, "outputTokens": 200}},
                        }
                    ],
                },
            ),
        ],
    )
    assert agg["totals"]["tokens"] == 1500
    assert agg["totals"]["cost"] == 0.07
    assert len(agg["sources"]) == 2


def test_custom_pages_isolation(tmp_path: Path):
    """Verify instance-private templates, static assets, custom_pages routes, and generic idea plugins stay outside core."""
    pages_dir = tmp_path / "pages"
    static_dir = tmp_path / "static"
    pages_dir.mkdir(parents=True, exist_ok=True)
    static_dir.mkdir(parents=True, exist_ok=True)

    (pages_dir / "notes.html").write_text(
        "{% extends 'base.html' %}\n"
        "{% block content %}\n"
        "<h1>{{ data.heading }}</h1>\n"
        "<div class='md'>{{ md_to_html(data.body or '') }}</div>\n"
        "{% endblock %}\n",
        encoding="utf-8",
    )
    (static_dir / "custom.css").write_text(".custom-hook-marker { border-left: 2px solid var(--accent); }\n", encoding="utf-8")

    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.db_path = str(tmp_path / "custom.db")
    cfg.config_file = None
    cfg.extra_templates_dir = str(pages_dir)
    cfg.extra_static_dir = str(static_dir)
    cfg.custom_pages = [
        CustomPageConfig(
            id="private-notes",
            label="Private Notes",
            route="/private-notes",
            template="notes.html",
            kv_key="private_notes",
            page_class="page--read",
        )
    ]

    db = LoomindDB(tmp_path / "custom.db", cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    db.set_kv("private_notes", {"heading": "Isolated Workspace Notes", "body": "**Rendered** safely via hook."})
    app = create_app(cfg, db)

    with TestClient(app) as client:
        r_page = client.get("/private-notes")
        assert r_page.status_code == 200
        assert "Isolated Workspace Notes" in r_page.text
        assert "<b>Rendered</b> safely via hook." in r_page.text
        assert "/custom-static/custom.css" in r_page.text
        assert 'href="/private-notes"' in r_page.text

        r_css = client.get("/custom-static/custom.css")
        assert r_css.status_code == 200
        assert "custom-hook-marker" in r_css.text

        # Collector snapshots do not grant permission to create business ideas
        r_ing = client.post(
            "/api/v1/ingest/markdown-notes",
            json={
                "status": "ok",
                "payload": {
                    "kind": "ideas",
                    "items": [{"slug": "hooked-idea", "title": "Pluggable Idea Draft", "body": "Notes body"}],
                },
            },
        )
        assert r_ing.status_code == 200
        ideas = db.list_ideas()
        assert not any(i["slug"] == "hooked-idea" for i in ideas)
        assert db.get_plugin_data("markdown-notes")["payload"]["kind"] == "ideas"


def test_mcp_v2_modern_protocol_and_healthz(tmp_path: Path):
    import mcp.types as mt

    _, _, app = _make_demo_app(tmp_path)
    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        mcp_info = hz.json()["mcp"]
        assert mcp_info["sdk_version"]
        assert mcp_info["server_class"] in ("MCPServer", "FastMCP")
        assert mcp_info["latest_protocol_version"] == str(mt.LATEST_PROTOCOL_VERSION)
        assert str(mt.LATEST_PROTOCOL_VERSION) in mcp_info["supported_protocol_versions"]

        if mcp_info["sdk_major"] >= 2:
            assert mcp_info["latest_protocol_version"] == "2026-07-28"
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            r_list = client.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/list",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}},
            )
            assert r_list.status_code == 200
            tool_names = [t["name"] for t in r_list.json()["result"]["tools"]]
            assert len(tool_names) == 17

            r_claim = client.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "loomind_claim",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "loomind_claim",
                        "arguments": {"slug": "atlas-core", "note": "modern-2026", "by": "modern-agent"},
                        "_meta": meta,
                    },
                },
            )
            assert r_claim.status_code == 200
            claim_payload = json.loads(r_claim.json()["result"]["content"][0]["text"])
            assert claim_payload["ok"] is True
            assert claim_payload["by"] == "modern-agent"


def test_modern_web_design_and_security_headers(tmp_path: Path):
    _, db, app = _make_demo_app(tmp_path, auth_enabled=True)
    db.claim("atlas-core", note="ui check", by="ui-agent")

    with TestClient(app) as client:
        login_page = client.get("/login")
        assert login_page.status_code == 200
        assert login_page.headers["x-content-type-options"] == "nosniff"
        assert login_page.headers["x-frame-options"] == "DENY"
        assert login_page.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "permissions-policy" in login_page.headers
        assert 'name="color-scheme"' in login_page.text
        assert 'for="login-token"' in login_page.text

        client.post("/login", data={"token": "write-secret-tok", "next": "/now"}, follow_redirects=False)

        now_resp = client.get("/now")
        assert now_resp.status_code == 200
        assert now_resp.headers["x-content-type-options"] == "nosniff"
        assert 'class="skip-link"' in now_resp.text
        assert 'id="toast-stack"' in now_resp.text
        assert 'aria-live="polite"' in now_resp.text
        assert 'class="wb-kpis"' in now_resp.text
        assert 'data-confirm-label=' in now_resp.text

        proj_resp = client.get("/projects/atlas-core")
        assert proj_resp.status_code == 200
        assert 'role="tablist"' in proj_resp.text
        assert 'role="tabpanel"' in proj_resp.text

        settings_resp = client.get("/settings")
        assert settings_resp.status_code == 200
        assert app.state.mcp_info["sdk_version"] in settings_resp.text
        assert app.state.mcp_info["latest_protocol_version"] in settings_resp.text

    css_text = (ROOT / "loomind" / "static" / "workbench.css").read_text(encoding="utf-8")
    for token in ("--on-accent", "prefers-reduced-motion", "tabular-nums", ":focus-visible"):
        assert token in css_text

    js_text = (ROOT / "loomind" / "static" / "app.js").read_text(encoding="utf-8")
    assert "showToast" in js_text
    assert "alert(" not in js_text


def test_oss_privacy_audit():
    encoded_terms = [
        "cmVkZmVuZw==",
        "aGEuMDU0MTY3",
        "MDU0MTY3",
        "5aSp5YeM",
        "L21udC9kLw==",
        "5bCP6Zuo",
        "5ZaD5ZaD",
        "57qi5p6r",
        "aGVybWVz",
        "Y29kZXg=",
        "Y2xhdWRl",
        "Z2VtaW5p",
        "a2ltaQ==",
        "cXdlbg==",
        "b3BlbmNsYXc=",
        "YW50aWdyYXZpdHk=",
        "bWFpYm90",
        "b2JzaWRpYW4=",
        "Y2N1c2FnZQ==",
        "bGV0dGVycy5odG1s",
        "ZmluYW5jZS5odG1s",
        "5p2l5L+h",
        "5q+P5ZGo6K++56iL",
        "5q+V6K6+",
        "bHVtb3Jh",
        "5YWJ6ZqF",
        "Z2hkZXZpY2U=",
        "Z2hyb3V0ZXI=",
        "bWFwbGVu",
        "54+g5rGf",
        "bGFibG9vbQ==",
        "eGlhbW8=",
        "6ZW/5aSP",
        "bWljcG9k",
        "bWVzaC1ubQ==",
        "6Z2S5pil5piv5LiA56eN6JOd6Imy",
        "5YWt6L+e6JCM",
    ]
    forbidden = [base64.b64decode(t).decode("utf-8").lower() for t in encoded_terms]
    targets = ["loomind", "plugins", "skills", "examples", "tests", "pyproject.toml"]
    if (ROOT / "README_OSS.md").exists():
        targets.append("README_OSS.md")
    elif (ROOT / "README.md").exists():
        targets.append("README.md")
    violations = []

    for t in targets:
        p = ROOT / t
        if not p.exists():
            continue
        if p.is_file():
            files = [p]
        else:
            files = [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts and not f.suffix == ".pyc"]
        for f in files:
            txt_lower = f.read_text(encoding="utf-8", errors="replace").lower()
            for term in forbidden:
                if term in txt_lower:
                    violations.append("%s contains forbidden token (%d chars)" % (f.relative_to(ROOT), len(term)))
    assert not violations, violations
