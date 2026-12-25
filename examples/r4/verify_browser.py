#!/usr/bin/env python3
"""Deterministic browser verification for the R4 product and research examples.

Verifies on desktop (1280) and mobile (390) widths:

* The product workspace defaults to a single inspection list and switches to a
  table while keeping the shared search, maturity filter and sort.
* The human owner flags/notes/unflags records through real UI controls and the
  feedback survives a reload.
* A read-only identity sees its own feedback in the same page but gets no
  editable annotation controls.
* The research table reuses the controls and stores feedback separately from
  a product card with the same record identifier.
* Screenshots are written to ``docs/acceptance/r4/screenshots``.

Run:

    PYTHONPATH=. python examples/r4/verify_browser.py
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from examples.r4.r4_workspace import TOKENS, build_workspace
from examples.r4.research_workspace import add_research_workspace

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHOTS = REPO_ROOT / "docs" / "acceptance" / "r4" / "screenshots"


def serve(out_dir: Path, port: int) -> None:
    import uvicorn
    from loomind_bench.config import load_config
    from loomind_bench.web.server import create_app

    cfg = load_config(str(out_dir / "site.json"))
    uvicorn.run(create_app(config=cfg), host="127.0.0.1", port=port, log_level="warning")


def _wait_for_port(proc: subprocess.Popen, port: int) -> None:
    for _ in range(240):
        if proc.poll() is not None:
            raise RuntimeError("R4 example server exited before startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("R4 example server unavailable")


def _start_server(out_dir: Path, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            os.getenv("BENCH_PYTHON", sys.executable), __file__,
            "--serve", str(out_dir), "--port", str(port),
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    _wait_for_port(proc, port)
    return proc


def _stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _login(page, base: str, token: str, expect_text: str, path: str = "/") -> None:
    from playwright.sync_api import expect

    page.goto(base + path)
    filled = False
    for _ in range(100):
        field = page.get_by_label("用户令牌", exact=True)
        if field.count():
            field.fill(token)
            field.press("Enter")
            filled = True
            break
        page.wait_for_timeout(100)
    assert filled or page.get_by_label("用户令牌", exact=True).count() == 0
    expect(page.locator("body")).to_contain_text(expect_text)


def _seed_readonly_feedback(out_dir: Path) -> None:
    """Seed one annotation owned by the read-only legacy identity.

    First-version annotations are per-principal, so a read-only browser identity
    can only see its own feedback; this fixture proves readback and read-only
    rendering without sharing the human owner's private notes.
    """
    from loomind_bench.config import load_config
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.identity import Principal
    from loomind_bench.core.operations import OperationService
    from loomind_bench.core.page_store import PageStore

    cfg = load_config(str(out_dir / "site.json"))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    ops = OperationService(db, PageStore(db, out_dir / "pages"))
    reader = Principal(
        "legacy:reader", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer",
    )
    saved = ops.execute("annotations", {
        "operation": "flag",
        "request_id": "r4-browser-readonly-seed",
        "expected_revision": 0,
        "data": {
            "project_slug": "product-workspace",
            "source_resource": "dataset.product_items",
            "record_id": "rec-0004",
            "note": "只读身份预置备注",
        },
    }, reader)
    if not saved.get("ok"):
        raise RuntimeError(f"failed to seed readonly annotation: {saved}")


def check(browser, out_dir: Path, port: int, width: int, shots_dir: Path) -> None:
    from playwright.sync_api import expect

    base = f"http://127.0.0.1:{port}"
    server = _start_server(out_dir, port)
    height = 900 if width >= 900 else 844
    owner_ctx = browser.new_context(viewport={"width": width, "height": height})
    # Legacy read token maps to a read-only principal with page access and
    # annotations read permission, so it can verify read-only page feedback.
    readonly_ctx = browser.new_context(
        viewport={"width": width, "height": height},
        extra_http_headers={"Authorization": f"Bearer {TOKENS['read']}"},
    )
    page = owner_ctx.new_page()
    readonly_page = readonly_ctx.new_page()
    errors: list[str] = []
    for target in (page, readonly_page):
        target.on("pageerror", lambda err: errors.append(str(err)))
        target.set_default_timeout(12000)

    def check_width(target) -> None:
        target.wait_for_timeout(150)
        assert target.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            f"horizontal overflow at {width}: {target.url}"
        )

    def card(target, title: str):
        return target.locator(".record-inspection-item").filter(has_text=title)

    try:
        _login(page, base, TOKENS["owner"], "功能与风险巡查", "/product-workspace")
        expect(page.locator(".record-inspection-item")).to_have_count(4)
        expect(page.locator("body")).to_contain_text("下一步 ·")
        expect(page.locator("body")).to_contain_text("已实现")
        expect(page.locator("body")).to_contain_text("候选方案")
        check_width(page)

        # Switching presentation preserves the same filters and query.
        search = page.get_by_role("searchbox", name="搜索记录")
        maturity = page.get_by_role("combobox", name="按成熟度筛选")
        sort = page.get_by_role("combobox", name="排序字段")
        expect(page.get_by_role("button", name="巡查列表")).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("table")).to_have_count(0)
        search.fill("导出")
        maturity.select_option("候选方案")
        sort.select_option("title:asc")
        expect(page.locator(".record-inspection-item")).to_have_count(1)
        expect(page.locator(".record-inspection-item")).to_contain_text("账单导出重复行合并")
        page.get_by_role("button", name="表格", exact=True).click()
        expect(page.get_by_role("table")).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="账单导出重复行合并")).to_have_count(1)
        expect(page.locator(".record-inspection-item")).to_have_count(0)
        expect(search).to_have_value("导出")
        expect(maturity).to_have_value("候选方案")
        expect(sort).to_have_value("title:asc")
        check_width(page)
        page.get_by_role("button", name="巡查列表").click()
        expect(page.locator(".record-inspection-item")).to_have_count(1)
        expect(search).to_have_value("导出")
        expect(maturity).to_have_value("候选方案")
        expect(sort).to_have_value("title:asc")
        search.clear()
        maturity.select_option("")
        expect(page.locator(".record-inspection-item")).to_have_count(4)

        # Human flags candidate with note.
        url_before = page.url
        candidate = card(page, "账单导出重复行合并")
        flag_button = candidate.locator("button.annotation-flag")
        expect(flag_button).to_have_attribute("aria-pressed", "false")
        flag_button.click()
        expect(flag_button).to_have_attribute("aria-pressed", "true")
        expect(flag_button).to_contain_text("已标记")
        candidate.locator("button.annotation-note-toggle").click()
        candidate.locator("textarea.annotation-textarea").fill("需要确认是否进入下个迭代")
        candidate.locator("button.annotation-save").click()
        expect(candidate.locator("button.annotation-save")).to_be_disabled()
        expect(candidate.locator("textarea.annotation-textarea")).to_have_value("需要确认是否进入下个迭代")
        assert page.url == url_before, "annotation controls must not navigate"

        # Human notes one implemented record only. Escape restores the saved
        # value, a failed save keeps the draft and shows an error, and
        # Ctrl+Enter submits after the retry.
        implemented = card(page, "每日构建自动回归")
        implemented.locator("button.annotation-note-toggle").click()
        note_box = implemented.locator("textarea.annotation-textarea")
        note_box.fill("临时草稿")
        note_box.press("Escape")
        expect(note_box).to_have_value("")
        note_box.fill("建议保持每日巡检")
        save_attempts = {"count": 0}

        def flaky_annotation(route):
            if save_attempts["count"] == 0:
                save_attempts["count"] += 1
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps({"ok": False, "message": "模拟保存失败"}),
                )
            else:
                route.continue_()

        page.route("**/api/v1/data/annotations/operations", flaky_annotation)
        implemented.locator("button.annotation-save").click()
        expect(implemented.locator(".annotation-error")).to_be_visible()
        expect(note_box).to_have_value("建议保持每日巡检")
        page.unroute("**/api/v1/data/annotations/operations", flaky_annotation)
        note_box.press("Control+Enter")
        expect(implemented.locator("button.annotation-save")).to_be_disabled()
        expect(implemented.locator("textarea.annotation-textarea")).to_have_value("建议保持每日巡检")
        expect(implemented.locator("button.annotation-flag")).to_have_attribute("aria-pressed", "false")
        assert page.url == url_before, "annotation controls must not navigate"

        # Human flags + notes + unflags one risk; note must stay.
        risk = card(page, "大批量导出内存峰值偏高")
        risk.locator("button.annotation-flag").click()
        expect(risk.locator("button.annotation-flag")).to_have_attribute("aria-pressed", "true")
        risk.locator("button.annotation-note-toggle").click()
        risk.locator("textarea.annotation-textarea").fill("先完成合成压测")
        risk.locator("button.annotation-save").click()
        expect(risk.locator("button.annotation-save")).to_be_disabled()
        expect(risk.locator("textarea.annotation-textarea")).to_have_value("先完成合成压测")
        risk.locator("button.annotation-flag").click()
        expect(risk.locator("button.annotation-flag")).to_have_attribute("aria-pressed", "false")
        expect(risk.locator("textarea.annotation-textarea")).to_have_value("先完成合成压测")
        assert page.url == url_before, "annotation controls must not navigate"

        # Notes collapse on reload, then reopen in place with saved values.
        page.reload()
        expect(page.locator(".record-inspection-item")).to_have_count(4)
        expect(page.locator("textarea.annotation-textarea")).to_have_count(0)
        candidate = card(page, "账单导出重复行合并")
        expect(candidate.locator("button.annotation-flag")).to_have_attribute("aria-pressed", "true")
        risk = card(page, "大批量导出内存峰值偏高")
        expect(risk.locator("button.annotation-flag")).to_have_attribute("aria-pressed", "false")
        for title, saved_note in (
            ("账单导出重复行合并", "需要确认是否进入下个迭代"),
            ("每日构建自动回归", "建议保持每日巡检"),
            ("大批量导出内存峰值偏高", "先完成合成压测"),
        ):
            record = card(page, title)
            toggle = record.locator("button.annotation-note-toggle")
            expect(toggle).to_have_attribute("aria-expanded", "false")
            toggle.click()
            expect(toggle).to_have_attribute("aria-expanded", "true")
            expect(record.locator("textarea.annotation-textarea")).to_have_value(saved_note)
            toggle.click()
        check_width(page)
        page.screenshot(path=str(shots_dir / f"workspace-{width}.png"), full_page=True)

        # Read-only identity reads back its own feedback without edit controls;
        # the human owner's per-author notes stay scoped to the owner.
        readonly_page.goto(base + "/product-workspace")
        expect(readonly_page.locator(".record-inspection-item")).to_have_count(4)
        expect(readonly_page.locator("body")).to_contain_text("功能与风险巡查")
        expect(readonly_page.locator("button.annotation-flag")).to_have_count(0)
        expect(readonly_page.locator("button.annotation-note-toggle")).to_have_count(1)
        ro_seeded = card(readonly_page, "通知偏好按项目分组")
        expect(ro_seeded.locator(".annotation-flag-state")).to_contain_text("已标记")
        ro_seeded.locator("button.annotation-note-toggle").click()
        expect(ro_seeded.locator(".annotation-note")).to_have_text("只读身份预置备注")
        expect(readonly_page.locator("textarea.annotation-textarea")).to_have_count(0)
        ro_candidate = card(readonly_page, "账单导出重复行合并")
        expect(ro_candidate.locator(".annotation-flag-state")).to_have_count(0)
        expect(readonly_page.locator("body")).not_to_contain_text("需要确认是否进入下个迭代")
        expect(readonly_page.locator("body")).not_to_contain_text("建议保持每日巡检")
        check_width(readonly_page)
        readonly_page.screenshot(path=str(shots_dir / f"readonly-{width}.png"), full_page=True)

        # The research app renders the very same feedback controls in a table.
        page.goto(base + "/research-workspace")
        shared_question = page.get_by_role("row").filter(has_text="每日构建自动回归")
        expect(shared_question).to_contain_text("待复验")
        expect(page.get_by_role("columnheader", name="人工反馈")).to_be_visible()
        expect(shared_question).not_to_contain_text("建议保持每日巡检")
        shared_question.get_by_role("button", name="标记", exact=True).click()
        expect(shared_question.get_by_role("button", name="取消标记")).to_be_visible()
        shared_question.get_by_role("button", name="添加备注").click()
        shared_question.get_by_role("textbox", name="备注").fill("补足研究样本")
        shared_question.get_by_role("button", name="保存备注").click()
        expect(shared_question).to_contain_text("补足研究样本")
        page.reload()
        expect(shared_question).to_contain_text("补足研究样本")
        check_width(page)
        shared_question.get_by_role("button", name="取消标记").scroll_into_view_if_needed()
        page.screenshot(path=str(shots_dir / f"research-{width}.png"), full_page=True)
        page.goto(base + "/product-workspace")
        implemented = card(page, "每日构建自动回归")
        implemented.locator("button.annotation-note-toggle").click()
        expect(implemented.locator("textarea.annotation-textarea")).to_have_value("建议保持每日巡检")
        expect(page.locator("body")).not_to_contain_text("补足研究样本")
    finally:
        owner_ctx.close()
        readonly_ctx.close()
        _stop_server(server)
    assert not errors, errors
    print(width, "Product inspection and research table OK", flush=True)


def main() -> None:
    if "--serve" in sys.argv:
        idx = sys.argv.index("--serve")
        out_dir = Path(sys.argv[idx + 1])
        port = int(sys.argv[sys.argv.index("--port") + 1])
        serve(out_dir, port)
        return
    shots_dir = DEFAULT_SHOTS
    if "--screenshots" in sys.argv:
        shots_dir = Path(sys.argv[sys.argv.index("--screenshots") + 1])
    shots_dir.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        for width in (1280, 390):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            with tempfile.TemporaryDirectory(prefix=f"r4-browser-{width}-") as root:
                out_dir = Path(root) / "workspace"
                out_dir.mkdir(parents=True, exist_ok=True)
                build_workspace(out_dir, apply_organization=True, port=port)
                add_research_workspace(out_dir)
                _seed_readonly_feedback(out_dir)
                browser = pw.chromium.launch()
                try:
                    check(browser, out_dir, port, width, shots_dir)
                finally:
                    browser.close()


if __name__ == "__main__":
    main()
