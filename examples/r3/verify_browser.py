"""R3 B1/B2 browser verification at 1280 and 390 widths."""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ_NAME = "Asia/Shanghai"
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _now():
    return datetime.now(ZoneInfo(TZ_NAME))


def _today_prev():
    now = _now()
    today = now.date().isoformat()
    prev = (now.date() - timedelta(days=1)).isoformat()
    return today, prev, now.isoformat(timespec="seconds"), now.timestamp()


def _usage_body(mode: str) -> dict:
    today, prev, now_iso, now_ts = _today_prev()
    old = (_now() - timedelta(days=2)).isoformat(timespec="seconds")
    base = {
        "generated": now_iso,
        "timezone": TZ_NAME,
        "pc_status": "ok",
        "sources": [{"key": "usage-local", "name": "Local Usage"}],
    }
    if mode in ("initial", "ok1200", "ok1500"):
        today_val = 1500 if mode == "ok1500" else 1200
        total = 2300 if mode == "ok1500" else 2000
        payload = {**base,
                   "days": {prev: {"total": 800}, today: {"total": today_val}},
                   "day_cost": {prev: 0.08, today: 0.15 if mode == "ok1500" else 0.12},
                   "totals": {"tokens": total, "cost": 0.20}}
        return {"status": "ok", "payload": payload, "error": "", "data_at": now_iso,
                "source_results": [{"source_id": "usage-local", "status": "ok", "count": 2, "data_at": now_iso}]}
    if mode == "zero":
        payload = {**base,
                   "days": {prev: {"total": 800}, today: {"total": 0}},
                   "day_cost": {prev: 0.08, today: 0.0},
                   "totals": {"tokens": 800, "cost": 0.08}}
        return {"status": "ok", "payload": payload, "error": "", "data_at": now_iso,
                "source_results": [{"source_id": "usage-local", "status": "ok", "count": 1, "data_at": now_iso}]}
    if mode == "no_today":
        payload = {**base,
                   "days": {prev: {"total": 800}},
                   "day_cost": {prev: 0.08},
                   "totals": {"tokens": 2000, "cost": 0.20}}
        return {"status": "ok", "payload": payload, "error": "", "data_at": now_iso,
                "source_results": [{"source_id": "usage-local", "status": "ok", "count": 1, "data_at": now_iso}]}
    if mode == "failed":
        return {"status": "failed", "payload": {}, "error": "collector timeout", "data_at": now_iso,
                "source_results": [{"source_id": "usage-local", "status": "failed", "error": "collector timeout"}]}
    if mode == "stale":
        payload = {**base,
                   "days": {prev: {"total": 800}, today: {"total": 1200}},
                   "day_cost": {prev: 0.08, today: 0.12},
                   "totals": {"tokens": 2000, "cost": 0.20}}
        return {"status": "ok", "payload": payload, "error": "", "data_at": old,
                "source_results": [{"source_id": "usage-local", "status": "ok", "count": 2, "data_at": old}]}
    raise ValueError(mode)


def _ingest_api(base: str, write_token: str, mode: str) -> None:
    body = _usage_body(mode)
    report = {
        "schema_version": "1.0",
        "report_id": "r3-browser-" + mode + "-" + str(time.time_ns()),
        "collected_at": _now().isoformat(timespec="seconds"),
        "status": body["status"],
        "error": body["error"],
        "payload": body["payload"],
        "source_results": body["source_results"],
        "data_at": body["data_at"],
    }
    status, data = _post_json(base, "/api/v1/ingest/usage-tracker", write_token, report)
    assert status == 200, (status, data)


