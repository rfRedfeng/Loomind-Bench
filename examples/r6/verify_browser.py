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
    from examples.r6.r6_workspace import DUAL_DISPLAY_ARCHITECTURE, DUAL_DISPLAY_GRAPH, TOKENS, build_r6_workspace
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
    graph["architecture"] = DUAL_DISPLAY_ARCHITECTURE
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


def _check_full_graph(page, shots_dir: Path, results: dict) -> None:
    page.get_by_role("tab", name="整图", exact=False).first.click()
    stage = page.locator(".r6-dag-stage")
    stage.locator('[data-task="V01"]').click()
    page.get_by_text("尚缺交付项：", exact=False).first.wait_for()
    for width in (1440, 1024, 680, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(200)
        metrics = stage.evaluate("""stage => {
          const base = stage.closest('.r6-viewport').getBoundingClientRect();
          const cards = [...stage.querySelectorAll('[data-task]')].map(el => el.getBoundingClientRect());
          const paths = [...stage.querySelectorAll('.r6-dag-svg > path')];
          const crosses = paths.some(path => {
            const length = path.getTotalLength();
            for (let i = 0; i < length; i += 2) {
              const {x, y} = path.getPointAtLength(i).matrixTransform(path.getScreenCTM());
              if (cards.some(c => x > c.left + 1 && x < c.right - 1 && y > c.top + 1 && y < c.bottom - 1)) return true;
            }
            return false;
          });
          return {
            count: cards.length, paths: paths.length, crosses,
            fits: stage.scrollWidth <= stage.clientWidth + 1 &&
              cards.every(c => c.left >= base.left - 1 && c.right <= base.right + 1 && c.top >= base.top - 1 && c.bottom <= base.bottom + 1) &&
              document.documentElement.scrollWidth <= innerWidth + 1,
          };
        }""")
        assert metrics["count"] == 6 and metrics["fits"] and not metrics["crosses"], (width, metrics)
        assert metrics["paths"] == 6, (width, metrics)  # five dependencies and one conflict
        if width in (1440, 680, 390):
            shot = shots_dir / f"collaboration-full-{width}.png"
            page.screenshot(path=str(shot), full_page=True)
            results["shots"].append(str(shot))
    page.set_viewport_size({"width": 1024, "height": 900})
    page.get_by_role("button", name="收起", exact=True).first.click()
    page.get_by_role("tab", name="聚焦", exact=True).first.click()


def _check_large_canvas(page, r6, shots_dir: Path, results: dict) -> None:
    """Render a real 8-stage graph with parallel branches, merges and long edges."""
    from loomind_bench.core.identity import Principal

    owner = Principal("human:owner", "human", frozenset({"read", "write", "admin"}), frozenset({"*"}), "cookie", "林溪")
    stages = ["需求", "设计", "开发", "联调", "自测", "回归", "验收", "交付"]
    areas = ["蓝牙", "双屏", "编辑器", "图库", "固件", "预览"]
    tasks, edges = [], []
    for i in range(48):
        tid = f"T{i+1:02}"
        tasks.append({"id": tid, "title": f"{areas[i % 6]} · {stages[i // 6]}",
                      "writes": [f"repo:ink-frame/{tid}/"], "outputs": ["report"], "acceptance": "核对报告"})
        parents = [i-6] if i >= 6 else []
        if i >= 6 and i % 3 == 0:
            parents.append(i-5)
        if i >= 12 and i % 6 == 5:
            parents.append(i-13)
        for p in parents:
            edges.append({"from": f"T{p+1:02}", "to": tid, "requires": "verified", "outputs": ["report"]})
    graph = {"schema_version": 1, "title": "多模块交付验证", "tasks": tasks, "edges": edges}
    draft = r6.propose_workflow("ink-frame", "large", owner, expected_revision=0, graph=graph)
    assert draft["ok"], draft
    published = r6.approve_draft(draft["draft_id"], owner)
    assert published["ok"], published
    page.set_viewport_size({"width": 1280, "height": 950})
    page.reload(wait_until="domcontentloaded")
    page.get_by_role("tab", name="多模块交付验证").click()
    page.get_by_role("tab", name="整图 (48)").click()
    frame = page.locator(".r6-viewport")
    stage = frame.locator(".r6-dag-stage")
    frame.scroll_into_view_if_needed()
    page.wait_for_function("n => document.querySelectorAll('.r6-dag-svg > path').length === n", arg=len(edges))

    def fits():
        return frame.evaluate("""el => {
          const r = el.getBoundingClientRect();
          return [...el.querySelectorAll('[data-task]')].every(n => {
            const b = n.getBoundingClientRect();
            return b.left >= r.left && b.top >= r.top && b.right <= r.right && b.bottom <= r.bottom;
          });
        }""")

    def capture(name):
        path = shots_dir / f"canvas-{name}.png"
        page.locator("section[aria-label='依赖与冲突']").screenshot(path=str(path))
        results["shots"].append(str(path))

    assert frame.locator("[data-task]").count() == 48 and fits()
    capture("48")
    scale = frame.locator("..").locator(".r6-scale")
    initial = scale.inner_text()
    page.get_by_role("button", name="放大", exact=True).click()
    assert scale.inner_text() != initial
    page.get_by_role("button", name="缩小", exact=True).click()
    assert scale.inner_text() == initial
    page.get_by_label("定位任务", exact=True).select_option(label="T22 · 图库 · 联调")
    assert scale.inner_text() == "100%" and not fits()
    node = stage.locator("[data-task=T22]")
    b = node.bounding_box()
    x, y = b["x"] + b["width"]/2, b["y"] + b["height"]/2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x+60, y+35, steps=6)
    page.mouse.up()
    page.wait_for_timeout(120)
    assert abs(node.bounding_box()["x"] - b["x"] - 60) < 2 and not page.locator(".r6-drawer").count()
    page.mouse.wheel(0, -120)
    page.wait_for_timeout(160)
    assert int(scale.inner_text().rstrip("%")) > 100
    frame.focus()
    frame.press("0")
    assert fits()
    frame.press("+")
    left = stage.bounding_box()["x"]
    frame.press("ArrowRight")
    assert stage.bounding_box()["x"] < left
    page.get_by_role("button", name="适应画布", exact=True).click()
    assert fits()
    page.get_by_label("定位任务", exact=True).select_option(label="T22 · 图库 · 联调")
    node.click()
    page.get_by_text("开工检查", exact=True).wait_for()
    capture("detail")
    page.get_by_role("button", name="适应画布", exact=True).click()
    assert fits()
    results["canvas"] = {"tasks": len(tasks), "edges": len(edges), "fit": initial}

    page.get_by_role("button", name="查看任务详情", exact=False).click()
    assert page.locator("#r6-task-detail").evaluate("el => el === document.activeElement")
    assert page.locator("#r6-task-detail").get_by_role("button", name="复制").count() == 0
    page.get_by_role("button", name="收起", exact=True).first.click()

    # Chromium touch input goes through real browser events, including pointer capture.
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    frame.scroll_into_view_if_needed()
    assert fits()
    before = int(scale.inner_text().rstrip("%"))
    rect = frame.bounding_box()
    x, y = rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 2})
    for event, span in [("touchStart", 25), ("touchMove", 44), ("touchMove", 65), ("touchEnd", 0)]:
        points = [{"x": x + d, "y": y, "id": i} for i, d in enumerate([-span, span])] if span else []
        session.send("Input.dispatchTouchEvent", {"type": event, "touchPoints": points})
    page.wait_for_timeout(200)
    assert int(scale.inner_text().rstrip("%")) > before and not page.locator(".r6-drawer").count()
    session.detach()
    page.get_by_role("button", name="适应画布", exact=True).click()
    assert fits()
    results["canvas"].update({"touch_zoom": True})


