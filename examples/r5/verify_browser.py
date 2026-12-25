#!/usr/bin/env python3
"""Deterministic Chromium verification for the complete R5 UI surface.

Open workspace (auth disabled):
* home brief, collaboration navigation, external Agent proposal and human confirmation;
* evidence slider keyboard, version switching, note, reschedule + stale brief warning;
* upload valid/invalid evidence, preserve old acceptance, separate acceptance;
* member panel add/remove; paragraph annotation cancel/save/private/reload;
* return -> edit with per-annotation responses -> version 3 -> diff -> old version retained -> approve;
* direction approval never accepts physical evidence; 390/320 layouts do not overflow.

Auth-enabled workspace (R5.5):
* UI login for teacher / student-a / student-b;
* private project visibility, private annotation isolation, role restrictions;
* owner adds/removes member via UI; revocation blocks project, home, document and media links;
* teacher and students retain distinct identities and review permissions.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHOTS = ROOT / "docs" / "acceptance" / "r5" / "screenshots"


def _tiny_png(width: int = 64, height: int = 48) -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + bytes([8, 2, 0, 0, 0]) + b"\0\0\0\0")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(proc: subprocess.Popen, port: int) -> None:
    for _ in range(300):
        if proc.poll() is not None:
            raise RuntimeError("R5 example server exited before startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("R5 example server unavailable")


def serve(out_dir: Path, port: int) -> None:
    import uvicorn
    from loomind_bench.config import load_config
    from loomind_bench.web.server import create_app

    cfg = load_config(str(out_dir / "site.json"))
    uvicorn.run(create_app(config=cfg), host="127.0.0.1", port=port, log_level="warning")


def start_server(out_dir: Path, port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen([
        os.getenv("BENCH_PYTHON", sys.executable), __file__,
        "--serve", "--out", str(out_dir), "--port", str(port),
    ], cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _wait_for_port(proc, port)
    return proc


def stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def select_quote(page, paragraph: str, quote: str) -> None:
    page.evaluate("""([paragraphId, quote]) => {
      const p = document.querySelector(`[data-paragraph-text="${paragraphId}"]`);
      if (!p) throw new Error('paragraph not found: ' + paragraphId);
      const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
      let node = null;
      let offset = 0;
      while (walker.nextNode()) {
        const text = walker.currentNode.nodeValue || '';
        const at = text.indexOf(quote);
        if (at >= 0) { node = walker.currentNode; offset = at; break; }
      }
      if (!node) throw new Error('quote not found in paragraph: ' + paragraphId);
      const range = document.createRange();
      range.setStart(node, offset);
      range.setEnd(node, offset + quote.length);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      p.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    }""", [paragraph, quote])


def _record_page_errors(page, errors: list[str]) -> None:
    def on_console(msg) -> None:
        if msg.type != "error":
            return
        # Intentional negative tests (bad uploads, permission denials) produce 4xx resource messages.
        if "Failed to load resource" in msg.text and any(code in msg.text for code in ("400", "401", "403", "404", "409", "422")):
            return
        errors.append(msg.text)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", on_console)


def login(page, base: str, token: str, expect_text: str = "今日总览") -> None:
    from playwright.sync_api import expect

    page.goto(base + "/")
    field = page.get_by_label("用户令牌", exact=True)
    field.wait_for()
    field.fill(token)
    field.press("Enter")
    expect(page.locator("body")).to_contain_text(expect_text)


def submit_agent_proposal(page, base: str, project_slug: str, message: str, proposal: dict) -> None:
    response = page.request.get(base + "/api/v1/r5/requests")
    assert response.ok, response.text()
    request = next(row for row in response.json()["requests"]
                   if row["message"] == message and row["project_slug"] == project_slug)
    result = page.request.post(
        base + "/api/v1/r5/requests/" + request["id"] + "/proposal",
        data=proposal,
        headers={"X-Loomind-CSRF": "1"},
    )
    assert result.ok, result.text()
    page.reload()


def check_open_workspace(page, base: str, shots: Path) -> None:
    from playwright.sync_api import expect

    # ── Home, requests and one-sentence proposal ─────────────────────────
    expect(page.locator("body")).to_contain_text("今日总览")
    expect(page.locator(".r5-feature-badge")).to_contain_text("第 2 稿待审阅")
    expect(page.locator(".r5-timeline")).to_contain_text("复核与交付")
    page.screenshot(path=str(shots / "home-1280.png"), full_page=True)

    nav = page.get_by_role("navigation", name="主导航")
    expect(nav.get_by_role("link")).to_have_text(["首页", "协作", "想法", "项目", "日程"])
    expect(page.locator(".r5-scene-switch, .r5-request-form")).to_have_count(0)
    nav.get_by_role("link", name="协作", exact=True).click()
    page.get_by_role("button", name="登记指令").click()
    expect(page.get_by_role("alert")).to_contain_text("请先填写协作指令")
    page.get_by_label("协作指令").fill("按截止日列出本周要交的成果")
    page.get_by_role("button", name="登记指令").click()
    expect(page.locator(".r5-request-strip")).to_contain_text("按截止日列出本周要交的成果")
    page.locator(".r5-request-strip").get_by_role("button", name="撤销").click()
    expect(page.locator(".r5-request-strip")).to_have_count(0)

    message = "建一个星河演示看板，周明负责，12月26日18点交付验收材料"
    page.get_by_label("协作指令").fill(message)
    page.get_by_role("button", name="登记指令").click()
    expect(page.locator(".r5-request-strip")).to_contain_text("星河演示看板")
    submit_agent_proposal(page, base, "", message, {
        "kind": "create_project",
        "fields": {"name": "星河演示看板", "owner": "周明", "deliverable_title": "验收材料",
                   "due_delivery": "2026-12-26T18:00:00+08:00"},
    })
    proposal = page.locator(".r5-proposal-card")
    expect(proposal).to_be_visible()
    expect(proposal).to_contain_text("新建项目提案")
    expect(proposal.get_by_label("负责人")).to_have_value("周明")
    expect(proposal.get_by_label("交付期限")).to_have_value("2026-12-26T18:00:00+08:00")
    proposal.get_by_label("项目概述").fill("整理本周需要交付的验收材料与演示看板。")
    page.screenshot(path=str(shots / "proposal-new-1280.png"), full_page=True)
    proposal.get_by_role("button", name="确认创建项目").click()
    expect(page.locator(".r5-proposal-card")).to_have_count(0)
    assert any(item["name"] == "星河演示看板" for item in page.request.get(base + "/api/v1/r5/projects").json()["projects"])
    print("open: collaboration + new-project proposal OK")

    # ── Project detail: compare, note, reschedule, members ──────────────
    page.goto(base + "/projects/ink-frame")
    page.wait_for_selector(".r5-compare-stage")
    page.screenshot(path=str(shots / "project-1280.png"), full_page=True)
    slider = page.get_by_label("左右拖动分隔线对照两份成果版本")
    slider.focus()
    before = page.locator(".r5-compare-left").get_attribute("style")
    slider.press("ArrowRight")
    slider.press("ArrowRight")
    after = page.locator(".r5-compare-left").get_attribute("style")
    assert before != after, (before, after)
    page.locator(".r5-evidence-card").filter(has_text="设计 V1").click()
    expect(page.locator(".r5-tag-left")).to_have_text("设计 V1")
    page.get_by_role("button", name="给样机留备注").click()
    dialog = page.get_by_role("dialog", name="给样机留备注")
    expect(dialog).to_be_visible()
    dialog.locator("textarea").fill("先保留完整构图，再对照两种尺寸的实拍。")
    dialog.get_by_role("button", name="保存备注").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator(".r5-note-line")).to_contain_text("先保留完整构图")

    # Reschedule dialog updates deadline, logs change and flags old brief for review.
    page.get_by_role("button", name="调整期限").click()
    resched = page.get_by_role("dialog", name="调整期限")
    expect(resched).to_be_visible()
    resched.get_by_label("交付期限").fill("2026-12-25T12:00:00+08:00")
    resched.get_by_label("改期依据 / 来源").fill("用户原话：改到 25 日 12 点交，审阅照旧")
    resched.get_by_role("button", name="保存期限").click()
    expect(resched).not_to_be_visible()
    expect(page.locator(".r5-stale-banner")).to_contain_text("简报仍引用旧日期")
    expect(page.locator(".r5-change-list")).to_contain_text("due_delivery")
    expect(page.locator(".r5-change-list")).to_contain_text("用户原话")
    print("open: reschedule + stale brief + change log OK")

    # Member add/remove from owner UI (open service acts as owner).
    member_panel = page.locator(".r5-members-panel")
    member_panel.get_by_label("成员身份标识").fill("human:demo-member")
    member_panel.get_by_label("显示名称").fill("演示成员")
    member_panel.get_by_label("项目角色").select_option("viewer")
    member_panel.get_by_role("button", name="添加 / 更新成员").click()
    expect(member_panel.locator(".r5-member-list")).to_contain_text("human:demo-member")
    member_panel.locator(".r5-member-list li").filter(has_text="human:demo-member").get_by_role("button", name="移除").click()
    expect(member_panel).not_to_contain_text("human:demo-member")
    print("open: member add/remove UI OK")

    # Project command, external proposal, then human confirmation.
    message = "周明负责，审阅照旧"
    page.get_by_label("协作指令").fill(message)
    page.get_by_role("button", name="登记指令").click()
    expect(page.locator(".r5-request-strip")).to_contain_text("周明负责")
    submit_agent_proposal(page, base, "ink-frame", message, {
        "kind": "update_project", "project_slug": "ink-frame", "fields": {"owner": "周明"},
    })
    project_proposal = page.locator(".r5-proposal-card")
    expect(project_proposal).to_contain_text("更新项目提案")
    expect(project_proposal.get_by_label("负责人")).to_have_value("周明")
    project_proposal.get_by_role("button", name="确认更新").click()
    expect(page.locator(".r5-proposal-card")).to_have_count(0)
    expect(page.locator(".r5-project-sub")).to_contain_text("周明 负责")
    print("open: project command proposal OK")

    # ── Review: annotations, private flag, return/edit responses ────────
    page.goto(base + "/projects/ink-frame/review/IF-07")
    page.wait_for_selector(".r5-doc-sheet")
    page.screenshot(path=str(shots / "review-1280.png"), full_page=True)
    expect(page.locator(".r5-ann-item")).to_have_count(2)
    quote = "请用同一组风景照、合影和名片，在两种屏幕上分别验证。"
    select_quote(page, "p7", quote)
    expect(page.locator(".r5-ann-quote")).to_have_text(quote)
    page.locator(".r5-ann-composer").get_by_role("button", name="取消").click()
    expect(page.locator(".r5-ann-composer")).to_have_count(0)
    expect(page.locator(".r5-ann-item")).to_have_count(2)
    select_quote(page, "p7", quote)
    page.get_by_label("批注内容").fill("补一张极窄竖图。两种屏幕都要记录左右留白宽度，附上实拍，其他段落先别动。")
    page.locator(".r5-ann-composer").get_by_role("button", name="保存批注").click()
    expect(page.locator(".r5-ann-item")).to_have_count(3)
    expect(page.locator(".r5-ann-item").filter(has_text="其他段落先别动")).to_have_count(1)
    page.screenshot(path=str(shots / "review-composer-1280.png"), full_page=True)
    # Private annotation is marked and counted for its author/owner.
    select_quote(page, "p7", quote)
    page.get_by_label("批注内容").fill("只给老师看的私密批注")
    page.get_by_label("仅自己可见（私密批注）").check()
    page.locator(".r5-ann-composer").get_by_role("button", name="保存批注").click()
    expect(page.locator(".r5-ann-item")).to_have_count(4)
    expect(page.locator(".r5-ann-item").filter(has_text="只给老师看的私密批注")).to_contain_text("私密")
    page.reload()
    page.wait_for_selector(".r5-doc-sheet")
    expect(page.locator(".r5-ann-item")).to_have_count(4)
    page.goto(base + "/")
    expect(page.locator(".r5-feature-badge")).to_contain_text("4 条批注")
    page.goto(base + "/projects/ink-frame")
    expect(page.locator(".r5-doc-meta")).to_contain_text("4 条批注")
    page.goto(base + "/projects/ink-frame/review/IF-07")
    page.wait_for_selector(".r5-doc-sheet")

    # Return requires a reason; revision captures per-annotation responses.
    page.get_by_role("button", name="退回修订").click()
    expect(page.locator(".r5-inline-error")).to_contain_text("退回时请写明原因")
    page.get_by_label("整体审阅意见").fill("请补充两种屏幕的实测约束后提交新稿。")
    page.get_by_role("button", name="退回修订").click()
    expect(page.locator(".r5-review-record")).to_contain_text("已退回")
    expect(page.locator(".r5-return-banner")).to_contain_text("第 2 稿已退回")
    page.get_by_role("button", name="根据意见修订第 3 稿").click()
    page.wait_for_selector(".r5-edit-form")
    expect(page.locator(".r5-edit-responses")).to_contain_text("回应上一版意见（4 条）")
    first_resp = page.locator(".r5-edit-responses .r5-response-editor").first
    first_resp.locator("select").select_option("partial")
    first_resp.locator("input").fill("先补极窄竖图")
    p6 = page.locator("#edit-p6")
    p6.fill((p6.input_value()) + "两种屏幕的实拍均在 24 小时内回填。")
    page.get_by_label("修订说明").fill("补齐两种屏幕实拍约束")
    page.get_by_role("button", name="提交第 3 稿").click()
    expect(page.locator(".r5-doc-version")).to_have_text("第 3 稿")
    expect(page.locator(".r5-version-item")).to_have_count(3)
    expect(page.locator(".r5-ann-item")).to_have_count(0)
    expect(page.locator(".r5-response-list")).to_contain_text("部分采纳")
    expect(page.locator(".r5-response-list")).to_contain_text("先补极窄竖图")
    page.get_by_role("tab", name="修订对照").click()
    expect(page.locator(".r5-diff-view")).to_contain_text("24 小时")
    page.screenshot(path=str(shots / "review-diff-1280.png"), full_page=True)
    page.get_by_role("tab", name="阅读全文").click()
    page.locator(".r5-version-item").filter(has_text="第 2 稿").click()
    expect(page.locator(".r5-version-banner")).to_contain_text("正在查看 第 2 稿")
    expect(page.locator(".r5-doc-body")).not_to_contain_text("24 小时")
    expect(page.locator(".r5-ann-item")).to_have_count(4)
    page.get_by_role("button", name="回到第 3 稿").click()
    page.get_by_label("整体审阅意见").fill("方向同意，待实拍验收。")
    page.get_by_role("button", name="同意方向").click()
    expect(page.locator(".r5-review-record")).to_contain_text("方向已同意")
    expect(page.locator(".r5-review-card-side .r5-side-hint")).to_contain_text("不会把样机标记为验收")
    print("open: private annotation + return/edit/responses/approve OK")

    # ── Evidence acceptance, upload, invalid upload ─────────────────────
    page.goto(base + "/projects/ink-frame")
    page.wait_for_selector(".r5-review-card")
    expect(page.locator(".r5-review-card")).to_contain_text("待复核")
    expect(page.locator(".r5-accept-row")).to_contain_text("样机 R1 验收")
    page.get_by_role("button", name="继续调整").click()
    expect(page.locator(".r5-accept-row")).to_contain_text("继续调整")
    page.get_by_role("button", name="满意，验收").click()
    expect(page.locator(".r5-accept-row")).to_contain_text("已验收")

    page.get_by_role("button", name="上传成果图").click()
    upload = page.get_by_role("dialog", name="上传成果图")
    expect(upload).to_be_visible()
    upload.locator("#r5-upload-file").set_input_files({
        "name": "r2.png", "mimeType": "image/png", "buffer": _tiny_png(80, 60),
    })
    upload.get_by_label("版本名称").fill("样机 R2")
    upload.get_by_label("类型").select_option("actual")
    upload.get_by_label("版本号").fill("2")
    upload.get_by_label("说明").fill("12/24 · 第二次实拍")
    page.screenshot(path=str(shots / "upload-dialog-1280.png"), full_page=True)
    upload.get_by_role("button", name="上传并生成版本").click()
    expect(upload).not_to_be_visible()
    expect(page.locator(".r5-version-grid")).to_contain_text("样机 R2")
    expect(page.locator(".r5-version-grid")).to_contain_text("样机 R1")
    # New R2 has its own pending acceptance; old R1 acceptance is preserved and not inherited.
    expect(page.locator(".r5-accept-row")).to_contain_text("样机 R2 验收")
    expect(page.locator(".r5-accept-row")).not_to_contain_text("已验收")

    # Invalid upload keeps the dialog open and preserves existing versions.
    before_versions = page.locator(".r5-evidence-card").count()
    page.get_by_role("button", name="上传成果图").click()
    bad_upload = page.get_by_role("dialog", name="上传成果图")
    bad_upload.locator("#r5-upload-file").set_input_files({
        "name": "bad.txt", "mimeType": "text/plain", "buffer": b"not an image",
    })
    bad_upload.get_by_label("版本名称").fill("坏文件")
    bad_upload.get_by_role("button", name="上传并生成版本").click()
    expect(bad_upload.get_by_role("alert")).to_be_visible()
    expect(bad_upload).to_be_visible()
    expect(page.locator(".r5-evidence-card")).to_have_count(before_versions)
    bad_upload.get_by_role("button", name="取消").click()
    print("open: upload valid/invalid + acceptance isolation OK")

    # Accept the new R2 explicitly afterwards.
    expect(page.locator(".r5-accept-row")).to_contain_text("待验收")
    page.get_by_role("button", name="满意，验收").click()
    expect(page.locator(".r5-accept-row")).to_contain_text("已验收")
    page.screenshot(path=str(shots / "project-accepted-1280.png"), full_page=True)


def check_auth_workspace(browser, base: str, shots: Path, errors: list[str]) -> None:
    from playwright.sync_api import expect
    from examples.r5.r5_workspace import TOKENS

    teacher_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    student_a_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    student_b_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    teacher = teacher_ctx.new_page()
    student_a = student_a_ctx.new_page()
    student_b = student_b_ctx.new_page()
    for p in (teacher, student_a, student_b):
        p.set_default_timeout(12000)
        _record_page_errors(p, errors)

    try:
        login(teacher, base, TOKENS["teacher"])
        expect(teacher.locator(".r5-user-chip")).to_contain_text("王老师")
        expect(teacher.locator(".r5-scene-switch")).to_have_count(0)

        # Teacher writes a private annotation.
        teacher.goto(base + "/projects/ink-frame/review/IF-07")
        teacher.wait_for_selector(".r5-doc-sheet")
        expect(teacher.locator(".r5-ann-item")).to_have_count(2)
        quote = "请用同一组风景照、合影和名片，在两种屏幕上分别验证。"
        select_quote(teacher, "p7", quote)
        teacher.get_by_label("批注内容").fill("只给老师看的私密评语")
        teacher.get_by_label("仅自己可见（私密批注）").check()
        teacher.locator(".r5-ann-composer").get_by_role("button", name="保存批注").click()
        expect(teacher.locator(".r5-ann-item")).to_have_count(3)

        # Student A is an editor member: sees public annotations, not teacher's private note.
        login(student_a, base, TOKENS["student_a"])
        expect(student_a.locator(".r5-user-chip")).to_contain_text("学生甲")
        student_a.goto(base + "/projects/ink-frame/review/IF-07")
        student_a.wait_for_selector(".r5-doc-sheet")
        expect(student_a.locator(".r5-ann-item")).to_have_count(2)
        expect(student_a.locator("body")).not_to_contain_text("只给老师看的私密评语")
        expect(student_a.get_by_role("button", name="同意方向")).to_be_disabled()
        expect(student_a.locator(".r5-review-card-side")).to_contain_text("审阅结论由审阅人或项目所有者提交")
        select_quote(student_a, "p7", quote)
        student_a.get_by_label("批注内容").fill("学生公开批注")
        student_a.locator(".r5-ann-composer").get_by_role("button", name="保存批注").click()
        expect(student_a.locator(".r5-ann-item")).to_have_count(3)

        # Student B has no membership yet: private project is hidden everywhere.
        login(student_b, base, TOKENS["student_b"], "园区能耗看板 · GridPulse")
        expect(student_b.locator(".r5-user-chip")).to_contain_text("学生乙")
        expect(student_b.locator("body")).not_to_contain_text("InkFrame")
        assert student_b.context.request.get(base + "/api/v1/r5/media/target-v3.svg").status == 403
        student_b.goto(base + "/projects/ink-frame")
        expect(student_b.locator(".r5-page")).to_contain_text("没有查看该项目的权限")

        # Teacher sees all four annotations and adds student B as a viewer member via UI.
        teacher.goto(base + "/projects/ink-frame/review/IF-07")
        teacher.wait_for_selector(".r5-doc-sheet")
        expect(teacher.locator(".r5-ann-item")).to_have_count(4)
        teacher.goto(base + "/projects/ink-frame")
        member_panel = teacher.locator(".r5-members-panel")
        member_panel.get_by_label("成员身份标识").fill("human:student-b")
        member_panel.get_by_label("显示名称").fill("学生乙")
        member_panel.get_by_label("项目角色").select_option("viewer")
        member_panel.get_by_role("button", name="添加 / 更新成员").click()
        expect(member_panel.locator(".r5-member-list")).to_contain_text("human:student-b")
        teacher.screenshot(path=str(shots / "auth-members-1280.png"), full_page=True)

        # Viewer now reads the project but never sees private notes or editing/review controls.
        student_b.goto(base + "/projects/ink-frame")
        student_b.wait_for_selector(".r5-review-card")
        assert student_b.context.request.get(base + "/api/v1/r5/media/target-v3.svg").status == 200
        student_b.goto(base + "/projects/ink-frame/review/IF-07")
        student_b.wait_for_selector(".r5-doc-sheet")
        expect(student_b.locator(".r5-ann-item")).to_have_count(3)
        expect(student_b.locator(".r5-review-side")).to_contain_text("学生公开批注")
        expect(student_b.locator("body")).not_to_contain_text("只给老师看的私密评语")
        expect(student_b.locator("body")).not_to_contain_text("只给老师看的私密批注")
        expect(student_b.locator(".r5-para-comment")).to_have_count(0)
        expect(student_b.locator(".r5-doc-edit-btn")).to_have_count(0)
        expect(student_b.get_by_role("button", name="同意方向")).to_be_disabled()
        student_b.goto(base + "/projects/ink-frame")
        expect(student_b.locator(".r5-accept-row")).to_contain_text("待验收")
        expect(student_b.get_by_role("button", name="满意，验收")).to_have_count(0)
        expect(student_b.get_by_role("button", name="上传成果图")).to_have_count(0)

        # Owner revokes membership; project, document, home and media all deny immediately.
        teacher.goto(base + "/projects/ink-frame")
        row = teacher.locator(".r5-member-list li").filter(has_text="human:student-b")
        row.get_by_role("button", name="移除").click()
        expect(teacher.locator(".r5-member-list")).not_to_contain_text("human:student-b")
        student_b.goto(base + "/projects/ink-frame")
        expect(student_b.locator(".r5-page")).to_contain_text("没有查看该项目的权限")
        student_b.goto(base + "/projects/ink-frame/review/IF-07")
        expect(student_b.locator(".r5-page")).to_contain_text("没有查看该文稿的权限")
        assert student_b.context.request.get(base + "/api/v1/r5/media/target-v3.svg").status == 403
        assert student_b.context.request.get(base + "/api/v1/r5/media/actual-r1.svg").status == 403
        student_b.goto(base + "/")
        expect(student_b.locator("body")).not_to_contain_text("InkFrame")

        # Scoped agents: editor can read/comment but never sign review; outsider is denied.
        api = student_b.context.request
        assert api.get(base + "/api/v1/r5/projects/ink-frame", headers=_bearer(TOKENS["agent_editor"])).status == 200
        assert api.get(base + "/api/v1/r5/projects/ink-frame", headers=_bearer(TOKENS["agent_outsider"])).status == 403
        agent_comment = api.post(base + "/api/v1/r5/documents/IF-07/annotations", headers=_bearer(TOKENS["agent_editor"]), data={
            "paragraph_id": "p7", "quote": quote, "comment": "Agent 公开批注",
        })
        assert agent_comment.status == 200
        agent_review = api.post(base + "/api/v1/r5/documents/IF-07/review", headers=_bearer(TOKENS["agent_editor"]), data={
            "action": "approve", "note": "Agent 代签",
        })
        assert agent_review.status == 403
        print("auth: login/private annotation/member add-revoke/agent scope OK")
    finally:
        teacher_ctx.close(); student_a_ctx.close(); student_b_ctx.close()


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify the complete R5 example UI in Chromium")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--out", default="", help="workspace directory (default: fresh temp directory)")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--screenshots", default=str(DEFAULT_SHOTS))
    args = parser.parse_args()

    out_dir = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="loomind-r5-"))
    port = args.port or _free_port()
    if args.serve:
        serve(out_dir, port)
        return

    from examples.r5.r5_workspace import build_workspace
    from playwright.sync_api import expect, sync_playwright

    expect.set_options(timeout=20000)
    shots = Path(args.screenshots)
    shots.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []

    # 1) Open workspace: all panel features with auth disabled.
    build_workspace(out_dir, port=port)
    proc = start_server(out_dir, port)
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            for width, height in ((390, 844), (320, 720)):
                ctx = browser.new_context(viewport={"width": width, "height": height})
                page = ctx.new_page()
                page.set_default_timeout(12000)
                _record_page_errors(page, errors)
                try:
                    for path, name in (("/", "home"), ("/projects/ink-frame", "project"), ("/projects/ink-frame/review/IF-07", "review")):
                        page.goto(base + path, wait_until="load")
                        page.wait_for_timeout(1200)
                        assert not page.evaluate("document.documentElement.scrollWidth > innerWidth"), f"overflow {path} at {width}"
                        page.screenshot(path=str(shots / f"{name}-{width}.png"), full_page=True)
                finally:
                    ctx.close()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.set_default_timeout(12000)
            _record_page_errors(page, errors)
            try:
                page.goto(base + "/", wait_until="load")
                page.wait_for_selector(".r5-feature-card")
                check_open_workspace(page, base, shots)
            finally:
                ctx.close()
            browser.close()
        assert not errors, errors[:5]
        print(f"open-workspace browser verification passed (1280/390/320). Screenshots: {shots}")
    finally:
        stop_server(proc)

    # 2) Auth-enabled workspace: multi-user membership, private data and revocation.
    auth_dir = out_dir.parent / (out_dir.name + "-auth")
    auth_dir.mkdir(parents=True, exist_ok=True)
    auth_port = _free_port()
    build_workspace(auth_dir, port=auth_port, with_auth=True)
    auth_proc = start_server(auth_dir, auth_port)
    auth_base = f"http://127.0.0.1:{auth_port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            auth_errors: list[str] = []
            try:
                check_auth_workspace(browser, auth_base, shots, auth_errors)
            finally:
                browser.close()
        assert not auth_errors, auth_errors[:5]
        print("auth-workspace browser verification passed (multi-user + revocation + agents).")
    finally:
        stop_server(auth_proc)


if __name__ == "__main__":
    main()
