"""Serve the original Dashboard views from the Bench database."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from loomind_bench.core.business_ops.observability import usage_snapshot
from loomind_bench.core.domain_codes import legacy_project
from loomind_bench.core.operations import OperationService
from loomind_bench.web.auth import principal_from_request
from loomind_bench.web.user_session import issue_user_session, user_token_matches

from . import discovery, project_page, render, tasks
from .importer import SNAPSHOT


PAGES = {href: label for _, label, href in render.NAV + render.NAV_LOW}
ROOT_PATHS = {"/", "/dashboard-login", discovery.PATH, "/tasks.html", "/evidence.html", *("/" + href for href in PAGES)}
DETAIL_PATH = re.compile(r"/(?:projects|ideas)/[^/]+\.html\Z")


def owns_path(path: str) -> bool:
    return path in ROOT_PATHS or bool(DETAIL_PATH.fullmatch(path))


def text_index(cfg) -> str:
    links = [f"- [{label}](/{href})" for href, label in PAGES.items()]
    if cfg.semantic_search.enabled:
        links.append("- [发现与联想](/discover.html)：语义发现与关联审阅。")
    if cfg.module_enabled("usage"):
        links.append("- [标准用量页](/usage)：通过 V2 页面定义、绑定和布局渲染采集快照。")
    if cfg.module_enabled("connections"):
        links.append("- [采集器运行状态](/connections)：查看 SDK 注册与最近报告。")
    return (
        "# Loomind Dashboard\n\n> 工作台页面索引与 Agent 接入说明。\n\n"
        "## 面板\n\n" + "\n".join(links) + "\n\n"
        "## Agent\n\n"
        "- [MCP](/mcp) 使用 Streamable HTTP 和 Bearer 凭据。\n"
        "- `loomind_data` 可读取并维护项目、想法、待办、日程和待确认事项。"
        "更新时传入读取返回的 revision 及唯一 request_id。\n"
        "- 采集器使用 `/api/v1/plugins/{id}/register` 和 `/api/v1/ingest/{id}`；"
        "Agent 可用 `loomind_data` 读取 `connections` 和 `usage`。\n"
        "- [授权上下文](/llms-full.txt) · [结构化上下文](/api/v1/context)\n"
    )


def _script_policy() -> str:
    # Hash the scripts in the bundled templates, never scripts from a response
    # containing business data. Keep the original view's inline chart styling.
    scripts = (
        script for module in (render, project_page, tasks)
        for script in re.findall(r"<script>(.*?)</script>", Path(module.__file__).read_text(encoding="utf-8"), re.S)
    )
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(js.encode()).digest()).decode() + "'"
                      for js in scripts)
    return ("default-src 'none'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
            "form-action 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "script-src " + hashes)


def _ordered(records, order, key):
    rank = {record_id: index for index, record_id in enumerate(order)}
    return sorted(records, key=lambda row: rank.get(row[key], -1))


def _projection(db, snapshot):
    projects = []
    for row in db.list_projects():
        if row.get("extra", {}).get("archived"):
            continue
        row["main"] = bool(row["is_main"])
        row["status"] = legacy_project(row["status_code"]) if row.get("status_code") else row["status"]
        projects.append(row)
    projects = _ordered(projects, snapshot.get("project_order", []), "slug")
    by_slug = {p["slug"]: p for p in projects}
    evidence = snapshot.get("evidence") or {}
    idea_box = evidence.get("ideas") or {}
    ideas = [
        {**idea, "date": idea["updated_at"][:10], "excerpt": idea["summary"],
         "project": by_slug.get(idea["project_slug"], {}).get("name") or
         (snapshot.get("idea_projects", {}).get(idea["slug"], "") if idea["revision"] == 1 else "")}
        for idea in db.list_ideas() if not idea["shelved"]
    ]
    ideas = _ordered(ideas, snapshot.get("idea_order", []), "slug")
    evidence = {**evidence, "ideas": {**idea_box, "items": ideas, "count": len(ideas)}}
    actions = _ordered(
        [{**r, "project": by_slug.get(r["project_slug"], {}).get("name") or r["project_label"]}
         for r in db.list_actions() if r["status"] == "open"],
        snapshot.get("action_order", []), "id",
    )
    decisions = _ordered(
        [{**r, "project": by_slug.get(r["project_slug"], {}).get("name") or r["project_label"]}
         for r in db.list_decisions(status="open")],
        snapshot.get("decision_order", []), "id",
    )
    schedule = db.get_kv("schedule", {}) or {}
    schedule["items"] = [x for x in (schedule.get("items") or []) if x.get("status") != "cancelled"]
    return projects, by_slug, evidence, actions, decisions, schedule


def create_dashboard_router(db, cfg) -> APIRouter:
    router = APIRouter(include_in_schema=False)
    headers = {"Content-Security-Policy": _script_policy(), "Referrer-Policy": "no-referrer"}
    operations = OperationService(db)

    def html(body, status=200, *, live=False, form=False):
        policy = dict(headers)
        if live:
            policy["Content-Security-Policy"] += "; connect-src 'self'"
        if form:
            # With no-referrer, Chromium sends Origin: null on native form POSTs.
            # Keep the origin available for CSRF checks, without sending path/query.
            policy["Referrer-Policy"] = "strict-origin"
        return HTMLResponse(body, status_code=status, headers=policy)

    def _login_target(path):
        return path if path in {tasks.PATH, discovery.PATH} else "/"

    def login_page(message="", status=200, return_to="/"):
        target = _login_target(return_to)
        body = """<h1>登录 Loomind</h1><div class="panel">
