import asyncio

import httpx

from loomind_bench.config import AuthConfig, SiteConfig
from loomind_bench.web import user_session
from loomind_bench.web.auth import MCPAuthASGIApp
from loomind_bench.web.server import create_app


def test_user_login_and_ai_tokens_have_separate_permissions(tmp_path, monkeypatch):
    config = SiteConfig(
        config_file=str(tmp_path / "site.json"),
        db_path=str(tmp_path / "auth.db"),
        auth=AuthConfig(enabled=True, user_token="user-secret", read_token="ai-read", write_token="ai-write"),
    )
    monkeypatch.setattr(user_session, "SESSION_AGE", 3600)
    app = create_app(config)

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        csrf = {"X-Loomind-CSRF": "1", "Origin": "https://loomind.test"}
        async with (
            httpx.AsyncClient(transport=transport, base_url="https://loomind.test") as browser,
            httpx.AsyncClient(transport=transport, base_url="https://loomind.test") as agent,
        ):
            for token in ("ai-read", "ai-write"):
                login = await browser.post("/api/v1/login", json={"token": token})
                assert login.status_code == 401
                assert not login.cookies
            assert (await browser.get("/api/v1/pages")).status_code == 401
            assert (await agent.get("/api/v1/pages", headers={"Authorization": "Bearer user-secret"})).status_code == 401

            read = {"Authorization": "Bearer ai-read"}
            write = {"Authorization": "Bearer ai-write"}
            shared = await agent.get("/api/v1/theme", headers=read)
            assert shared.status_code == 200
            assert (await agent.put("/api/v1/theme", headers=read, json=shared.json())).status_code == 403
            assert (await agent.put("/api/v1/theme", headers=write, json=shared.json())).status_code == 200

            login = await browser.post("/api/v1/login", json={"token": "user-secret"})
            assert login.status_code == 200
            cookie = login.cookies[config.auth.cookie_name]
            assert "user-secret" not in login.headers["Set-Cookie"]
            assert "HttpOnly" in login.headers["Set-Cookie"]
            assert "Secure" in login.headers["Set-Cookie"]
            assert (await browser.get("/api/v1/session")).json()["role"] == "write"
            assert (await browser.get("/api/v1/pages")).status_code == 200
            assert browser.cookies[config.auth.cookie_name] != cookie
            # Test the MCP authentication wrapper independently of route mounting.
            async def accepted(scope, receive, send):
                await send({"type": "http.response.start", "status": 204, "headers": []})
                await send({"type": "http.response.body"})

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=MCPAuthASGIApp(accepted, config)),
                base_url="https://loomind.test", cookies=browser.cookies,
            ) as mcp:
                assert (await mcp.post("/mcp")).status_code == 401
                assert (await mcp.post("/mcp", headers=read)).status_code == 204

            theme = (await browser.get("/api/v1/theme")).json()
            assert (await browser.put("/api/v1/theme", json=theme)).status_code == 403
            assert (await browser.put("/api/v1/theme", headers=csrf, json=theme)).status_code == 200
            assert (await browser.post("/api/v1/logout", headers=csrf)).status_code == 200
            assert (await browser.get("/api/v1/pages")).status_code == 401

            agent.cookies.set(config.auth.cookie_name, "ai-write")
            assert (await agent.get("/api/v1/pages")).status_code == 401

    asyncio.run(exercise())
