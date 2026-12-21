"""Run an R2 cross-source daily-work demo on a fresh loopback port and exercise 1280px/390px, restart recovery, and usage degradation in Chromium."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo


TZ_NAME = "Asia/Shanghai"


def _today_and_prev() -> tuple[str, str, str]:
    now = datetime.now(ZoneInfo(TZ_NAME))
    today = now.date().isoformat()
    prev = (now.date() - timedelta(days=1)).isoformat()
    return today, prev, now.isoformat(timespec="seconds")


async def build_r2(cfg):
    from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
    from loomind_bench.core.datasets import DatasetStore
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.identity import principal_for_token

    db = LoomindDB(cfg.resolved_db_path(), cfg)
    server = create_mcp_server(db, cfg)

    today, prev, now_iso = _today_and_prev()
    db.register_plugin(
        "usage-tracker",
        {
            "name": "Usage Tracker",
            "heartbeat_timeout_seconds": 3600,
            "stale_after_seconds": 86400,
            "sources": [{"id": "usage-local", "name": "Local Usage"}],
        },
    )
    db.ingest_plugin(
        "usage-tracker",
        {
            "timezone": TZ_NAME,
            "generated": now_iso,
            "days": {prev: {"total": 800}, today: {"total": 1200}},
            "day_cost": {prev: 0.08, today: 0.12},
            "totals": {"tokens": 2000, "cost": 0.20},
        },
        status="ok",
        report_id="r2-browser-init",
        collected_at=now_iso,
        data_at=now_iso,
        source_results=[{"source_id": "usage-local", "status": "ok", "count": 2, "data_at": now_iso}],
    )

    datasets_dir = Path(cfg.config_file).parent / "datasets"
    ds_store = DatasetStore(datasets_dir)
    ds_store.create_dataset({
        "id": "daily_tasks",
        "label": "日常任务",
        "version": 1,
        "fields": [
            {"id": "title", "type": "text", "label": "任务", "role": "title", "required": True},
            {"id": "completed", "type": "boolean", "label": "完成", "role": "completed", "default": False},
        ],
    })
    ds_store.create("daily_tasks", {"title": "核对每日构建", "completed": False}, principal_id="seed", request_id="r2-t1")
    ds_store.create("daily_tasks", {"title": "确认发布清单", "completed": False}, principal_id="seed", request_id="r2-t2")
    ds_store.create("daily_tasks", {"title": "归档昨日记录", "completed": True}, principal_id="seed", request_id="r2-t3")

    async def call(tool="loomind_app", **args):
        result = await server.call_tool(tool, args)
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
        prev_res = await call(
            action="preview",
            spec={
                "id": "daily-work",
                "label": "每日工作",
                "route": "/daily-work",
                "purpose": "列出还没完成的任务并显示今天用了多少 Token",
                "views": [
                    {
                        "id": "open-tasks",
                        "type": "TaskList",
                        "heading": "待完成任务",
                        "source": "dataset.daily_tasks",
                        "default_filter": {"completed": False},
                        "actions": ["create", "update", "delete"],
                    },
                    {
                        "id": "today-tokens",
                        "type": "Metric",
                        "heading": "今日 Token",
                        "source": "usage:projection:today_tokens",
                        "actions": ["read"],
                    },
                ],
                "pin_to_overview": ["today-tokens"],
            },
        )
        await call(action="publish", plan_id=prev_res["plan_id"], request_id="r2-daily-work-init")
    finally:
        auth_principal_var.reset(token)


def serve(out_dir: Path, port: int):
    import uvicorn
    from loomind_bench.config import load_config
    from loomind_bench.web.server import create_app

    config = out_dir / "site.json"
    for key in ("USER_TOKEN", "READ_TOKEN", "WRITE_TOKEN", "AUTH_ENABLED", "HOST", "PORT"):
        os.environ.pop("LOOMIND_" + key, None)
    first_boot = not config.exists()
    if first_boot:
        auth = {
            "enabled": True,
            "user_token": secrets.token_urlsafe(),
            "read_token": secrets.token_urlsafe(),
            "agents": {
                "builder": {"token": secrets.token_urlsafe(), "role": "write", "resources": ["*"]},
            },
        }
        config.write_text(
            json.dumps(
                {
                    "db_path": "loomind.db",
                    "host": "127.0.0.1",
                    "port": port,
                    "display_time_zone": TZ_NAME,
                    "modules": {"usage": True},
                    "semantic_search": {"enabled": False},
                    "auth": auth,
                    "base_url": f"http://127.0.0.1:{port}",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    site = load_config(str(config))
    if first_boot:
        asyncio.run(build_r2(site))
    uvicorn.run(create_app(config=site), host="127.0.0.1", port=port, log_level="warning")


def _wait_for_port(server: subprocess.Popen, port: int):
    for _ in range(150):
        if server.poll() is not None:
            raise RuntimeError("R2 Demo exited before startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError("R2 Demo unavailable")


def _start_server(out_dir: Path, port: int) -> subprocess.Popen:
    cmd = [os.getenv("BENCH_PYTHON", sys.executable), __file__, "--serve", str(out_dir), "--port", str(port)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL)
    _wait_for_port(proc, port)
    return proc


def _stop_server(proc: subprocess.Popen):
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def ingest_1500(out_dir: Path, *, yesterday_only: bool = False):
    from loomind_bench.config import load_config
    from loomind_bench.core.db import LoomindDB

    cfg = load_config(str(out_dir / "site.json"))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    today, prev, now_iso = _today_and_prev()
    db.ingest_plugin(
        "usage-tracker",
        {
            "timezone": TZ_NAME,
            "generated": now_iso,
            "days": {prev: {"total": 800}} if yesterday_only else {prev: {"total": 800}, today: {"total": 1500}},
            "day_cost": {prev: 0.08} if yesterday_only else {prev: 0.08, today: 0.15},
            "totals": {"tokens": 800, "cost": 0.08} if yesterday_only else {"tokens": 2300, "cost": 0.23},
        },
        status="ok",
        report_id="r2-browser-yesterday" if yesterday_only else "r2-browser-update-1500",
        collected_at=now_iso,
        data_at=now_iso,
        source_results=[{"source_id": "usage-local", "status": "ok", "count": 2, "data_at": now_iso}],
    )


def check(browser, out_dir: Path, port: int, width: int, user_token: str, initial_server: subprocess.Popen):
    from playwright.sync_api import expect

    base = f"http://127.0.0.1:{port}"
    server = initial_server
    page = browser.new_context(viewport={"width": width, "height": 844}).new_page()
    page.set_default_timeout(8000)
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    def check_width():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"horizontal overflow at {width}: {page.url}"

    try:
        # 1. Login and verify /daily-work (2 open tasks + 1,200 tokens)
        page.goto(base + "/daily-work")
        tok_input = page.get_by_label("用户令牌", exact=True)
        tok_input.fill(user_token)
        tok_input.press("Enter")

        expect(page.locator("body")).to_contain_text("当前筛选 2 条")
        expect(page.locator("body")).to_contain_text("核对每日构建")
        expect(page.locator("body")).to_contain_text("确认发布清单")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?200\s*tokens"))
        check_width()

        # 2. Verify Overview (/) pinned ViewRef shows 1,200 tokens
        page.goto(base + "/")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?200\s*tokens"))
        expect(page.locator("body")).to_contain_text("查看 每日工作")
        check_width()

        # 3. Tick one task on /daily-work -> open drops to 1, toggle shows all 3
        page.goto(base + "/daily-work")
        page.locator(".task-list-item input.task-checkbox").first.click()
        expect(page.locator("body")).to_contain_text("当前筛选 1 条")
        page.get_by_role("button", name="显示全部").click()
        expect(page.locator("body")).to_contain_text("共 3 条")
        page.get_by_role("button", name="仅看未完成").click()
        expect(page.locator("body")).to_contain_text("当前筛选 1 条")

        # 4. Update today's usage snapshot to 1500 (cumulative 2300) -> verify both pages show 1,500
        subprocess.run(
            [os.getenv("BENCH_PYTHON", sys.executable), __file__, "--ingest-1500", str(out_dir)],
            check=True,
        )
        page.reload()
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))
        page.goto(base + "/")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))

        # 5. Restart server cleanly (Agent disconnected, zero model) -> verify persistence & adding new task
        page.goto("about:blank")
        _stop_server(server)
        server = _start_server(out_dir, port)
        page.goto(base + "/daily-work")
        expect(page.locator("body")).to_contain_text("当前筛选 1 条")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))
        page.get_by_label("新增任务").fill("重启后新增任务")
        page.get_by_role("button", name="添加").click()
        expect(page.locator("body")).to_contain_text("当前筛选 2 条")
        expect(page.locator("body")).to_contain_text("重启后新增任务")
        check_width()

        # A healthy collector without a sample today must not appear broken.
        subprocess.run(
            [os.getenv("BENCH_PYTHON", sys.executable), __file__, "--ingest-yesterday", str(out_dir)],
            check=True,
        )
        for path in ("/daily-work", "/"):
            page.goto(base + path)
            expect(page.locator("body")).to_contain_text("暂无样本")
            expect(page.locator("body")).not_to_contain_text("采集失败")
            check_width()

        # 6. Disable Usage module & restart -> verify Usage degrades while TaskList continues working
        page.goto("about:blank")
        _stop_server(server)
        site_doc = json.loads((out_dir / "site.json").read_text(encoding="utf-8"))
        site_doc["modules"] = {"usage": False}
        (out_dir / "site.json").write_text(json.dumps(site_doc, indent=2), encoding="utf-8")
        server = _start_server(out_dir, port)

        page.goto(base + "/daily-work")
        expect(page.locator("body")).to_contain_text("用量模块已停用")
        expect(page.locator("body")).to_contain_text("当前筛选 2 条")
        expect(page.locator("body")).to_contain_text("重启后新增任务")
        check_width()

        page.goto(base + "/")
        expect(page.locator("body")).to_contain_text("用量模块已停用")
        check_width()

        assert not errors, errors
        print(width, "R2 daily-work + Overview ViewRef + Restart + Usage degradation OK", flush=True)
    finally:
        page.context.close()
        if server.poll() is None:
            _stop_server(server)


def run_for_width(pw, width: int):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as root:
        out_dir = Path(root) / f"r2-demo-{width}"
        out_dir.mkdir(parents=True, exist_ok=True)
        server = _start_server(out_dir, port)
        try:
            auth = json.loads((out_dir / "site.json").read_text(encoding="utf-8"))["auth"]
            browser = pw.chromium.launch()
            try:
                check(browser, out_dir, port, width, auth["user_token"], server)
            finally:
                browser.close()
        finally:
            if server.poll() is None:
                _stop_server(server)


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        for width in (1280, 390):
            run_for_width(pw, width)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        idx = sys.argv.index("--serve")
        p_idx = sys.argv.index("--port")
        serve(Path(sys.argv[idx + 1]), int(sys.argv[p_idx + 1]))
    elif "--ingest-yesterday" in sys.argv:
        ingest_1500(Path(sys.argv[sys.argv.index("--ingest-yesterday") + 1]), yesterday_only=True)
    elif "--ingest-1500" in sys.argv:
        idx = sys.argv.index("--ingest-1500")
        ingest_1500(Path(sys.argv[idx + 1]))
    else:
        main()