<form method="post" action="/dashboard-login">
  <input type="hidden" name="return_to" value="%s">
  <label for="token">用户令牌</label>
  <input class="search" id="token" name="token" type="password" autocomplete="current-password" required>
  <button class="icon" type="submit">登录</button>
</form>%s</div>""" % (target, f'<p role="alert">{render.esc(message)}</p>' if message else "")
        return html(render.shell("", "登录", body), status, form=True)

    @router.get("/dashboard-login")
    def login(return_to: str = "/"):
        return login_page(return_to=return_to)

    @router.post("/dashboard-login")
    def sign_in(request: Request, token: str = Form(max_length=512), return_to: str = Form("/")):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Invalid origin")
        if not user_token_matches(token, cfg.auth):
            return login_page("用户令牌无效。", 401, return_to)
        response = RedirectResponse(_login_target(return_to), status_code=303)
        issue_user_session(request, response, cfg.auth)
        return response

    def _form_token(request: Request, purpose="tasks") -> str:
        # Bind the native form to the signed browser session. The JSON API
        # continues to require its existing CSRF header for cookie writes.
        cookie = request.cookies[cfg.auth.cookie_name]
        return hmac.digest(cfg.auth.user_token.encode(), (f"loomind:{purpose}-form:" + cookie).encode(), "sha256").hex()

    @router.get(tasks.PATH)
    def task_page(request: Request, saved: Literal["create", "update", "complete", "reopen"] | None = None):
        try:
            principal = principal_from_request(request, cfg)
        except HTTPException:
            if request.headers.get("authorization"):
                raise
            return RedirectResponse("/dashboard-login?return_to=/tasks.html", status_code=303)
        if not principal.allows("read", "*"):
            raise HTTPException(403, "Dashboard pages need whole-workspace read access")
        csrf = _form_token(request) if principal.source == "cookie" else ""
        captions = {"create": "已添加待办。", "update": "已保存修改。",
                    "complete": "已标记完成。", "reopen": "已重新打开。"}
        return html(tasks.page(tasks.active_tasks(db.list_actions()), csrf, message=captions.get(saved, "")), form=bool(csrf))

    @router.get("/api/v1/dashboard/tasks-summary")
    def task_summary(request: Request):
        if not principal_from_request(request, cfg).allows("read", "*"):
            raise HTTPException(403, "Dashboard pages need whole-workspace read access")
        return html(tasks.summary(tasks.active_tasks(db.list_actions())))

    @router.post(tasks.PATH)
    def task_form(
        request: Request,
        operation: Literal["create", "update", "complete", "reopen"] = Form(),
        csrf_token: str = Form(max_length=64),
        request_id: str = Form(min_length=1, max_length=128),
        id: str | None = Form(None, max_length=128),
        expected_revision: int | None = Form(None, ge=1),
        title: str = Form("", max_length=500),
        why: str = Form("", max_length=10000),
    ):
        principal = principal_from_request(request, cfg)
        if principal.source != "cookie":
            raise HTTPException(403, "A browser session is required")
        origin = request.headers.get("origin")
        if ((origin and origin != str(request.base_url).rstrip("/"))
                or not hmac.compare_digest(csrf_token.encode(), _form_token(request).encode())):
            raise HTTPException(403, "Invalid form token")
        payload = {"operation": operation, "request_id": request_id}
        if id is not None:
            payload["id"] = id
        if expected_revision is not None:
            payload["expected_revision"] = expected_revision
        if operation in {"create", "update"}:
            payload["data"] = {"title": title, "why": why}
        result = operations.execute("actions", payload, principal, source="web", actor_label=principal.actor_label)
        if result["ok"]:
            return RedirectResponse(f"{tasks.PATH}?saved={operation}", status_code=303)

        status = int(result.get("status", 422))
        if status == 409:
            message = ("待办已被其他人或 Agent 修改。你的输入已保留，请对照当前内容后再保存。"
                       if operation == "update" else "待办状态已变化，请确认当前状态后再操作。")
        elif status == 404:
            message = "该待办已不存在。"
        else:
            message = "未能保存，请检查标题和备注。"
        draft = {"operation": operation, "id": id, "revision": expected_revision, "title": title, "why": why}
        return html(tasks.page(tasks.active_tasks(db.list_actions()), _form_token(request),
                               message=message, error=True, draft=draft), status, form=True)

    def _discovery_page(principal, csrf, *, status=200, **kwargs):
        associations = operations.execute("associations", {"operation": "read"}, principal)["data"]
        return html(discovery.page(associations, csrf=csrf, enabled=cfg.semantic_search.enabled, **kwargs),
                    status, form=bool(csrf))

    @router.get(discovery.PATH)
    def discover_page(request: Request, reviewed: Literal["confirm", "reject"] | None = None):
        try:
            principal = principal_from_request(request, cfg)
        except HTTPException:
            if request.headers.get("authorization"):
                raise
            return RedirectResponse("/dashboard-login?return_to=/discover.html", status_code=303)
        if not principal.allows("read", "*"):
            raise HTTPException(403, "Dashboard pages need whole-workspace read access")
        csrf = _form_token(request, "discovery") if principal.source == "cookie" else ""
        feedback = {"confirm": "关联已确认。", "reject": "关联已驳回。"}.get(reviewed, "")
        return _discovery_page(principal, csrf, feedback=feedback)

    @router.post(discovery.PATH)
    def discover_form(
        request: Request,
        operation: Literal["search", "similar", "confirm", "reject"] = Form(),
        csrf_token: str = Form(max_length=64),
        query: str = Form("", max_length=2000),
        resource: str = Form("", max_length=32),
        record_id: str = Form("", max_length=128),
        expected_revision: int | None = Form(None, ge=1),
        request_id: str = Form("", max_length=128),
        note: str = Form("", max_length=1000),
    ):
        principal = principal_from_request(request, cfg)
        if principal.source != "cookie":
            raise HTTPException(403, "A browser session is required")
        csrf = _form_token(request, "discovery")
        origin = request.headers.get("origin")
        if ((origin and origin != str(request.base_url).rstrip("/"))
                or not hmac.compare_digest(csrf_token.encode(), csrf.encode())):
            raise HTTPException(403, "Invalid form token")
        if operation in {"search", "similar"}:
            data = {"query": query} if operation == "search" else {"source": {"resource": resource, "id": record_id}}
            result = operations.execute("context", {"operation": operation, "data": data}, principal)
            return _discovery_page(principal, csrf, query=query, result=result, status=result.get("status", 200))
        result = operations.execute("associations", {
            "operation": operation, "id": record_id, "expected_revision": expected_revision,
            "request_id": request_id, "data": {"note": note},
        }, principal, source="web")
        if result["ok"]:
            return RedirectResponse(f"{discovery.PATH}?reviewed={operation}", status_code=303)
        feedback = discovery.ERRORS.get(result["reason"], "关联无法审阅，请核对输入和当前状态。")
        return _discovery_page(principal, csrf, status=result.get("status", 422),
                               feedback=feedback, failed_id=record_id, draft_note=note)

    @router.get("/")
    @router.get("/{name}.html")
    @router.get("/projects/{slug}.html")
    @router.get("/ideas/{idea_slug}.html")
    def page(request: Request, name: str = "index", slug: str = "", idea_slug: str = ""):
        principal = None
        private = cfg.dashboard_view == "private"
        if private or name in {"index", "usage", "connections"}:
            try:
                principal = principal_from_request(request, cfg)
            except HTTPException:
                if private:
                    if request.headers.get("authorization"):
                        raise
                    return RedirectResponse("/dashboard-login", status_code=303)
        can_read_live = bool(principal and principal.allows("read", "*"))
        if private and not can_read_live:
            raise HTTPException(403, "Dashboard pages need whole-workspace read access")

        snapshot = db.get_kv(SNAPSHOT)
        if snapshot is None:
            raise HTTPException(503, "Initialize Dashboard content with dashboard-init")
        projects, by_slug, evidence, actions, decisions, schedule = _projection(db, snapshot)
        pc = {**snapshot["projects"], "projects": projects}
        stamp = evidence.get("generated_at") or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
        if slug:
            project = by_slug.get(slug)
            if project is None:
                raise HTTPException(404, "Project not found")
            detail = (snapshot.get("project_details", {}).get("projects") or {}).get(slug, {}).copy()
            if project.get("brief"):
                detail["brief"] = project["brief"]
            if project.get("goal"):
                detail["goal"] = project["goal"]
            if project["revision"] > 1 and project.get("next"):
                detail["next"] = [project["next"]]
            return html(project_page.render_project(
                project, (evidence.get("projects") or {}).get(slug, {}), evidence, detail, decisions, actions,
                render.shell, (snapshot.get("project_types") or {}).get("types", {}),
                children=[p for p in projects if p.get("parent") == slug],
                parent_proj=by_slug.get(project.get("parent")),
            ))
        if idea_slug:
            if not any(idea["slug"] == idea_slug for idea in evidence["ideas"]["items"]):
                raise HTTPException(404, "Idea not found")
            return RedirectResponse("/ideas.html#" + quote(idea_slug, safe=""), status_code=302)
        if name == "evidence":
            return RedirectResponse("/connections.html", status_code=302)
        locale = request.state.locale_context.locale
        usage = usage_snapshot(db, locale) if name == "usage" and can_read_live else {}
        live_plugins = (db.get_connections(locale=locale)["plugins"]
                        if name == "connections" and can_read_live else [])
        live_overview = bool(name == "index" and can_read_live and principal.source == "cookie")
        overview_tasks = tasks.summary(tasks.active_tasks(db.list_actions())) if name == "index" and can_read_live else ""
        if live_overview:
            overview_tasks += tasks.OVERVIEW_REFRESH
        views = {
            "index": lambda: render.page_overview(pc, evidence, schedule, stamp, actions, decisions,
                                                  tasks_summary=overview_tasks),
            "projects": lambda: render.page_projects(pc, evidence, stamp),
            "ideas": lambda: render.page_ideas(evidence, stamp),
            "calendar": lambda: render.page_calendar(pc, schedule, stamp, snapshot.get("courses")),
            "activity": lambda: render.page_activity(
                evidence, stamp, [event for event in db.get_timeline(days=30)["items"]
                                  if event["source"] == "event" and not event["internal"]][:20]),
            "connections": lambda: render.page_connections(
                evidence, pc, snapshot.get("collect_state") or {}, stamp, snapshot.get("sources") or {},
                live_plugins=live_plugins, show_live_link=cfg.module_enabled("connections")),
            "settings": lambda: render.page_settings(pc, schedule, evidence, stamp),
            "finance": lambda: render.page_finance(stamp, snapshot.get("finance") or {}),
            "letters": lambda: render.page_letters(snapshot.get("letters") or [], snapshot.get("replies") or []),
            "usage": lambda: render.page_usage(
                usage.get("snapshot_at") or stamp,
                usage.get("raw") if usage.get("raw") is not None else (snapshot.get("usage") or {}),
                live=usage.get("connection"), show_engine=cfg.module_enabled("usage")),
        }
        if name not in views:
            raise HTTPException(404, "Page not found")
        return html(views[name](), live=live_overview)

    return router
