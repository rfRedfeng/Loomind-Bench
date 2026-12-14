"""Run a P1 Core Engine demo on a fresh loopback port and exercise RecordTable, KanbanBoard, ChartCard, and ChartCard ViewRef in Chromium."""
import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


async def build_p1(cfg):
    from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.identity import principal_for_token

    db = LoomindDB(cfg.resolved_db_path(), cfg)
    server = create_mcp_server(db, cfg)

    async def call(**args):
        result = await server.call_tool("loomind_app", args)
        if isinstance(result, tuple):
            payload = result[1]["result"]
        else:
            content = getattr(result, "content", result)
            payload = json.loads(content[0].text)
        if not payload.get("ok"):
            raise RuntimeError(payload)
        return payload

    token = auth_principal_var.set(principal_for_token(cfg.auth.agents["builder"].token, cfg, "mcp"))
    try:
        prev = await call(action="preview", spec={
            "id": "work_board",
            "label": "P1 工作台",
            "collection": {
                "id": "work_items",
                "fields": [
                    {"id": "title", "type": "text", "label": "事项", "role": "title", "required": True},
                    {"id": "status", "type": "enum", "label": "状态", "options": ["待办", "进行中", "已完成"], "default": "待办"},
                    {"id": "hours", "type": "number", "label": "工时", "default": 1},
                    {"id": "due", "type": "date", "label": "日期"},
                    {"id": "tags", "type": "tags", "label": "标签"},
                ],
            },
            "views": [
                {"id": "table", "type": "RecordTable", "source": "dataset.work_items", "actions": ["create", "update", "delete"]},
                {"id": "board", "type": "KanbanBoard", "source": "dataset.work_items", "actions": ["create", "update", "delete"], "group_field": "status"},
                {"id": "hours_chart", "type": "ChartCard", "source": "dataset.work_items", "chart": {"group_by": "status", "metric_op": "sum", "metric_field": "hours", "label": "各状态工时"}},
            ],
        })
        pub = await call(action="publish", plan_id=prev["plan_id"], request_id="p1-init")
        pin_prev = await call(
            action="preview", mode="patch", app_id="work_board", expected_revision=pub["config_revision"],
            operations=[{"action": "pin_to_overview", "target": "hours_chart"}],
        )
        await call(action="publish", plan_id=pin_prev["plan_id"], request_id="p1-pin")
    finally:
        from loomind_bench.agent.mcp import auth_principal_var
        auth_principal_var.reset(token)


def serve(out_dir: Path, port: int):
    import uvicorn
    from loomind_bench.config import load_config
    from loomind_bench.web.server import create_app

    config = out_dir / "site.json"
    for key in ("USER_TOKEN", "READ_TOKEN", "WRITE_TOKEN", "AUTH_ENABLED", "HOST", "PORT"):
        os.environ.pop("LOOMIND_" + key, None)
    auth = {
        "enabled": True,
        "user_token": secrets.token_urlsafe(),
        "read_token": secrets.token_urlsafe(),
        "agents": {
            "builder": {"token": secrets.token_urlsafe(), "role": "write", "resources": ["*"]},
        },
    }
    config.write_text(json.dumps({
        "db_path": "loomind.db", "host": "127.0.0.1", "port": port,
        "auth": auth, "base_url": f"http://127.0.0.1:{port}",
    }, indent=2), encoding="utf-8")
    site = load_config(str(config))
    asyncio.run(build_p1(site))
    uvicorn.run(create_app(config=site), host="127.0.0.1", port=port)


def check(browser, base: str, width: int, user_token: str):
    from playwright.sync_api import expect
    page = browser.new_context(viewport={"width": width, "height": 844}).new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    def check_width():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"horizontal overflow at {width}: {page.url}"

    try:
        page.goto(base + "/work_board")
        tok_input = page.get_by_label("用户令牌", exact=True)
        tok_input.fill(user_token)
        tok_input.press("Enter")

        expect(page.get_by_role("button", name="新增记录")).to_be_visible()
        page.get_by_role("button", name="新增记录").click()
        item_name = f"核心任务{width}"
        page.get_by_label("新增 事项").fill(item_name)
        page.get_by_label("新增 工时").fill("5")
        page.get_by_role("button", name="提交新增").click()

        expect(page.locator(".p1-data-table")).to_contain_text(item_name)
        expect(page.locator("[data-kanban-col='待办']")).to_contain_text(item_name)

        # Move status from 待办 -> 进行中 via KanbanBoard accessible select
        page.get_by_label(f"切换「{item_name}」状态").select_option("进行中")
        expect(page.locator("[data-kanban-col='进行中']")).to_contain_text(item_name)
        check_width()

        # Verify ChartCard & Overview ViewRef both show live data
        expect(page.locator(".p1-chart-shell")).to_contain_text("各状态工时")
        overview = page.context.new_page()
        overview.on("pageerror", lambda err: errors.append(str(err)))
        overview.goto(base + "/overview")
        expect(overview.locator("body")).to_contain_text("来自 P1 工作台 · 各状态工时")
        overview.close()

        assert not errors, errors
        print(width, "P1 RecordTable + KanbanBoard + ChartCard + ViewRef OK", flush=True)
    finally:
        page.context.close()


def main():
    from playwright.sync_api import sync_playwright
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as root:
        out_dir = Path(root) / "p1-demo"
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [os.getenv("BENCH_PYTHON", sys.executable), __file__, "--serve", str(out_dir), "--port", str(port)]
        server = subprocess.Popen(cmd, stdout=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("P1 Demo exited before startup")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("P1 Demo unavailable")
            auth = json.loads((out_dir / "site.json").read_text())["auth"]
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                for width in (1280, 390):
                    check(browser, f"http://127.0.0.1:{port}", width, auth["user_token"])
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        idx = sys.argv.index("--serve")
        p_idx = sys.argv.index("--port")
        serve(Path(sys.argv[idx + 1]), int(sys.argv[p_idx + 1]))
    else:
        main()
