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
        prev = await call(action="preview", spec={
            "id": "work_board",
            "label": "P1 工作台",
            "collection": {
                "id": "work_items",
                "fields": [
                    {"id": "title", "type": "text", "label": "事项", "role": "title", "required": True},
                    {"id": "hours", "type": "number", "label": "工时", "default": 1},
                    {"id": "due", "type": "date", "label": "日期"},
                    {"id": "tags", "type": "tags", "label": "标签"},
                ],
            },
            "views": [
                {"id": "table", "type": "RecordTable", "source": "dataset.work_items", "actions": ["create", "update", "delete"]},
            ],
        })
        pub = await call(action="publish", plan_id=prev["plan_id"], request_id="p1-init")
        await call("loomind_data", resource_id="dataset.work_items", operation="create",
                   request_id="legacy", data={"title": "历史记录", "hours": 2})
        pin_prev = await call(
            action="preview", mode="patch", app_id="work_board", expected_revision=pub["config_revision"],
            operations=[
                {"action": "evolve_dataset", "dataset": "work_items", "changes": [
                    {"op": "add_field", "field": {"id": "status", "type": "enum", "label": "状态", "options": ["待办", "进行中", "已完成"], "default": "待办"}},
                ]},
                {"action": "update", "target": "table", "columns": ["title", "status", "hours", "due", "tags"]},
                {"action": "add", "view": {"id": "board", "type": "KanbanBoard", "source": "dataset.work_items", "actions": ["create", "update", "delete"], "group_field": "status"}},
                {"action": "add", "view": {"id": "hours_chart", "type": "ChartCard", "source": "dataset.work_items", "chart": {"group_by": "status", "metric_op": "sum", "metric_field": "hours", "label": "各状态工时"}}},
                {"action": "pin_to_overview", "target": "hours_chart"},
            ],
        )
        await call(action="publish", plan_id=pin_prev["plan_id"], request_id="p1-pin")
        for idx in range(1, 20):
            await call("loomind_data", resource_id="dataset.work_items", operation="create",
                       request_id=f"seed-{idx}", data={"title": f"批次任务-{idx:02d}", "hours": 1, "status": "待办"})
        await call("loomind_data", resource_id="dataset.work_items", operation="create",
                   request_id="seed-20", data={"title": "批次任务-20", "hours": 4, "status": "已完成"})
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
        expect(page.locator("[data-kanban-col='未设置']")).to_contain_text("历史记录")

        # Pagination: 21 seeded records -> 2 pages
        expect(page.locator(".p1-pagination")).to_contain_text("共 21 条")
        page.get_by_role("button", name="下一页").click()
        expect(page.locator(".p1-data-table tbody tr")).to_have_count(1)
        page.get_by_role("button", name="上一页").click()
        expect(page.locator(".p1-data-table tbody tr")).to_have_count(20)
        check_width()

        # Search, enum filter, and sort
        search_box = page.get_by_label("搜索表格记录")
        search_box.fill("历史记录")
        expect(page.locator(".p1-data-table tbody tr")).to_have_count(1)
        expect(page.locator(".p1-data-table")).to_contain_text("历史记录")
        search_box.fill("")

        page.get_by_label("按状态筛选").select_option("已完成")
        expect(page.locator(".p1-data-table tbody tr")).to_have_count(1)
        expect(page.locator(".p1-data-table")).to_contain_text("批次任务-20")
        page.get_by_label("按状态筛选").select_option("")

        page.get_by_label("排序字段").select_option("hours:desc")
        expect(page.locator(".p1-data-table tbody tr").first).to_contain_text("批次任务-20")
        page.get_by_label("排序字段").select_option("created_at:desc")
        check_width()

        # Create a new record via UI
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

        # Move card from 进行中 -> 已完成 on KanbanBoard (drag on desktop, select on narrow mobile)
        target_col = page.locator("[data-kanban-col='已完成']")
        if width >= 1024:
            card = page.locator("[data-kanban-col='进行中'] .p1-kanban-card").filter(has_text=item_name)
            target_head = target_col.locator(".p1-kanban-col-head")
            card.scroll_into_view_if_needed()
            target_head.scroll_into_view_if_needed()
            card.drag_to(target_head)
        else:
            page.get_by_label(f"切换「{item_name}」状态").select_option("已完成")
        expect(target_col).to_contain_text(item_name)
        expect(page.locator("[data-kanban-col='进行中']")).not_to_contain_text(item_name)
        check_width()

        # CAS conflict #1: second tab modifies two fields; first user overwrites only their modified field
        def edit(tab, target_text=item_name):
            row = tab.locator(".p1-data-table tbody tr").filter(has_text=target_text)
            row.get_by_role("button", name="编辑").click()

        other = page.context.new_page()
        other.goto(base + "/work_board")
        edit(page)
        page.get_by_label("编辑 工时").fill("7")
        edit(other)
        other.get_by_label("编辑 工时").fill("9")
        other.get_by_label("编辑 事项").fill("保留他人修改" + str(width))
        other.get_by_role("button", name="保存", exact=True).click()
        expect(other.get_by_label("编辑 工时")).to_have_count(0)
        other.close()
        page.get_by_role("button", name="保存", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("最新值：9")
        expect(page.get_by_label("编辑 工时")).to_have_value("7")
        page.get_by_role("button", name="仅覆盖我修改的字段").click()
        expect(page.get_by_label("编辑 工时")).to_have_count(0)
        page.reload()
        merged_name = "保留他人修改" + str(width)
        merged = page.locator(".p1-data-table tbody tr").filter(has_text=merged_name)
        expect(merged.get_by_text("7", exact=True)).to_be_visible()
        check_width()

        # CAS conflict #2: load latest value branch
        other2 = page.context.new_page()
        other2.goto(base + "/work_board")
        edit(page, merged_name)
        page.get_by_label("编辑 工时").fill("11")
        edit(other2, merged_name)
        other2.get_by_label("编辑 工时").fill("13")
        other2.get_by_role("button", name="保存", exact=True).click()
        expect(other2.get_by_label("编辑 工时")).to_have_count(0)
        other2.close()
        page.get_by_role("button", name="保存", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("最新值：13")
        page.get_by_role("button", name="载入最新值").click()
        expect(page.get_by_role("alert")).to_have_count(0)
        expect(page.get_by_label("编辑 工时")).to_have_value("13")
        page.get_by_role("button", name="取消", exact=True).click()
        check_width()

        # Verify ChartCard & Overview ViewRef both show accurate live aggregated values
        # 待办: 19 * 1 = 19; 已完成: 4 + 13 = 17; total = 22
        expect(page.locator(".p1-chart-shell")).to_contain_text("各状态工时")
        expect(page.locator(".p1-chart-shell")).to_contain_text("共 22 条")
        expect(page.locator(".p1-chart-shell [title='待办: 19']")).to_be_attached()
        expect(page.locator(".p1-chart-shell [title='已完成: 17']")).to_be_attached()

        overview = page.context.new_page()
        overview.on("pageerror", lambda err: errors.append(str(err)))
        overview.goto(base + "/overview")
        expect(overview.locator("body")).to_contain_text("来自 P1 工作台 · 各状态工时（共 22 条）")
        expect(overview.locator("[title='待办: 19']")).to_be_attached()
        expect(overview.locator("[title='已完成: 17']")).to_be_attached()
        overview.close()

        # Move legacy record out of 未设置 -> 待办 and verify live ChartCard update
        page.get_by_label("切换「历史记录」状态").select_option("待办")
        expect(page.locator("[data-kanban-col='未设置']")).to_have_count(0)
        expect(page.locator("[data-kanban-col='待办']")).to_contain_text("历史记录")
        expect(page.locator(".p1-chart-shell [title='待办: 21']")).to_be_attached()
        check_width()

        assert not errors, errors
        print(width, "P1 RecordTable + KanbanBoard + ChartCard + ViewRef OK", flush=True)
    finally:
        page.context.close()


def run_for_width(pw, width: int):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as root:
        out_dir = Path(root) / f"p1-demo-{width}"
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
            browser = pw.chromium.launch()
            try:
                check(browser, f"http://127.0.0.1:{port}", width, auth["user_token"])
            finally:
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)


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
    else:
        main()