def _post_json(base: str, path: str, token: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        base + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token, "X-Loomind-CSRF": "1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"detail": raw}


def _restrict_operations(ds_dir: Path, dataset_id: str, operations: list[str]) -> None:
    schema_path = ds_dir / dataset_id / "schema.json"
    doc = json.loads(schema_path.read_text(encoding="utf-8"))
    doc["allowed_operations"] = operations
    schema_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_workspace(out_dir: Path, cfg) -> None:
    from loomind_bench.core.builder import BuilderService
    from loomind_bench.core.datasets import DatasetStore
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.identity import Principal
    from loomind_bench.core.page_store import PageStore
    today, prev, now_iso, now_ts = _today_prev()
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    db.register_plugin("usage-tracker", {
        "name": "Usage Tracker", "heartbeat_timeout_seconds": 3600, "stale_after_seconds": 86400,
        "sources": [{"id": "usage-local", "name": "Local Usage"}],
    }, now_ts=now_ts)
    init = _usage_body("initial")
    db.ingest_plugin("usage-tracker", init["payload"], status="ok", report_id="r3-init-usage",
                     collected_at=now_iso, data_at=init["data_at"], now_ts=now_ts,
                     source_results=init["source_results"])

    ds_dir = out_dir / "datasets"
    store = DatasetStore(ds_dir)
    store.create_dataset({
        "id": "daily_tasks", "label": "日常任务", "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "任务", "required": True, "maxLength": 200},
            {"id": "completed", "type": "boolean", "role": "completed", "label": "完成", "default": False},
        ],
    })
    for idx, (title, done) in enumerate([("核对每日构建", True), ("整理 B1 字段文案", False), ("验证双端同步", False)]):
        store.create("daily_tasks", {"title": title, "completed": done}, principal_id="seed", request_id="r3-t" + str(idx))
    store.create_dataset({
        "id": "workout_log", "label": "健身打卡", "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "运动项目", "required": True},
            {"id": "duration_min", "type": "number", "label": "运动时长", "unit": "分钟"},
            {"id": "date", "type": "date", "label": "打卡日期"},
            {"id": "note", "type": "text", "label": "备注", "maxLength": 100},
        ],
    })
    store.create("workout_log", {"title": "深蹲", "duration_min": 45, "date": today, "note": "力量"}, principal_id="seed", request_id="r3-w1")
    store.create("workout_log", {"title": "慢跑", "duration_min": 30, "date": prev, "note": "有氧"}, principal_id="seed", request_id="r3-w2")
    store.create_dataset({
        "id": "projects_ref", "label": "项目主表", "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "项目名称", "required": True},
            {"id": "owner_ctx", "type": "text", "label": "业务上下文"},
        ],
    })
    p1 = store.create("projects_ref", {"title": "核心引擎", "owner_ctx": "项目甲 · 主工作台"}, principal_id="seed", request_id="r3-p1")
    p2 = store.create("projects_ref", {"title": "核心引擎", "owner_ctx": "项目乙 · 归档"}, principal_id="seed", request_id="r3-p2")
    store.create_dataset({
        "id": "progress_log", "label": "项目进展日志", "storage_kind": "append_log",
        "fields": [
            {"id": "project", "type": "ref", "role": "parent_ref", "label": "所属项目", "ref_target": "dataset.projects_ref", "required": True},
            {"id": "title", "type": "text", "role": "title", "label": "进展标题", "required": True},
        ],
    })
    for idx in range(1, 7):
        store.create("progress_log", {"project": p1["id"], "title": "里程碑进展 #" + str(idx)}, principal_id="seed", request_id="r3-pr" + str(idx))
    store.create("progress_log", {"project": p2["id"], "title": "里程碑进展 #7"}, principal_id="seed", request_id="r3-pr7")
    store.create_dataset({
        "id": "toggle_only", "label": "仅可勾选任务",
        "allowed_operations": ["describe", "read", "aggregate", "create", "update"],
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "任务", "required": True},
            {"id": "completed", "type": "boolean", "role": "completed", "label": "完成", "default": False},
        ],
    })
    store.create("toggle_only", {"title": "只允许更新状态", "completed": False}, principal_id="seed", request_id="r3-tg1")
    _restrict_operations(ds_dir, "toggle_only", ["describe", "read", "aggregate", "update"])
    store.create_dataset({
        "id": "readonly_tasks", "label": "只读任务",
        "allowed_operations": ["describe", "read", "aggregate", "create", "update", "delete"],
        "fields": [
            {"id": "title", "type": "text", "role": "title", "label": "任务", "required": True},
            {"id": "completed", "type": "boolean", "role": "completed", "label": "完成", "default": False},
        ],
    })
    store.create("readonly_tasks", {"title": "只读任务一", "completed": False}, principal_id="seed", request_id="r3-ro1")
    _restrict_operations(ds_dir, "readonly_tasks", ["describe", "read", "aggregate"])

    pages = PageStore(db, out_dir / "pages")
    builder = BuilderService(db, pages, datasets_dir=ds_dir)
    principal = Principal("seed:builder", "agent", frozenset({"read", "write"}), frozenset({"*"}), "open")

    def publish(spec: dict, request_id: str) -> None:
        prev_plan = builder.preview(spec, principal)
        builder.publish(prev_plan["plan_id"], request_id, principal)

    publish({
        "id": "daily-work", "label": "每日工作", "route": "/daily-work",
        "purpose": "列出还没完成的任务并显示今天用了多少 Token",
        "views": [
            {"id": "open-tasks", "type": "TaskList", "heading": "待完成任务", "source": "dataset.daily_tasks",
             "default_filter": {"completed": False}, "actions": ["create", "update", "delete"]},
            {"id": "today-tokens", "type": "Metric", "heading": "今日 Token",
             "source": "usage:projection:today_tokens", "actions": ["read"]},
        ],
        "pin_to_overview": ["today-tokens"],
    }, "r3-init-daily-work")
    publish({
        "id": "fitness", "label": "健身打卡", "route": "/fitness",
        "purpose": "记录运动项目、运动时长与打卡日期",
        "views": [{"id": "workout-table", "type": "RecordTable", "heading": "健身打卡记录",
                   "source": "dataset.workout_log", "actions": ["create", "update", "delete"]}],
    }, "r3-init-fitness")
    publish({
        "id": "ref-log", "label": "项目进展", "route": "/ref-log",
        "purpose": "查看项目进展与所属项目",
        "views": [{"id": "progress-table", "type": "RecordTable", "heading": "项目进展记录",
                   "source": "dataset.progress_log", "actions": []}],
    }, "r3-init-ref-log")
    publish({
        "id": "toggle-only", "label": "仅可勾选任务", "route": "/toggle-only",
        "purpose": "只允许更新完成状态",
        "views": [{"id": "toggle-tasks", "type": "TaskList", "heading": "可勾选任务",
                   "source": "dataset.toggle_only", "actions": ["update"]}],
    }, "r3-init-toggle-only")
    publish({
        "id": "readonly-page", "label": "只读任务", "route": "/readonly-page",
        "purpose": "只读任务列表",
        "views": [{"id": "readonly-tasks", "type": "TaskList", "heading": "只读任务",
                   "source": "dataset.readonly_tasks", "actions": ["create", "update", "delete"]}],
    }, "r3-init-readonly-page")
    publish({
        "id": "canon-usage", "label": "通用用量", "route": "/canon-usage",
        "purpose": "通过通用提供方能力绑定的今日 Token",
        "views": [{"id": "today", "type": "Metric", "heading": "通用今日 Token",
                   "capability_id": "usage:projection:today_tokens", "params": {"window": "today"}, "actions": ["read"]}],
    }, "r3-init-canon-usage")
    overview_state = builder.overview_summary(principal)
    overview_preview = builder.preview_overview([
        {"action": "add", "target_app": "canon-usage", "target_view": "today", "heading": "总览实例用量",
         "params": {"window": "today"}, "width": "half"},
    ], principal, expected_revision=overview_state["revision"])
    builder.publish(overview_preview["plan_id"], "r3-init-overview-instance", principal)


