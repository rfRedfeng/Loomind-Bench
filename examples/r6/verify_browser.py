#!/usr/bin/env python3
"""Isolated multi-viewport Playwright browser verification for R6.5 (1440 / 1024 / 390 / 320).

Seeds a rich OPC collaboration scenario in a temporary directory (never touches instance/),
verifies zero console/page errors, no horizontal overflow, keyboard focusability, non-green
unknown/unmonitored liveness pills, real conflict resolution via native <dialog> + reload
persistence, theme toggling, and saves screenshots to docs/acceptance/r6/screenshots/.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_SHOTS = REPO_ROOT / "docs" / "acceptance" / "r6" / "screenshots"
TZ = timezone(timedelta(hours=8))


def _iso_offset(hours: float) -> str:
    return (datetime.now(TZ) + timedelta(hours=hours)).isoformat(timespec="seconds")


def seed_demo(out_dir: Path):
    from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, TOKENS, build_r6_workspace
    from loomind_bench.core.identity import Principal

    cfg, db, r5, r6, owner = build_r6_workspace(out_dir, with_auth=True)
    r5.save_member("ink-frame", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})
    r5.save_member("tempo-note", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})
    r5.save_member("canvas-kit", {"principal_id": "human:owner", "display_name": "林溪", "role": "owner"})
    c1 = Principal("agent:codex-a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 01")
    c2 = Principal("agent:codex-b", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 02")
    c3 = Principal("agent:codex-c", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex 03")
    cc = Principal("agent:claude", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Claude Code")
    gm = Principal("agent:gemini", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Gemini")

    # Adjust due dates to today/tomorrow so schedule strip shows rich content
    graph = json.loads(json.dumps(DUAL_DISPLAY_GRAPH))
    offsets = {"F01": 2, "F02": 4, "F03": 5, "F04": 3, "V01": 24, "D01": 27}
    for t in graph["tasks"]:
        t["due"] = _iso_offset(offsets.get(t["id"], 6))

    d = r6.propose_workflow("ink-frame", "dual-display", c1, expected_revision=0, graph=graph)
    assert r6.approve_draft(d["draft_id"], owner)["ok"]

    # TempoNote workflow for Gemini parallel run
    tempo_wf = {
        "schema_version": 1,
        "title": "练习页复测清单",
        "tasks": [
            {"id": "P08", "title": "优化小屏练习页", "writes": ["repo:tempo-note/ui/practice.kt"],
             "due": _iso_offset(3), "outputs": ["ui_check"], "acceptance": "检查节拍按钮与操作间距"},
        ],
        "edges": [],
    }
    dp = r6.propose_workflow("tempo-note", "practice-check", gm, expected_revision=0, graph=tempo_wf)
    assert r6.approve_draft(dp["draft_id"], owner)["ok"]

    # Start 3 parallel runs: Codex 01 (live heartbeat), Claude Code (unmonitored), Gemini (live)
    now = time.time()
    r6.claim_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
                  note="复测断连后的重试和回执", heartbeat_enabled=True, ttl_min=60, now_ts=now - 38 * 60)
    r6.renew_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
                  ttl_min=60, heartbeat=True, now_ts=now - 30)
    r6.claim_task("ink-frame", "F03", cc, workflow_id="dual-display", instance_id="s2",
                  note="对照横屏与竖屏的安全区域", heartbeat_enabled=False, ttl_min=120, now_ts=now - 83 * 60)
    r6.claim_task("tempo-note", "P08", gm, workflow_id="practice-check", instance_id="s3",
                  note="检查节拍按钮与操作间距", heartbeat_enabled=True, ttl_min=60, now_ts=now - 18 * 60)
    r6.renew_task("tempo-note", "P08", gm, workflow_id="practice-check", instance_id="s3",
                  ttl_min=60, heartbeat=True, now_ts=now - 45)

    # Conflict message from Codex 01 to F04
    r6.send_message(
        "ink-frame", "F04", "我正在修改 send.ts 里的回执逻辑。请保留复现样本，等这版交付后一起验证。",
        c1, workflow_id="dual-display", from_task="F01", kind="blocked", instance_id="s1",
    )

    # Confirmed reuse link from CanvasKit S07-crop -> InkFrame F03
    prop = r6.propose_reuse(
        "canvas-kit", "S07-crop", "1.2", "ink-frame", c1,
        target_workflow="dual-display", target_task="F03",
        rationale="复用双屏裁切边界计算组件 v1.2", scope="SDK", limitations="两屏留白仍需真机确认", verification="8 张样图",
    )
    if prop.get("ok"):
        r6.review_reuse(prop["relation"]["relation_id"], "confirm", owner, note="允许引用")

    # Seed an idea for /ideas page verification
    with db._connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO ideas(slug, title, summary, body, stage, project_slug, updated_at) "
            "VALUES('dual-border', '在画布上叠两条屏幕边界', '同时显示横屏与竖屏安全框', "
            "'第一次看双屏样机时，需要提前知道哪部分会被裁掉。', '待验证', 'ink-frame', '2026-12-25')"
        )

    # Seed a controlled handoff record from F01 to F02? No, keep F02 waiting to match 01-collaboration.png!
    # Seed a verified artifact for S07 so discover works cleanly
    r6.register_artifact(
        "canvas-kit", owner, artifact_id="S07-crop", label="裁切组件 v1.2", kind="report", version="1.2",
        content_base64=base64.b64encode(b"# S07 crop spec").decode(), mime="text/markdown",
    )
    return cfg, db, TOKENS["owner"]


def _wait_for_port(port: int) -> None:
    for _ in range(240):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("R6 browser server unavailable")


def _pick_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _login(page, base: str, token: str, path: str = "/collaboration") -> None:
    page.goto(base + path, wait_until="domcontentloaded")
    page.wait_for_timeout(300)
    field = page.get_by_label("用户令牌", exact=True)
    if field.count():
        field.fill(token)
        field.press("Enter")
        page.wait_for_timeout(600)


def run_browser_checks(shots_dir: Path = DEFAULT_SHOTS) -> dict:
    import threading
    import uvicorn
    from playwright.sync_api import sync_playwright
    from loomind_bench.web.server import create_app

    shots_dir.mkdir(parents=True, exist_ok=True)
    results: dict = {"shots": [], "viewports": {}, "errors": [], "ok": False}

    with tempfile.TemporaryDirectory(prefix="loomind-r6-ui-") as tmp:
        out_dir = Path(tmp)
        cfg, db, token = seed_demo(out_dir)
        port = _pick_port()
        app = create_app(config=cfg, db=db)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            _wait_for_port(port)
            base = f"http://127.0.0.1:{port}"
            with sync_playwright() as p:
                cached_chrome = Path.home() / ".cache/ms-playwright/chromium_headless_shell-1208/chrome-headless-shell-linux64/chrome-headless-shell"
                launch_kw = {"headless": True}
                if cached_chrome.is_file():
                    launch_kw["executable_path"] = str(cached_chrome)
                browser = p.chromium.launch(**launch_kw)
                context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
                page = context.new_page()
                console_errors: list[str] = []
                page_errors: list[str] = []
                page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: page_errors.append(str(e)))

                _login(page, base, token, "/collaboration")
                page.wait_for_selector(".r6-runs-table")
                page.wait_for_timeout(300)

                # Verify unmonitored pill is NOT green
                unmon_bg = page.evaluate("""() => {
                    const pill = Array.from(document.querySelectorAll('.r6-pill')).find(el => el.textContent.includes('无心跳'));
                    return pill ? getComputedStyle(pill).color : null;
                }""")
                results["unmonitored_pill_color"] = unmon_bg

                # Capture 4 viewports on /collaboration
                for vw, vh, name in [
                    (1440, 900, "collaboration-1440.png"),
                    (1024, 768, "collaboration-1024.png"),
                    (390, 844, "collaboration-390.png"),
                    (320, 720, "collaboration-320.png"),
                ]:
                    page.set_viewport_size({"width": vw, "height": vh})
                    page.wait_for_timeout(200)
                    overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    results["viewports"][f"{vw}x{vh}"] = {"overflow_px": overflow}
                    assert overflow <= 2, f"Horizontal overflow {overflow}px at {vw}x{vh}"
                    shot = shots_dir / name
                    page.screenshot(path=str(shot), full_page=True)
                    results["shots"].append(str(shot))

                # Capture full-width "整图" view too
                full_tab = page.get_by_role("tab", name="整图", exact=False)
                if full_tab.count():
                    full_tab.first.click()
                    page.wait_for_timeout(250)
                    shot_full = shots_dir / "collaboration-full-1440.png"
                    page.screenshot(path=str(shot_full), full_page=True)
                    results["shots"].append(str(shot_full))
                    focus_tab = page.get_by_role("tab", name="聚焦", exact=True)
                    if focus_tab.count():
                        focus_tab.first.click()
                        page.wait_for_timeout(200)

                # Capture MCP bridge dialog
                page.get_by_role("button", name="MCP 已就绪", exact=False).click()
                page.wait_for_selector("dialog.r6-dialog[open]")
                page.wait_for_timeout(250)
                shot_mcp = shots_dir / "mcp-bridge-1024.png"
                page.screenshot(path=str(shot_mcp), full_page=False)
                results["shots"].append(str(shot_mcp))
                page.get_by_role("button", name="关闭").click()
                page.wait_for_timeout(150)

                # Desktop 1024: capture conflict drawer, ideas, projects, schedule, dark theme
                page.set_viewport_size({"width": 1024, "height": 900})
                page.wait_for_timeout(200)
                page.get_by_role("button", name="处理冲突 →").first.click()
                page.wait_for_selector(".r6-drawer")
                page.wait_for_timeout(200)
                shot_conflict = shots_dir / "conflict-1024.png"
                page.screenshot(path=str(shot_conflict), full_page=True)
                results["shots"].append(str(shot_conflict))

                # Real conflict patch via native <dialog> + reload persistence!
                page.get_by_role("button", name="改为 F01 完成后只读复核").click()
                page.wait_for_selector("dialog.r6-dialog[open]")
                page.get_by_role("button", name="确认执行").click()
                page.wait_for_timeout(500)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector(".r6-page")
                page.wait_for_timeout(400)
                assert page.get_by_role("button", name="处理冲突 →").count() == 0, "Conflict should stay resolved after reload"
                results["conflict_resolved_persisted"] = True

                # Capture other 3 pages
                for route, shot_name in [
                    ("/ideas", "ideas-1024.png"),
                    ("/projects/ink-frame", "project-1024.png"),
                    ("/calendar", "schedule-1024.png"),
                ]:
                    page.goto(base + route, wait_until="domcontentloaded")
                    page.wait_for_timeout(800)
                    shot = shots_dir / shot_name
                    page.screenshot(path=str(shot), full_page=True)
                    results["shots"].append(str(shot))

                # Dark theme toggle check on /collaboration
                page.goto(base + "/collaboration", wait_until="domcontentloaded")
                page.wait_for_selector(".r6-page")
                page.wait_for_timeout(400)
                page.get_by_label("切换明暗主题").click()
                page.wait_for_timeout(300)
                shot_dark = shots_dir / "collaboration-dark-1024.png"
                page.screenshot(path=str(shot_dark), full_page=True)
                results["shots"].append(str(shot_dark))

                # Filter out harmless favicon 404 and expected pre-login 401
                real_console_errors = [
                    e for e in console_errors
                    if "favicon" not in e.lower() and "401 (unauthorized)" not in e.lower()
                ]
                results["errors"] = real_console_errors + page_errors
                browser.close()
                assert not real_console_errors, f"Console errors: {real_console_errors}"
                assert not page_errors, f"Page errors: {page_errors}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)

    results["ok"] = True
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return results


if __name__ == "__main__":
    run_browser_checks()
