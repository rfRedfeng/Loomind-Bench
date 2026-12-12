import asyncio
import json

import httpx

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
            assert "Atlas Core" not in index.text
            assert (await client.get("/llms-full.txt")).status_code == 401
            assert (await client.post("/mcp")).status_code == 401

    asyncio.run(exercise())