def serve(out_dir: Path, port: int) -> None:
    import uvicorn
    from loomind_bench.config import load_config
    from loomind_bench.web.server import create_app
    config_path = out_dir / "site.json"
    if not config_path.exists():
        site = {
            "db_path": str(out_dir / "loomind.db"),
            "host": "127.0.0.1", "port": port,
            "display_time_zone": TZ_NAME,
            "modules": {"usage": True},
            "semantic_search": {"enabled": False},
            "auth": {
                "enabled": True,
                "user_token": secrets.token_urlsafe(18),
                "read_token": secrets.token_urlsafe(18),
                "write_token": secrets.token_urlsafe(18),
                "agents": {"builder": {"token": secrets.token_urlsafe(18), "role": "write", "resources": ["*"]}},
            },
            "base_url": "http://127.0.0.1:" + str(port),
        }
        config_path.write_text(json.dumps(site, indent=2), encoding="utf-8")
        cfg = load_config(str(config_path))
        build_workspace(out_dir, cfg)
    cfg = load_config(str(config_path))
    uvicorn.run(create_app(config=cfg), host="127.0.0.1", port=port, log_level="warning")


def _wait_for_port(proc: subprocess.Popen, port: int) -> None:
    for _ in range(200):
        if proc.poll() is not None:
            raise RuntimeError("R3 Demo exited before startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("R3 Demo unavailable")


def _start_server(out_dir: Path, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        [os.getenv("BENCH_PYTHON", sys.executable), __file__, "--serve", str(out_dir), "--port", str(port)],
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


def _login(page, base: str, token: str, expect_text: object, path: str = "/") -> None:
    from playwright.sync_api import expect
    page.goto(base + path)
    filled = False
    for _ in range(80):
        field = page.get_by_label("用户令牌", exact=True)
        if field.count():
            field.fill(token)
            field.press("Enter")
            filled = True
            break
        page.wait_for_timeout(100)
    assert filled or page.get_by_label("用户令牌", exact=True).count() == 0
    expect(page.locator("body")).to_contain_text(expect_text)


def check(browser, out_dir: Path, port: int, width: int) -> None:
    from playwright.sync_api import expect
    base = "http://127.0.0.1:" + str(port)
    server = _start_server(out_dir, port)
    site = json.loads((out_dir / "site.json").read_text(encoding="utf-8"))
    user_token = site["auth"]["user_token"]
    write_token = site["auth"]["write_token"]
    ctx_a = browser.new_context(viewport={"width": width, "height": 844})
    ctx_b = browser.new_context(viewport={"width": width, "height": 844})
    ctx_c = browser.new_context(viewport={"width": width, "height": 844})
    page = ctx_a.new_page()
    overview = ctx_b.new_page()
    generic = ctx_c.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    overview.on("pageerror", lambda err: errors.append(str(err)))
    generic.on("pageerror", lambda err: errors.append(str(err)))
    page.set_default_timeout(10000)
    overview.set_default_timeout(10000)
    generic.set_default_timeout(10000)

    def check_width(target) -> None:
        target.wait_for_timeout(120)
        assert target.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal overflow at " + str(width) + ": " + target.url

    def metric_text(target) -> str:
        loc = target.locator(".widget-metric").first
        return loc.inner_text() if loc.count() else target.locator("body").inner_text()

    try:
        # 1. Main page + overview baseline (filtered count vs all completion rate).
        _login(page, base, user_token, "当前筛选 2 条 · 全部 3 条", "/daily-work")
        expect(page.locator("body")).to_contain_text("全部完成 1/3（33%）")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?200\s*tokens"))
        check_width(page)

        _login(overview, base, user_token, re.compile(r"1,?200\s*tokens"))
        expect(overview.locator("body")).to_contain_text("查看 每日工作")
        expect(overview.locator("body")).to_contain_text("总览实例用量")
        expect(overview.locator(".dashboard-widget[data-widget-type='ViewRef']")).to_have_count(2)
        check_width(overview)

        _login(generic, base, user_token, re.compile(r"1,?200\s*tokens"), "/canon-usage")
        expect(generic.locator("body")).to_contain_text("通用今日 Token")
        check_width(generic)

        # 2. B1 fitness labels, units, sort names, ref resolution, update-only, read-only.
        page.goto(base + "/fitness")
        expect(page.locator("table.p1-data-table thead")).to_contain_text("运动项目")
        headers = page.locator("table.p1-data-table thead th").all_inner_texts()
        assert "运动项目" in headers and "运动时长（分钟）" in headers and "打卡日期" in headers, headers
        sort_options = page.locator("select[aria-label=\"排序字段\"] option").all_inner_texts()
        assert "运动项目 ↑" in sort_options and "运动时长（分钟） ↑" in sort_options, sort_options
        page.select_option("select[aria-label=\"排序字段\"]", label="运动时长（分钟） ↑")
        expect(page.locator("table.p1-data-table tbody tr").first).to_contain_text("慢跑")
        expect(page.locator("table.p1-data-table tbody tr").first).to_contain_text("30")
        expect(page.locator("body")).to_contain_text("深蹲")
        check_width(page)

        page.goto(base + "/ref-log")
        expect(page.locator("body")).to_contain_text("核心引擎（业务上下文：项目甲 · 主工作台）")
        expect(page.locator("body")).to_contain_text("核心引擎（业务上下文：项目乙 · 归档）")
        table_text = page.locator("table.p1-data-table").inner_text()
        assert "rec-000" not in table_text
        check_width(page)

        page.goto(base + "/toggle-only")
        expect(page.locator("body")).to_contain_text("只允许更新状态")
        assert page.get_by_label("新增任务").count() == 0
        assert page.get_by_role("button", name="删除").count() == 0
        checkbox = page.locator(".task-list-item input.task-checkbox").first
        expect(checkbox).to_be_enabled()
        checkbox.click()
        expect(page.locator(".task-list-item.is-done")).to_have_count(1)
        check_width(page)

        page.goto(base + "/readonly-page")
        expect(page.locator("body")).to_contain_text("只读任务一")
        expect(page.locator("body")).to_contain_text("只读")
        expect(page.locator(".task-list-item input.task-checkbox").first).to_be_disabled()
        assert page.get_by_label("新增任务").count() == 0
        assert page.get_by_role("button", name="编辑").count() == 0
        assert page.get_by_role("button", name="删除").count() == 0
        status, body = _post_json(base, "/api/v1/data/dataset.readonly_tasks/operations", write_token, {
            "operation": "update", "id": "rec-0001", "expected_revision": 1, "request_id": "r3-ro-deny",
            "data": {"completed": True},
        })
        assert status in (403, 422), (status, body)
        check_width(page)

        # 3. B2 live sync between page and overview without browser reload.
        page.goto(base + "/daily-work")
        expect(page.locator("body")).to_contain_text("当前筛选 2 条")
        page.evaluate("window.__r3NoReload = 1")
        overview.evaluate("window.__r3NoReload = 1")
        generic.evaluate("window.__r3NoReload = 1")
        _ingest_api(base, write_token, "ok1500")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))
        expect(overview.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))
        expect(generic.locator("body")).to_contain_text(re.compile(r"1,?500\s*tokens"))
        assert page.evaluate("window.__r3NoReload") == 1
        assert overview.evaluate("window.__r3NoReload") == 1
        assert generic.evaluate("window.__r3NoReload") == 1

        _ingest_api(base, write_token, "zero")
        expect(page.locator(".widget-metric .text-2xl").first).to_have_text("0 tokens")
        expect(overview.locator(".dashboard-widget[data-widget-type='ViewRef'] .text-2xl").first).to_have_text("0 tokens")
        expect(generic.locator(".widget-metric .text-2xl").first).to_have_text("0 tokens")
        assert "暂无样本" not in page.locator("body").inner_text()
        assert "暂无样本" not in overview.locator("body").inner_text()

        _ingest_api(base, write_token, "no_today")
        expect(page.locator("body")).to_contain_text("暂无样本")
        expect(overview.locator("body")).to_contain_text("暂无样本")
        expect(generic.locator("body")).to_contain_text("暂无样本")
        assert "采集失败" not in page.locator("body").inner_text()
        expect(page.locator("body")).to_contain_text("整理 B1 字段文案")
        check_width(page)

        _ingest_api(base, write_token, "failed")
        expect(page.locator("body")).to_contain_text("采集失败")
        expect(overview.locator("body")).to_contain_text("采集失败")
        expect(generic.locator("body")).to_contain_text("采集失败")
        expect(page.locator("body")).to_contain_text("整理 B1 字段文案")

        _ingest_api(base, write_token, "stale")
        expect(page.locator("body")).to_contain_text("数据已过期")
        expect(overview.locator("body")).to_contain_text("数据已过期")
        expect(generic.locator("body")).to_contain_text("数据已过期")
        check_width(page)

        # 4. Unauthorized immediately clears old value in the metric card.
        page.route("**/api/v1/data/usage*", lambda route: route.fulfill(
            status=403, content_type="application/json",
            body=json.dumps({"ok": False, "reason": "forbidden", "status": 403}),
        ))
        _ingest_api(base, write_token, "ok1200")
        expect(page.locator("body")).to_contain_text("无权查看此指标")
        card = metric_text(page)
        assert "tokens" not in card, card
        page.unroute("**/api/v1/data/usage*")
        _ingest_api(base, write_token, "ok1200")
        expect(page.locator("body")).to_contain_text(re.compile(r"1,?200\s*tokens"))
        expect(overview.locator("body")).to_contain_text(re.compile(r"1,?200\s*tokens"))

        # 5. Uninstalled collector is distinct and does not block tasks.
        db_path = site["db_path"]
        conn = sqlite3.connect(db_path)
        try:
            for table in ("plugin_data", "plugin_runtime", "plugin_registry"):
                conn.execute("DELETE FROM " + table + " WHERE plugin_id = ?", ("usage-tracker",))
            conn.commit()
        finally:
            conn.close()
        status, _body = _post_json(base, "/api/v1/data/dataset.daily_tasks/operations", write_token, {
            "operation": "create", "request_id": "r3-uninstall-trigger",
            "data": {"title": "卸载后新增任务", "completed": False},
        })
        assert status == 200, (status, _body)
        expect(page.locator("body")).to_contain_text("用量采集器未安装")
        expect(overview.locator("body")).to_contain_text("用量采集器未安装")
        expect(generic.locator("body")).to_contain_text("用量采集器未安装")
        expect(page.locator("body")).to_contain_text("卸载后新增任务")
        check_width(page)
        check_width(overview)

        # 6. Disabled module degrades cleanly while tasks remain usable.
        _stop_server(server)
        site_doc = json.loads((out_dir / "site.json").read_text(encoding="utf-8"))
        site_doc["modules"] = {"usage": False}
        (out_dir / "site.json").write_text(json.dumps(site_doc, indent=2), encoding="utf-8")
        server = _start_server(out_dir, port)
        page.goto(base + "/daily-work")
        expect(page.locator("body")).to_contain_text("用量模块已停用")
        expect(page.locator("body")).to_contain_text("卸载后新增任务")
        check_width(page)
        overview.goto(base + "/")
        expect(overview.locator("body")).to_contain_text("用量模块已停用")
        check_width(overview)
        generic.goto(base + "/canon-usage")
        expect(generic.locator("body")).to_contain_text("用量模块已停用")
        check_width(generic)
    finally:
        ctx_a.close()
        ctx_b.close()
        ctx_c.close()
        _stop_server(server)
    assert not errors, errors
    print(width, "R3 B1/B2 browser checks OK", flush=True)


def main() -> None:
    if "--serve" in sys.argv:
        idx = sys.argv.index("--serve")
        out_dir = Path(sys.argv[idx + 1])
        port = int(sys.argv[sys.argv.index("--port") + 1])
        serve(out_dir, port)
        return
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        for width in (1280, 390):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            import tempfile
            with tempfile.TemporaryDirectory() as root:
                out_dir = Path(root) / ("r3-demo-" + str(width))
                out_dir.mkdir(parents=True, exist_ok=True)
                browser = pw.chromium.launch()
                try:
                    check(browser, out_dir, port, width)
                finally:
                    browser.close()


if __name__ == "__main__":
    main()
