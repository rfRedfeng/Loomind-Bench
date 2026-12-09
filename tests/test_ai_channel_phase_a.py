"""Isolated acceptance checks for AI channel phase A."""
from __future__ import annotations

import asyncio
import io
import json
import urllib.error
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import mcp.types as mcp_types
import pytest

from loomind_bench.config import AuthConfig, SiteConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.seed import seed_from_json
from loomind_bench.web.server import create_app
from plugins import collector_sdk


ROOT = Path(__file__).resolve().parents[1]
READ_TOKEN = "phase-a-read-token"
WRITE_TOKEN = "phase-a-write-token"


def _workspace(tmp_path: Path, *, auth: bool = True):
    cfg = load_config(str(ROOT / "examples" / "demo" / "site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.db")
    cfg.auth = AuthConfig(
        enabled=auth,
        user_token="phase-a-browser-token",
        read_token=READ_TOKEN,
        write_token=WRITE_TOKEN,
    )
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    seed_from_json(ROOT / "examples" / "demo" / "seed.json", db)
    return cfg, db, create_app(cfg, db)


def test_workspace_assets_require_read_auth_and_hide_source_files(tmp_path: Path):
    cfg, _, app = _workspace(tmp_path)
    pages = tmp_path / "pages"
    page_dir = pages / "private"
    component_dir = tmp_path / "components" / "WeatherCard"
    static_dir = tmp_path / "custom-static"
    page_dir.mkdir(parents=True)
    component_dir.mkdir(parents=True)
    static_dir.mkdir(parents=True)
    cfg.extra_static_dir = str(static_dir)

    (page_dir / "page.json").write_text(json.dumps({"id": "private", "route": "/private", "label": "Private"}), encoding="utf-8")
    (page_dir / "data.json").write_text('{"secret":"page-data-marker"}', encoding="utf-8")
    (pages / "private.js").write_text("window.__LOOMIND_PAGES__ = {};", encoding="utf-8")
    (component_dir / "component.json").write_text(json.dumps({"id": "WeatherCard", "dataSchema": {"type": "object"}}), encoding="utf-8")
    (component_dir / "index.js").write_text("window.__LOOMIND_COMPONENTS__ = {};", encoding="utf-8")
    (component_dir / "index.tsx").write_text("private source", encoding="utf-8")
    (component_dir / "credentials.json").write_text('{"secret":"component-data-marker"}', encoding="utf-8")
    (static_dir / "custom.css").write_text(".marker { color: red; }", encoding="utf-8")
    (static_dir / "private.json").write_text('{"secret":"static-data-marker"}', encoding="utf-8")
    (static_dir / "script.js").write_text("window.privateData = true;", encoding="utf-8")

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            assert (await client.get("/custom-pages/private.js")).status_code == 401
            assert (await client.get("/custom-components/WeatherCard/component.json")).status_code == 401
            assert (await client.get("/custom-static/custom.css")).status_code == 401

            read = {"Authorization": f"Bearer {READ_TOKEN}"}
            page_js = await client.get("/custom-pages/private.js", headers=read)
            assert page_js.status_code == 200
            assert page_js.headers["cache-control"] == "private, no-store"
            assert (await client.get("/custom-components/WeatherCard/component.json", headers=read)).status_code == 200
            assert (await client.get("/custom-components/WeatherCard/index.js", headers=read)).status_code == 200
            assert (await client.get("/custom-static/custom.css", headers=read)).status_code == 200

            assert (await client.get("/custom-pages/private/data.json", headers=read)).status_code == 404
            assert (await client.get("/custom-pages/private/page.json", headers=read)).status_code == 404
            assert (await client.get("/custom-components/WeatherCard/index.tsx", headers=read)).status_code == 404
            assert (await client.get("/custom-components/WeatherCard/credentials.json", headers=read)).status_code == 404
            assert (await client.get("/custom-static/private.json", headers=read)).status_code == 404
            assert (await client.get("/custom-static/script.js", headers=read)).status_code == 404

    asyncio.run(exercise())


def test_mcp_discover_requires_auth_and_reports_supported_versions(tmp_path: Path):
    _, _, app = _workspace(tmp_path)
    protocol = str(mcp_types.LATEST_PROTOCOL_VERSION)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                request = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "server/discover",
                    "params": {
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": protocol,
                            "io.modelcontextprotocol/clientCapabilities": {},
                            "io.modelcontextprotocol/clientInfo": {"name": "phase-a-acceptance", "version": "1.0"},
                        }
                    },
                }
                headers = {
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "MCP-Protocol-Version": protocol,
                    "Mcp-Method": "server/discover",
                }
                assert (await client.post("/mcp", headers=headers, json=request)).status_code == 401
                headers["Authorization"] = f"Bearer {READ_TOKEN}"
                response = await client.post("/mcp", headers=headers, json=request)
                assert response.status_code == 200, response.text
                assert protocol in response.json()["result"]["supportedVersions"]

    asyncio.run(exercise())


def test_collector_sdk_registers_reports_and_reads_back_in_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg, db, app = _workspace(tmp_path)
    db.set_kv("sources", {"sources": []})
    with db._connect() as conn:
        before = conn.execute("SELECT revision FROM site_kv WHERE key='sources'").fetchone()[0]
    class _Response:
        def __init__(self, body: bytes):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return self.body

    def _urlopen(request, timeout=20):
        parsed = urlsplit(request.full_url)
        async def request_to_app():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                return await client.request(
                    request.get_method(), parsed.path + (("?" + parsed.query) if parsed.query else ""),
                    headers=dict(request.header_items()), content=request.data,
                )

        response = asyncio.run(request_to_app())
        if response.status_code >= 400:
            raise urllib.error.HTTPError(
                request.full_url, response.status_code, response.text,
                response.headers, io.BytesIO(response.content),
            )
        return _Response(response.content)

    monkeypatch.setattr(collector_sdk.urllib.request, "urlopen", _urlopen)
    monkeypatch.setenv("LOOMIND_PHASE_A_TOKEN", WRITE_TOKEN)
    report = collector_sdk.build_report({"synthetic": {"rows": 3}})
    result = collector_sdk.deliver(
        {
            "server_url": "http://isolated-workspace.invalid",
            "plugin_id": "phase-a-probe",
            "token_env": "LOOMIND_PHASE_A_TOKEN",
            "registration": {
                "name": "Phase A Probe",
                "sources": [{"id": "phase-a-source", "name": "Phase A Source", "scope": "synthetic"}],
            },
        },
        "phase-a-probe",
        report,
    )
    assert result == 0

    with db._connect() as conn:
        after = conn.execute("SELECT revision FROM site_kv WHERE key='sources'").fetchone()[0]
    assert after == before + 1
    connections = db.get_connections()
    assert any(plugin["plugin_id"] == "phase-a-probe" and plugin["registered"] for plugin in connections["plugins"])
    assert any(source["id"] == "phase-a-source" and source["plugin_id"] == "phase-a-probe" for source in connections["sources"])
    assert db.get_plugin_data("phase-a-probe")["payload"] == {"synthetic": {"rows": 3}}