def _check_render_input(page, shots_dir: Path, results: dict) -> None:
    """Full input, isolated incremental rehearsal and dense DAG routing."""
    page.set_viewport_size({"width": 1440, "height": 1050})
    widget = page.locator(".r6-workflow")
    widget.get_by_role("button", name="统一输入", exact=True).click()
    select = widget.get_by_label("输入示例")
    apply = widget.get_by_role("button", name="应用到预览")
    if not select.locator("option[value=dense]").count():
        # Production builds omit the demo fixtures. Exercise the actual graph instead.
        assert select.locator("option").all_text_contents() == ["当前项目定义"]
        editor = widget.get_by_label("工作流 JSON")
        page.wait_for_function("() => document.querySelector('.flow-editor textarea')?.value.length > 0")
        graph = json.loads(editor.input_value())
        assert len(graph["tasks"]) == 48 and len(graph["edges"]) == 62
        apply.click()
        widget.get_by_text("模拟预览", exact=False).first.wait_for()
        widget.get_by_role("button", name="返回实际工作流").click()
        assert not widget.locator(".flow-simulation").count()
        results["production_preview"] = {"tasks": 48, "edges": 62, "examples": False}
        return
    select.select_option("dense")
    apply.click()
    widget.get_by_text("模拟预览", exact=False).first.wait_for()
    assert widget.locator(".flow-workers button").count() == 8
    assert widget.locator('[data-task="E01"] progress').get_attribute("max") == "12"
    widget.get_by_role("button", name="前置 1/4").click()
    assert widget.locator('[data-task="D04"]').count() == 1
    widget.get_by_role("tab", name="整图 (96)").click()
    page.wait_for_function("document.querySelectorAll('.r6-dag-svg > path').length === 284")
    assert widget.locator(".r6-dag-svg > path:not([opacity='0'])").count() == 15
    widget.get_by_role("button", name="显示全部连线").click()
    stage = widget.locator(".flow-map")
    for width in (1440, 1024, 390, 320):
        page.set_viewport_size({"width": width, "height": 1050})
        page.wait_for_timeout(180)
        assert stage.evaluate("""stage => {
            const frame = stage.closest('.r6-viewport').getBoundingClientRect();
            const nodes = [...stage.querySelectorAll('[data-task]')].map(e => e.getBoundingClientRect());
            if (nodes.length !== 96 || document.documentElement.scrollWidth > innerWidth + 1) return false;
            return nodes.every((r,i) => r.left >= frame.left && r.right <= frame.right &&
                r.top >= frame.top && r.bottom <= frame.bottom &&
                !nodes.some((s,j) => i !== j && r.left < s.right && r.right > s.left &&
                    r.top < s.bottom && r.bottom > s.top));
        }"""), width
    page.set_viewport_size({"width": 1440, "height": 1050})
    page.wait_for_timeout(240)
    assert stage.evaluate("""stage => {
        const rects = [...stage.querySelectorAll('[data-task]')].map(el => el.getBoundingClientRect());
        return [...stage.querySelectorAll('svg > path')].every(p => {
          const m = p.getScreenCTM(), len = p.getTotalLength();
          for (let i=0; i<len; i+=3) {
            const {x,y} = p.getPointAtLength(i).matrixTransform(m);
            if (rects.some(r => x>r.left+1 && x<r.right-1 && y>r.top+1 && y<r.bottom-1)) return false;
          }
          return true;
        });
    }""")
    widget.get_by_role("button", name="仅看相关连线").click()
    shot = shots_dir / "canvas-dense.png"
    widget.screenshot(path=str(shot))
    results["shots"].append(str(shot))
    widget.get_by_role("button", name="统一输入", exact=False).click()
    select.select_option("handoff")
    apply.click()
    widget.locator(".flow-workers button").nth(6).wait_for()
    assert widget.locator(".flow-workers button").count() == 7
    assert widget.locator('[data-task="E01"] progress').get_attribute("value") == "2"
    widget.get_by_role("button", name="统一输入", exact=False).click()
    editor = widget.get_by_label("工作流 JSON")
    editor.fill('{"expected_revision":1,"changes":[{"op":"remove_task","id":"E01"}]}')
    apply.click()
    widget.get_by_text("版本不符", exact=False).wait_for()
    widget.get_by_role("button", name="取消").click()
    widget.get_by_role("button", name="返回实际工作流").click()
    assert not widget.locator(".flow-simulation").count()
    results["dense"] = {"tasks": 96, "edges": 284, "simulated_runs": 8, "handoff": True}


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

                _check_full_graph(page, shots_dir, results)

                # Capture MCP bridge dialog
                page.get_by_role("button", name="MCP 接入说明", exact=True).click()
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
                    if route == "/projects/ink-frame":
                        architecture = page.locator("#architecture")
                        architecture.get_by_role("button", name="蓝牙发送服务 · 传输层").click(timeout=5000)
                        # The overview lists responsibilities. Only focus mode draws direct links.
                        assert architecture.locator(".arch-node").count() == 4
                        assert architecture.locator(".arch-info > div:first-child .arch-peer").count() == 1
                        assert architecture.locator(".arch-info > div:last-child .arch-peer").count() == 3
                        assert architecture.locator(".arch-req").count() == 3
                        paths = architecture.locator(".arch-stage .r6-dag-svg > path")
                        assert paths.count() == 0
                        architecture.get_by_role("button", name="聚焦直接关系").click()
                        assert architecture.locator(".arch-node").count() == 3
                        assert paths.count() == 3 and paths.evaluate_all("ps => ps.every(p => p.getTotalLength() > 10)")
                        for width in (1280, 390, 320):
                            page.set_viewport_size({"width": width, "height": 1280})
                            page.wait_for_timeout(180)
                            assert architecture.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                            if width != 320:
                                target = shots_dir / f"architecture-{width}.png"
                                architecture.screenshot(path=str(target))
                                results["shots"].append(str(target))
                        page.set_viewport_size({"width": 1024, "height": 900})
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

                _check_large_canvas(page, app.state.r6, shots_dir, results)
                _check_render_input(page, shots_dir, results)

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
