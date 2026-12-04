"""FastAPI dynamic workspace application with SSR templates, SSE, REST API, and MCP 2.0 Streamable HTTP."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.routing import Route
from starlette.exceptions import HTTPException as StarletteHTTPException

from loomind_bench import __version__
from loomind_bench.web.auth import MCPAuthASGIApp, check_csrf, extract_role_from_request, resolve_token_role
from loomind_bench.config import SiteConfig, load_config
from loomind_bench.core.connections import ConnectionConflict
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.i18n import LocaleContext, request_locale
from loomind_bench.i18n.messages import operation_response, validation_response, present_result, N_
from loomind_bench.core.domain_codes import project_code
from loomind_bench.agent.mcp import build_mcp_http_app, create_mcp_server, get_mcp_runtime_info
from loomind_bench.core.schemas import ClaimRequest, DecisionRequest, IdeaRequest, IngestRequest, LocalePreferenceRequest, PluginRegistration, ProgressRequest, ReleaseRequest
from loomind_bench.core.validator import IDEA_STAGES, StyleValidationError
from loomind_bench.web.render import (
    build_calendar_viewmodel,
    build_nav_context,
    build_usage_viewmodel,
    md_to_html,
    rel_day,
    shorten,
)

BASE_DIR = Path(__file__).resolve().parent


def _safe_next_url(raw: str) -> str:
    val = (raw or "").strip()
    if val.startswith("/") and not val.startswith("//"):
        return val
    return "/now"


def create_app(
    config: Optional[SiteConfig] = None,
    db: Optional[LoomindDB] = None,
) -> FastAPI:
    cfg = config or load_config()
    event_bus = EventBus()
    store = db or LoomindDB(cfg.resolved_db_path(), cfg, event_bus=event_bus)
    if store.event_bus is None:
        store.event_bus = event_bus

    mcp = create_mcp_server(store, cfg)
    mcp_sub_app, mcp_session_manager = build_mcp_http_app(mcp, cfg)
    mcp_info = get_mcp_runtime_info()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        event_bus.set_loop(asyncio.get_running_loop())
        async with mcp_session_manager.run():
            yield
        event_bus.set_loop(None)

    app = FastAPI(title=cfg.site_title, version=__version__, lifespan=lifespan)
    app.state.config = cfg
    app.state.db = store
    app.state.event_bus = event_bus
    app.state.mcp_info = mcp_info

    # CORS for local dev tools & MCP Inspector (credentials disabled to keep cookie auth strictly same-origin)
    cors_origins = [
        o for o in {
            cfg.base_url.rstrip("/"),
            "http://%s:%d" % (cfg.host, cfg.port),
            "http://127.0.0.1:%d" % cfg.port,
            "http://localhost:%d" % cfg.port,
        } if o
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "MCP-Protocol-Version",
            "Mcp-Session-Id",
            "Mcp-Method",
            "Mcp-Name",
            "X-Loomind-Actor",
            "X-Loomind-CSRF",
        ],
        expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    template_dirs: List[str] = []
    extra_tpl = cfg.resolved_extra_templates_dir()
    if extra_tpl is not None and extra_tpl.exists():
        template_dirs.append(str(extra_tpl))
    template_dirs.append(str(BASE_DIR / "templates"))
    templates = Jinja2Templates(directory=template_dirs if len(template_dirs) > 1 else template_dirs[0])
    templates.env.add_extension("jinja2.ext.i18n")

    @app.middleware("http")
    async def locale_middleware(request: Request, call_next):
        path = request.url.path
        api = (path.startswith("/api/") or path in ("/now.json", "/llms.txt")
               or request.headers.get("x-requested-with") == "fetch")
        locale = cfg.agent_locale if path == "/mcp" else request_locale(request, cfg, api=api)
        request.state.locale_context = LocaleContext(locale, cfg.display_time_zone, str(cfg.resolved_extra_locales_dir() or ""))
        response = await call_next(request)
        if not path.startswith(("/static/", "/custom-static/")):
            response.headers.setdefault("Content-Language", locale)
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def request_validation(request: Request, exc: RequestValidationError):
        from fastapi.encoders import jsonable_encoder
        details = [{"code": "validation.invalid", "field": ".".join(str(k) for k in e["loc"]), "params": {}} for e in exc.errors()]
        payload = validation_response(details, request.state.locale_context)
        payload["detail"] = jsonable_encoder(exc.errors(), custom_encoder={ValueError: str})
        return JSONResponse(status_code=422, content=payload)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        ctx = request.state.locale_context
        messages = {401: N_("Authentication required."), 403: N_("You do not have permission for this operation."),
                    404: N_("The requested resource was not found."), 409: N_("The request conflicts with the current state."),
                    422: N_("The request contains invalid values.")}
        message = ctx.t(messages.get(exc.status_code, "The operation failed. Please try again."))
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "errors": [message]}, headers=exc.headers)

    @app.exception_handler(StyleValidationError)
    async def style_validation(request: Request, exc: StyleValidationError):
        return JSONResponse(status_code=422, content=validation_response(exc.error_details, request.state.locale_context))

    def template_context(request: Request):
        return request.state.locale_context.template_context()

    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
    extra_static = cfg.resolved_extra_static_dir()
    if extra_static is not None and extra_static.exists():
        app.mount("/custom-static", StaticFiles(directory=str(extra_static)), name="custom-static")

    # Register exact /mcp route directly to avoid trailing-slash 307 redirects.
    mcp_asgi = MCPAuthASGIApp(mcp_sub_app, cfg)
    app.router.routes.append(
        Route("/mcp", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE", "OPTIONS"])
    )

    def _html_guard(request: Request) -> tuple[Optional[str], Optional[RedirectResponse], Optional[str]]:
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            nxt = quote(request.url.path + (("?" + request.url.query) if request.url.query else ""))
            return None, RedirectResponse(url="/login?next=" + nxt, status_code=302), None
        q_tok = request.query_params.get("k") if src == "query" else None
        return role, None, q_tok

    def _render(
        request: Request,
        template_name: str,
        active: str,
        crumb: str,
        role: str,
        q_tok: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> HTMLResponse:
        ctx: Dict[str, Any] = {
            "request": request,
            "crumb": crumb,
            "nav": build_nav_context(cfg, active, role, request.state.locale_context),
            **template_context(request),
            "config": cfg,
            "mcp_info": mcp_info,
            "can_write": role == "write",
        }
        if extra:
            ctx.update(present_result(extra, request.state.locale_context))
        lc = request.state.locale_context
        if active in ("now", "overview", "projects", "ideas", "calendar", "activity", "usage", "connections", "settings"):
            titles = {"now": "Collaboration", "overview": "Overview", "projects": "Projects", "ideas": "Ideas", "calendar": "Calendar", "activity": "Activity", "usage": "Usage", "connections": "Connections", "settings": "Settings"}
            ctx["crumb"] = lc.t(titles[active])
        if extra and extra.get("p"):
            ctx["crumb"] = lc.t("Project: %(name)s", name=extra["p"]["name"])
        resp = templates.TemplateResponse(request, template_name, ctx)
        if q_tok:
            resp.set_cookie(cfg.auth.cookie_name, q_tok, httponly=True, samesite="lax")
        return resp

    def _api_guard(request: Request, min_role: str = "read") -> str:
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        if min_role == "write" and role != "write":
            raise HTTPException(status_code=403, detail="Write token required")
        check_csrf(request, src)
        return role

    # ── Health & Auth ─────────────────────────────────────────────────────────

    @app.get("/healthz")
    async def healthz() -> Dict[str, Any]:
        ok = store.health_check()
        return {
            "ok": ok,
            "version": __version__,
            "db": "ok" if ok else "error",
            "mcp": mcp_info,
        }

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request, next: str = "/now") -> HTMLResponse:
        role, _ = extract_role_from_request(request, cfg)
        if role is not None:
            return RedirectResponse(url=_safe_next_url(next), status_code=302)
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                **template_context(request),
                "site_title": cfg.site_title,
                "site_subtitle": cfg.site_subtitle,
                "next_url": _safe_next_url(next),
                "error": "",
            },
        )

    @app.post("/login")
    async def login_submit(
        request: Request,
        token: str = Form(""),
        next: str = Form("/now"),
    ):
        role = resolve_token_role(token, cfg)
        if role is None:
            return templates.TemplateResponse(
                request,
                "login.html",
                {
                    **template_context(request),
                    "site_title": cfg.site_title,
                    "site_subtitle": cfg.site_subtitle,
                    "next_url": _safe_next_url(next),
                    "error": request.state.locale_context.t("Invalid token. Check your read or write token."),
                },
                status_code=401,
            )
        resp = RedirectResponse(url=_safe_next_url(next), status_code=303)
        resp.set_cookie(cfg.auth.cookie_name, token.strip(), httponly=True, samesite="lax")
        return resp

    @app.post("/logout")
    async def logout() -> RedirectResponse:
        resp = RedirectResponse(url="/login", status_code=303)
        resp.delete_cookie(cfg.auth.cookie_name)
        return resp

    # ── Dynamic HTML Pages ────────────────────────────────────────────────────

    @app.get("/now", response_class=HTMLResponse)
    async def page_now(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        st = present_result(store.get_status(), request.state.locale_context)
        return _render(
            request,
            "now.html",
            "now",
            "Workspace / Collaboration",
            role or "write",
            q_tok,
            {"status": st, "search_placeholder": request.state.locale_context.t("Filter available projects")},
        )

    @app.get("/now/fragment", response_class=HTMLResponse)
    async def page_now_fragment(request: Request):
        role = _api_guard(request, "read")
        st = present_result(store.get_status(), request.state.locale_context)
        return templates.TemplateResponse(
            request,
            "partials/now_board.html",
            {"request": request, "status": st, "can_write": role == "write", "config": cfg, **template_context(request)},
        )

    @app.get("/", response_class=HTMLResponse)
    async def page_overview(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        st = present_result(store.get_status(), request.state.locale_context)
        all_projs = store.list_projects(include_children=True)
        child_counts: Dict[str, int] = {}
        for p in all_projs:
            if p.get("parent"):
                child_counts[p["parent"]] = child_counts.get(p["parent"], 0) + 1
        top_projs = [p for p in all_projs if not p.get("parent")]
        main_proj = next((p for p in top_projs if p.get("is_main")), None)
        active_projects = []
        for p in top_projs:
            if project_code(p.get("status")) in ("deadline_driven", "active", "wrapping_up") and not p.get("is_main"):
                item = dict(p)
                item["child_count"] = child_counts.get(p["slug"], 0)
                item["short_body"] = shorten(p.get("what") or p.get("doing"), 108)
                item["short_next"] = shorten(p.get("next"), 64)
                active_projects.append(item)

        claims_map = {c["slug"]: c for c in st["claimed"]}
        open_decs = store.list_decisions(status="open")
        ideas = store.list_ideas()
        timeline = store.get_timeline(days=14)["items"]
        recent_feed = [
            {
                "day": it.get("at") or request.state.locale_context.relative_day(it.get("date") or ""),
                "project": (it.get("project_name") or it.get("slug") or it.get("kind") or "").split(" · ")[0],
                "text": shorten(it.get("summary") or "", 56),
            }
            for it in timeline[:6]
        ]
        lc = request.state.locale_context
        brief = lc.t("Current focus: %(name)s", name=main_proj["name"].split(" · ")[0]) if main_proj else lc.t("No primary project selected")
        stats = [
            ("/projects/%s" % main_proj["slug"] if main_proj else "/projects", lc.t("Days remaining"), lc.number(main_proj["days_left"]) if main_proj and main_proj.get("days_left") is not None else "—"),
            ("/now", lc.t("Active claims"), lc.number(len(st["claimed"]))),
            ("/projects", lc.t("Active projects"), lc.number(len(active_projects))),
            ("/ideas", lc.t("Ideas"), lc.number(len(ideas))),
        ]
        return _render(
            request,
            "overview.html",
            "overview",
            "Workspace / Overview",
            role or "write",
            q_tok,
            {
                "brief": brief,
                "stats": stats,
                "main_proj": main_proj,
                "active_projects": active_projects,
                "claims_map": claims_map,
                "open_decisions": open_decs,
                "recent_feed": recent_feed,
                "ideas": ideas,
            },
        )

    @app.get("/projects", response_class=HTMLResponse)
    async def page_projects(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        st = present_result(store.get_status(), request.state.locale_context)
        all_projs = store.list_projects(include_children=True)
        child_counts: Dict[str, int] = {}
        for p in all_projs:
            if p.get("parent"):
                child_counts[p["parent"]] = child_counts.get(p["parent"], 0) + 1
        top_projs = []
        for p in all_projs:
            if not p.get("parent"):
                item = dict(p)
                item["child_count"] = child_counts.get(p["slug"], 0)
                item["short_body"] = shorten(p.get("what") or p.get("doing"), 110)
                item["short_next"] = shorten(p.get("next"), 64)
                top_projs.append(item)
        claims_map = {c["slug"]: c for c in st["claimed"]}
        return _render(
            request,
            "projects.html",
            "projects",
            "Workspace / Projects",
            role or "write",
            q_tok,
            {"projects": top_projs, "claims_map": claims_map, "search_placeholder": request.state.locale_context.t("Search projects")},
        )

    @app.get("/projects/{slug}", response_class=HTMLResponse)
    async def page_project_detail(request: Request, slug: str):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        proj = store.get_project(slug)
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        all_projs = store.list_projects(include_children=True)
        children = [x for x in all_projs if x.get("parent") == slug]
        parent_proj = store.get_project(proj["parent"]) if proj.get("parent") else None
        st = present_result(store.get_status(), request.state.locale_context)
        active_claim = next((c for c in st["claimed"] if c["slug"] == slug), None)
        related_decisions = [d for d in store.list_decisions(status="open") if d["project_slug"] == slug]
        related_actions = store.list_actions(project_slug=slug)
        timeline_items = present_result(store.get_timeline(slug=slug, days=30), request.state.locale_context)["items"]

        ptypes = (store.get_kv("project_types", {}) or {}).get("types") or {}
        tpl = ptypes.get(proj.get("detail_type") or "") or {}
        blocks = proj.get("blocks") or {}
        block_names = tpl.get("blocks") or list(blocks.keys())
        block_cards = []
        for bname in block_names:
            blk = blocks.get(bname)
            if not isinstance(blk, dict):
                continue
            block_cards.append(
                {
                    "name": bname,
                    "kind": blk.get("kind") or "text",
                    "body": blk.get("body") or "",
                    "items": blk.get("items") or [],
                }
            )
        return _render(
            request,
            "project_detail.html",
            "projects",
            "Project / %s" % proj["name"],
            role or "write",
            q_tok,
            {
                "p": proj,
                "children": children,
                "parent_proj": parent_proj,
                "active_claim": active_claim,
                "related_decisions": related_decisions,
                "related_actions": related_actions,
                "timeline_items": timeline_items,
                "type_label": tpl.get("label") or "",
                "block_cards": block_cards,
            },
        )

    @app.get("/ideas", response_class=HTMLResponse)
    async def page_ideas(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        raw_ideas = store.list_ideas()
        ideas = []
        for it in raw_ideas:
            item = dict(it)
            item["short_title"] = shorten(it["title"], 26)
            item["body_html"] = md_to_html(it.get("body") or it.get("summary") or "")
            ideas.append(item)
        present_stages = [s for s in IDEA_STAGES if any(i["stage"] == s for i in ideas)]
        return _render(
            request,
            "ideas.html",
            "ideas",
            "Workspace / Ideas",
            role or "write",
            q_tok,
            {"ideas": ideas, "stages": present_stages, "page_class": "page--lib"},
        )

    @app.get("/calendar", response_class=HTMLResponse)
    async def page_calendar(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        projs = store.list_projects(include_children=True)
        sch = store.get_kv("schedule", {"items": []}) or {}
        cal = build_calendar_viewmodel(projs, sch, request.state.locale_context)
        return _render(request, "calendar.html", "calendar", "Workspace / Calendar", role or "write", q_tok, {"cal": cal})

    @app.get("/activity", response_class=HTMLResponse)
    async def page_activity(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        timeline = present_result(store.get_timeline(days=30), request.state.locale_context)["items"]
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        order: List[str] = []
        for it in timeline:
            d = it.get("date") or request.state.locale_context.t("Unknown")
            if d not in grouped:
                grouped[d] = []
                order.append(d)
            grouped[d].append(it)
        day_groups = [{"date": d, "label": request.state.locale_context.relative_day(d), "items": grouped[d]} for d in order]
        return _render(request, "activity.html", "activity", "Workspace / Activity", role or "write", q_tok, {"day_groups": day_groups})

    @app.get("/usage", response_class=HTMLResponse)
    async def page_usage(request: Request):
        if not cfg.module_enabled("usage"):
            raise HTTPException(status_code=404, detail="Module 'usage' is disabled")
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        pdata = store.get_plugin_data(cfg.usage_plugin_id)
        usage_vm = build_usage_viewmodel(pdata["payload"] if pdata else {}, request.state.locale_context)
        return _render(request, "usage.html", "usage", "Workspace / Usage", role or "write", q_tok, {"usage_vm": usage_vm})

    def _register_custom_page(page_cfg) -> None:
        @app.get(page_cfg.route, response_class=HTMLResponse)
        async def _custom_page(request: Request):
            if not cfg.modules.get(page_cfg.id, True):
                raise HTTPException(status_code=404, detail="Module '%s' is disabled" % page_cfg.id)
            role, redir, q_tok = _html_guard(request)
            if redir:
                return redir
            kv_data = store.get_kv(page_cfg.kv_key, {}) if page_cfg.kv_key else {}
            return _render(
                request,
                page_cfg.template,
                page_cfg.id,
                request.state.locale_context.t("Workspace: %(name)s", name=page_cfg.label),
                role or "write",
                q_tok,
                {
                    "data": kv_data,
                    "md_to_html": md_to_html,
                    "page_class": page_cfg.page_class or "page--wide",
                },
            )

    for cp in cfg.custom_pages:
        _register_custom_page(cp)

    @app.get("/connections", response_class=HTMLResponse)
    async def page_connections(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        connections = store.get_connections(locale=request.state.locale_context.locale)
        return _render(
            request,
            "connections.html",
            "connections",
            "System / Connections",
            role or "write",
            q_tok,
            connections,
        )

    @app.get("/settings", response_class=HTMLResponse)
    async def page_settings(request: Request):
        role, redir, q_tok = _html_guard(request)
        if redir:
            return redir
        return _render(request, "settings.html", "settings", "System / Settings", role or "write", q_tok)

    @app.post("/api/v1/preferences/locale")
    async def save_locale_preference(request: Request, body: LocalePreferenceRequest):
        # This visitor preference does not mutate shared workspace content or site configuration.
        _api_guard(request, "read")
        response = JSONResponse({"ok": True, "locale": body.locale})
        response.headers["Content-Language"] = body.locale
        response.set_cookie("loomind_locale", body.locale, max_age=31536000, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https")
        return response

    # ── Machine / JSON / SSE / Ingest Endpoints ───────────────────────────────

    @app.get("/now.json")
    async def get_now_json(request: Request) -> Dict[str, Any]:
        _api_guard(request, "read")
        return present_result(store.get_status(), request.state.locale_context)

    @app.get("/llms.txt", response_class=PlainTextResponse)
    async def get_llms_txt(request: Request) -> PlainTextResponse:
        _api_guard(request, "read")
        return PlainTextResponse(store.render_llms_txt(locale=request.state.locale_context.locale), media_type="text/plain; charset=utf-8")

    @app.get("/api/v1/status")
    async def api_status(request: Request) -> Dict[str, Any]:
        _api_guard(request, "read")
        return present_result(store.get_status(), request.state.locale_context)

    @app.get("/api/v1/timeline")
    async def api_timeline(request: Request, slug: str = "", days: int = 7) -> Dict[str, Any]:
        _api_guard(request, "read")
        return present_result(store.get_timeline(slug=slug, days=days), request.state.locale_context)

    @app.get("/api/v1/stream")
    async def api_stream(request: Request):
        _api_guard(request, "read")
        q = event_bus.subscribe()

        async def event_generator():
            try:
                yield "event: connected\ndata: {}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield "event: update\ndata: %s\n\n" % msg
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                event_bus.unsubscribe(q)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/v1/claim")
    async def api_claim(request: Request, body: ClaimRequest):
        _api_guard(request, "write")
        res = store.claim(slug=body.slug, note=body.note, by=body.by, ttl_min=body.ttl_min)
        if not res.get("ok"):
            code = 404 if res.get("reason") == "not_found" else 409
            return JSONResponse(status_code=code, content=operation_response(res, request.state.locale_context))
        return operation_response(res, request.state.locale_context)

    @app.post("/api/v1/release")
    async def api_release(request: Request, body: ReleaseRequest):
        _api_guard(request, "write")
        res = store.release(slug=body.slug, by=body.by, force=body.force)
        if not res.get("ok"):
            return JSONResponse(status_code=409, content=operation_response(res, request.state.locale_context))
        return operation_response(res, request.state.locale_context)

    @app.post("/api/v1/progress")
    async def api_progress(request: Request, body: ProgressRequest):
        _api_guard(request, "write")
        try:
            res = store.record_progress(
                slug=body.slug,
                text=body.text,
                next_step=body.next,
                by=body.by,
                release=body.release,
            )
        except StyleValidationError as exc:
            return JSONResponse(
                status_code=422,
                content=validation_response(exc.error_details, request.state.locale_context),
            )
        if not res.get("ok"):
            return JSONResponse(status_code=404, content=operation_response(res, request.state.locale_context))
        return operation_response(res, request.state.locale_context)

    @app.post("/api/v1/ideas")
    async def api_ideas(request: Request, body: IdeaRequest):
        _api_guard(request, "write")
        try:
            return store.upsert_idea(
                title=body.title,
                type=body.type,
                stage=body.stage,
                stage_code=body.stage_code,
                body=body.body,
                project=body.project,
                summary=body.summary,
                by=body.by,
            )
        except StyleValidationError as exc:
            return JSONResponse(
                status_code=422,
                content=validation_response(exc.error_details, request.state.locale_context),
            )

    @app.post("/api/v1/decisions")
    async def api_decisions(request: Request, body: DecisionRequest):
        _api_guard(request, "write")
        try:
            return store.create_decision(
                question=body.question,
                options=body.options,
                project=body.project,
                evidence=body.evidence,
                impact=body.impact,
                blocking=body.blocking,
                by=body.by,
            )
        except StyleValidationError as exc:
            return JSONResponse(
                status_code=422,
                content=validation_response(exc.error_details, request.state.locale_context),
            )

    @app.post("/api/v1/ingest/{plugin_id}")
    async def api_ingest(request: Request, plugin_id: str, body: IngestRequest):
        _api_guard(request, "write")
        try:
            return store.ingest_plugin(plugin_id=plugin_id, **body.model_dump(mode="json"))
        except ConnectionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/plugins/{plugin_id}/register")
    async def api_register_plugin(request: Request, plugin_id: str, body: PluginRegistration):
        _api_guard(request, "write")
        try:
            return store.register_plugin(plugin_id, body.model_dump(mode="json"))
        except ConnectionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/v1/connections")
    async def api_connections(request: Request):
        _api_guard(request, "read")
        return store.get_connections(locale=request.state.locale_context.locale)

    @app.get("/api/v1/plugins/{plugin_id}/reports")
    async def api_plugin_reports(request: Request, plugin_id: str, limit: int = Query(20, ge=1, le=100)):
        _api_guard(request, "read")
        try:
            return store.plugin_report_history(plugin_id, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


    # ── Read APIs the React client needs ─────────────────────────────────────

    @app.get("/api/v1/projects")
    async def api_projects(request: Request):
        _api_guard(request, "read")
        return {"projects": store.list_projects()}

    @app.get("/api/v1/projects/{slug}")
    async def api_project_detail(request: Request, slug: str):
        _api_guard(request, "read")
        proj = store.get_project(slug)
        if not proj:
            raise HTTPException(status_code=404, detail="project not found")
        return {
            "project": proj,
            "timeline": store.get_timeline(slug=slug, days=30),
            "actions": store.list_actions(slug),
            "decisions": store.list_decisions(slug),
        }

    @app.get("/api/v1/ideas")
    async def api_ideas(request: Request):
        _api_guard(request, "read")
        return {"ideas": store.list_ideas()}

    @app.get("/api/v1/calendar")
    async def api_calendar(request: Request):
        _api_guard(request, "read")
        schedules = store.get_kv("schedule", {})
        projects = store.list_projects()
        try:
            from loomind_bench.web.render import build_calendar_viewmodel
            vm = build_calendar_viewmodel(projects, schedules)
            return {"months": vm.get("months") or []}
        except Exception:
            return {"months": []}

    @app.get("/api/v1/usage")
    async def api_usage(request: Request):
        _api_guard(request, "read")
        row = store.get_plugin_data(cfg.usage_plugin_id)
        return row["payload"] if row else {}

    @app.get("/api/v1/pages")
    async def api_custom_pages(request: Request):
        """List custom pages so the SPA can register routes at startup."""
        _api_guard(request, "read")
        locale = getattr(getattr(request.state, "locale_context", None), "locale", "")
        out = []
        for cp in cfg.custom_pages:
            if not cfg.modules.get(cp.id, True):
                continue
            label = cp.label_for(locale) if hasattr(cp, "label_for") else str(cp.label)
            out.append({"id": cp.id, "label": label, "route": cp.route})
        return {"pages": out}

    @app.get("/api/v1/pages/{page_id}")
    async def api_custom_page(request: Request, page_id: str):
        _api_guard(request, "read")
        page_cfg = next((cp for cp in cfg.custom_pages if cp.id == page_id), None)
        if not page_cfg:
            raise HTTPException(status_code=404, detail="page not found")
        locale = getattr(getattr(request.state, "locale_context", None), "locale", "")
        label = page_cfg.label_for(locale) if hasattr(page_cfg, "label_for") else str(page_cfg.label)
        return {
            "id": page_cfg.id,
            "label": label,
            "route": page_cfg.route,
            "data": store.get_kv(page_cfg.kv_key, {}) if page_cfg.kv_key else {},
        }


    # ── React SPA (opt-in via site.json: "ui_mode": "react") ─────────────────
    if getattr(cfg, "ui_mode", "jinja") == "react":
        webdist = BASE_DIR.parent / "webdist"  # 构建产物在包根下
        if (webdist / "index.html").exists():
            app.mount("/assets", StaticFiles(directory=str(webdist / "assets")), name="spa-assets")

            @app.middleware("http")
            async def spa_shell(request: Request, call_next):
                path = request.url.path
                # Machine and asset routes keep their own handling.
                if (
                    path.startswith(("/api/", "/mcp", "/static/", "/custom-static/", "/assets/"))
                    or path in ("/healthz", "/now.json", "/llms.txt")
                ):
                    return await call_next(request)
                return HTMLResponse((webdist / "index.html").read_text(encoding="utf-8"))
        else:
            import logging
            logging.getLogger(__name__).warning(
                "ui_mode is 'react' but loomind_bench/webdist/index.html is missing. "
                "Run `cd web && npm ci && npm run build`, or set ui_mode back to 'jinja'."
            )

    return app
