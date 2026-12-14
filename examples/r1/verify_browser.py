"""Run the R1 demo on a fresh loopback port and exercise the shipped React assets."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(browser, base, width, auth):
    page = browser.new_context(viewport={"width": width, "height": 844}).new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def enter(field, value):
        field.fill(value)
        field.press("Enter")

    def check_width():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url

    try:
        page.goto(base + "/todos")
        for token in (auth["read_token"], auth["agents"]["inbox"]["token"], auth["agents"]["builder"]["token"]):
            with page.expect_response("**/api/v1/login") as login:
                enter(page.get_by_label("用户令牌", exact=True), token)
            assert login.value.status == 401
            expect(page.get_by_text("用户令牌无效")).to_be_visible()
        enter(page.get_by_label("用户令牌", exact=True), auth["user_token"])
        expect(page.get_by_label("新增任务")).to_be_visible()
        page.reload()
        assert any(c["httpOnly"] and c["value"] != auth["user_token"] for c in page.context.cookies())
        enter(page.get_by_label("新增任务"), "学习")
        row = page.locator(".task-list-item")
        row.get_by_text("编辑", exact=True).click()
        enter(page.get_by_label("编辑任务标题"), "学习 MCP")
        expect(row).to_contain_text("学习 MCP")
        for ratio in ("1/1（100%）", "0/1（0%）"):
            row.get_by_role("checkbox").click()
            expect(page.locator(".task-summary")).to_contain_text(ratio)
        check_width()
        row.get_by_text("删除", exact=True).click()
        expect(row).to_have_count(0)
        page.reload()
        expect(page.locator(".task-summary")).to_contain_text("共 0 条")
        print(width, "TaskList OK", flush=True)

        page.goto(base + "/project-journal")
        first = f"项目甲{width}"
        heading = page.locator(".master-body h3")
        create = page.locator('[aria-label="新建条目"]:visible')
        enter(create, first)
        expect(heading).to_have_text(first)
        button("编辑介绍").click()
        page.get_by_label("编辑 Markdown 正文").fill("# 长文标题\n\n" + "验证长文。\n\n" * 800 + "末尾标记")
        button("保存正文").click()
        expect(page.locator(".master-body")).to_contain_text("末尾标记")
        overview = page.context.new_page()
        overview.on("pageerror", lambda error: errors.append(str(error)))
        overview.goto(base + "/overview")
        count = 1 if width == 1280 else 2
        expect(overview.locator("body")).to_contain_text(f"进度记录数（共 {count-1} 条）")
        page.get_by_role("textbox", name="追加进度").fill(first + "已完成")
        button("追加进度").click()
        expect(page.locator(".timeline-events")).to_contain_text(first + "已完成")
        for tab in (page, overview):
            expect(tab.locator("body")).to_contain_text(f"进度记录数（共 {count} 条）")
        overview.close()
        check_width()
        enter(create, f"项目乙{width}")
        expect(heading).to_have_text(f"项目乙{width}")
        expect(page.locator(".master-body")).not_to_contain_text("末尾标记")
        expect(page.locator(".master-body")).not_to_contain_text(first + "已完成")
        page.reload()
        if width == 390:
            page.get_by_label("选择条目").select_option(label=first)
        else:
            page.locator(".master-record").filter(has_text=first).click()
        expect(heading).to_have_text(first)
        expect(page.locator(".master-body")).to_contain_text("末尾标记")
        expect(page.locator(".timeline-events")).to_contain_text(first + "已完成")
        assert not errors, errors
        print(width, "MasterDetail + ViewRef OK", flush=True)
    except Exception:
        print(errors, page.locator("body").inner_text()[-400:])
        raise
    finally:
        page.context.close()


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as root:
        cmd = [os.getenv("BENCH_PYTHON", sys.executable), str(Path(__file__).with_name("demo.py")),
               "--port", str(port), "--out", str(Path(root) / "demo")]
        server = subprocess.Popen(cmd, stdout=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("Demo exited before startup")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("Demo unavailable")
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                auth = json.loads((Path(root) / "demo/site.json").read_text())["auth"]
                for width in (1280, 390):
                    check(browser, f"http://127.0.0.1:{port}", width, auth)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)


if __name__ == "__main__":
    main()
