"""FastAPI workspace application with a React shell, SSE, REST API, and HTTP MCP."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from loomind_bench import __version__
from loomind_bench.web.auth import (MCPAuthASGIApp, check_csrf, collector_principal_from_request,
                                    extract_role_from_request, principal_from_request)
from loomind_bench.web.data_api import create_data_router
from loomind_bench.web.context_api import create_context_router
from loomind_bench.web.r5_api import create_r5_router
from loomind_bench.core.r5_store import R5Store
from loomind_bench.web.r6_api import create_r6_router
from loomind_bench.web.r8_ideas import create_r8_ideas_router
from loomind_bench.web.r8_covers import create_r8_covers_router
from loomind_bench.core.r6_collab import R6Service
from loomind_bench.web.builder_api import create_builder_router
from loomind_bench.core.builder import BuilderService
from loomind_bench.web.user_session import RENEWAL_WINDOW, issue_user_session, resolve_user_token, session_expiry, session_user, user_token_matches
from loomind_bench.config import SiteConfig, load_config
from loomind_bench.core.connections import ConnectionConflict
from loomind_bench.core import page_files
from loomind_bench.core.page_store import PageStore, PageError
from loomind_bench.core.page_runtime import definitions, business_data, has_business_view, public_definition, SYSTEM_PAGES
from loomind_bench.core.layout import LayoutError
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.semantic.updates import background_updates
from loomind_bench.i18n import LocaleContext, request_locale
from loomind_bench.i18n.messages import validation_response, present_result, N_
from loomind_bench.agent.mcp import build_mcp_http_app, create_mcp_server, get_mcp_runtime_info
from loomind_bench.oauth import create_oauth_adapter
from loomind_bench.core.schemas import ClaimRequest, DecisionRequest, IdeaRequest, IngestRequest, LocalePreferenceRequest, PluginRegistration, ProgressRequest, ReleaseRequest, LoginRequest
from loomind_bench.core.validator import StyleValidationError
from loomind_bench.web.private_assets import register_private_asset_routes

BASE_DIR = Path(__file__).resolve().parent


def _spa_csp(webdist: Path) -> str:
    """Build a strict CSP for the SPA shell, hashing any inline boot scripts."""
    index_path = webdist / "index.html"
    hashes: list[str] = []
    if index_path.is_file():
        html = index_path.read_text(encoding="utf-8")
        for js in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I):
            if js.strip():
                digest = base64.b64encode(hashlib.sha256(js.encode("utf-8")).digest()).decode("ascii")
                hashes.append(f"'sha256-{digest}'")
    script_src = "'self'" + (" " + " ".join(hashes) if hashes else "")
    return (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; "
        f"connect-src 'self'; script-src {script_src}"
    )


def create_app(
    config: Optional[SiteConfig] = None,
    db: Optional[LoomindDB] = None,
    provider_registry: Any = None,
) -> FastAPI:
    cfg = config or load_config()
    if cfg.auth.enabled and cfg.auth.user_token and cfg.auth.user_token in (cfg.auth.read_token, cfg.auth.write_token):
        raise ValueError("auth.user_token must be different from the AI read and write tokens")
    if cfg.auth.enabled:
        from loomind_bench.core.connections import validate_plugin_id
        collector_values = []
        for plugin_id, token in cfg.auth.collector_tokens.items():
            validate_plugin_id(plugin_id)
            if not token:
                raise ValueError("collector token for %s must not be empty" % plugin_id)
            if token in {cfg.auth.user_token, cfg.auth.read_token, cfg.auth.write_token}:
                raise ValueError("collector tokens must be separate from workspace and AI tokens")
            collector_values.append(token)
        if len(collector_values) != len(set(collector_values)):
            raise ValueError("collector tokens must be unique per plugin")
    page_dir = Path(cfg.config_file).parent / "pages" if cfg.config_file else Path("instance/pages")
    event_bus = (db.event_bus if db is not None else None) or EventBus()
    store = db or LoomindDB(cfg.resolved_db_path(), cfg, event_bus=event_bus)
    if store.event_bus is None:
        store.event_bus = event_bus

    r5 = R5Store(store, page_dir.parent)
    r6 = R6Service(store, page_dir.parent, r5_store=r5)
    pages = PageStore(store, page_dir)
    builder = BuilderService(store, pages, provider_registry=provider_registry)
    spa_csp = _spa_csp(BASE_DIR.parent / "webdist")
    mcp = create_mcp_server(store, cfg, builder=builder, provider_registry=builder.provider_registry, r5_store=r5, r6_store=r6)
    mcp_sub_app, mcp_session_manager = build_mcp_http_app(mcp, cfg)
    mcp_info = get_mcp_runtime_info()
    oauth_adapter = create_oauth_adapter(cfg) if cfg.oauth.enabled else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Never expose a partially published app if its journal cannot be recovered.
        builder.recover_unpublished()
        event_bus.set_loop(asyncio.get_running_loop())
        # 上一次进程可能死在三个文件写到一半的时候。残留的 .txn 意味着页面
        # 配置可能不一致，先回滚到上一份有效配置再对外服务。
        try:
            from loomind_bench.core import page_txn
            for info in page_txn.recover_all(page_dir):
                logging.getLogger(__name__).warning(
                    "recovered unfinished page commit: %s -> %s",
                    info.get("page"), info.get("restored"),
                )
        except Exception as exc:  # 恢复失败不能挡住启动
            logging.getLogger(__name__).error("page recovery failed: %s", exc)
        try:
            with background_updates(store):
                async with mcp_session_manager.run():
                    yield
        finally:
            event_bus.set_loop(None)

    app = FastAPI(title=cfg.site_title, version=__version__, lifespan=lifespan)
    app.state.config = cfg
    app.state.db = store
    app.state.event_bus = event_bus
    app.state.r5 = r5
    app.state.r6 = r6
    app.state.mcp_info = mcp_info
    app.state.oauth = oauth_adapter
    app.include_router(create_data_router(store, cfg, pages, provider_registry=builder.provider_registry))
    app.include_router(create_context_router(store, pages, cfg))
    app.include_router(create_r5_router(cfg, r5, r6=r6))
    app.include_router(create_r6_router(cfg, r6, builder, mcp=mcp))
    app.include_router(create_r8_covers_router(cfg, store))
    app.include_router(create_r8_ideas_router(store, cfg))
    app.include_router(create_builder_router(cfg, builder))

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
            "X-Loomind-Instance",
            "X-Loomind-CSRF",
        ],
        expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"],
    )


    @app.middleware("http")
    async def locale_middleware(request: Request, call_next):
        path = request.url.path
        api = (path.startswith("/api/") or path in ("/now.json", "/llms.txt", "/llms-full.txt")
               or request.headers.get("x-requested-with") == "fetch")
        locale = cfg.agent_locale if path == "/mcp" else request_locale(request, cfg, api=api)
        request.state.locale_context = LocaleContext(locale, cfg.display_time_zone, str(cfg.resolved_extra_locales_dir() or ""))
        response = await call_next(request)
        if not path.startswith("/assets/"):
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

    def _current_role(request: Request) -> Optional[str]:
        role, _source = extract_role_from_request(request, cfg)
        return role

    def _api_guard(request: Request, min_role: str = "read") -> str:
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        if min_role == "write" and role != "write":
            raise HTTPException(status_code=403, detail="Write token required")
        principal = principal_from_request(request, cfg)
        if "*" not in principal.resource_grants:
            raise HTTPException(status_code=403, detail="Use the scoped data and context APIs for this credential")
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

    @app.post("/api/v1/login")
    async def api_login(request: Request, body: LoginRequest):
        """Exchange a user token for a signed browser session."""
        if not cfg.auth.enabled:
            return JSONResponse({"ok": True, "role": "write"}, headers={"Cache-Control": "no-store"})
        if not cfg.auth.user_token and not cfg.auth.users:
            raise HTTPException(status_code=503, detail="请先配置浏览器用户令牌 auth.user_token 或 auth.users")
        user_id = resolve_user_token(body.token, cfg.auth)
        if user_id is None:
            raise HTTPException(status_code=401, detail="用户令牌无效")
        credential = cfg.auth.users.get(user_id)
        role = "write" if user_id == "workspace" or (credential and credential.role == "write") else "read"
        resp = JSONResponse({"ok": True, "role": role, "user_id": user_id}, headers={"Cache-Control": "no-store"})
        issue_user_session(request, resp, cfg.auth, user_id)
        return resp

    @app.get("/api/v1/session")
    async def api_session(request: Request):
        """Tell the SPA whether the current visitor may write."""
        principal = None
        role = None
        try:
            principal = principal_from_request(request, cfg)
            role = "write" if "write" in principal.permissions else "read"
        except HTTPException:
            principal = None
        if not cfg.auth.enabled:
            role = "write"
        can_write = role == "write"
        return {"authenticated": principal is not None,
                "role": role or ("write" if not cfg.auth.enabled else "read"),
                "auth_enabled": cfg.auth.enabled,
                "principal_id": principal.principal_id if principal else "",
                "principal_kind": principal.kind if principal else "anonymous",
                "actor_label": principal.actor_label if principal else "",
                "can_read_annotations": bool(principal and principal.allows("read", "annotations")),
                "can_write_annotations": bool(can_write and principal and
                                              principal.allows("write", "annotations")),
                "site_title": cfg.site_title,
                "site_subtitle": cfg.site_subtitle}

    @app.post("/api/v1/logout")
    async def api_logout(request: Request):
        check_csrf(request, "cookie")
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(cfg.auth.cookie_name)
        return resp

    # ── Dynamic HTML Pages ────────────────────────────────────────────────────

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

    def _r5_visible_filter(request: Request):
        principal = principal_from_request(request, cfg)
        return lambda project: r5.can(principal, str(project.get("slug") or ""), "read", project)

    def _r5_visible_slugs(request: Request):
        flt = _r5_visible_filter(request)
        return {p["slug"] for p in store.list_projects(include_children=True) if flt(p)}

    @app.get("/api/v1/status")
    async def api_status(request: Request) -> Dict[str, Any]:
        _api_guard(request, "read")
        status_data = store.get_status()
        visible = _r5_visible_slugs(request)
        if len(visible) < len(store.list_projects(include_children=True)):
            status_data = dict(status_data)
            if status_data.get("focus") and status_data["focus"].get("slug") not in visible:
                status_data["focus"] = None
            for key in ("available", "claimed"):
                status_data[key] = [item for item in (status_data.get(key) or []) if item.get("slug") in visible]
            status_data["blocked"] = [d for d in (status_data.get("blocked") or [])
                                      if not d.get("project") or d.get("project") in visible]
            status_data["recent"] = [item for item in (status_data.get("recent") or [])
                                     if not item.get("slug") or item.get("slug") in visible]
        return present_result(status_data, request.state.locale_context)

    @app.get("/api/v1/timeline")
    async def api_timeline(request: Request, slug: str = "", days: int = 7) -> Dict[str, Any]:
        _api_guard(request, "read")
        timeline = store.get_timeline(slug=slug, days=days)
        visible = _r5_visible_slugs(request)
        if len(visible) < len(store.list_projects(include_children=True)):
            timeline = dict(timeline)
            timeline["items"] = [item for item in (timeline.get("items") or [])
                                 if not item.get("slug") or item.get("slug") in visible]
        return present_result(timeline, request.state.locale_context)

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
        principal = principal_from_request(request, cfg)
        from loomind_bench.core.legacy_operations import execute_compat
        res = execute_compat(store, principal, "claims", "claim", slug=body.slug,
                             data={"note": body.note, "ttl_min": body.ttl_min or cfg.claim_ttl_minutes},
                             source="http", actor_label=body.by)
        status = int(res.pop("status", 200))
        return JSONResponse(status_code=status, content=res)

    @app.post("/api/v1/release")
    async def api_release(request: Request, body: ReleaseRequest):
        _api_guard(request, "write")
        principal = principal_from_request(request, cfg)
        if body.force and "admin" not in principal.permissions:
            raise HTTPException(status_code=403, detail="Administrator permission required")
        from loomind_bench.core.legacy_operations import execute_compat
        res = execute_compat(store, principal, "claims",
                             "override_release" if body.force else "release",
                             slug=body.slug, source="http", actor_label=body.by)
        status = int(res.pop("status", 200))
        return JSONResponse(status_code=status, content=res)

    @app.post("/api/v1/progress")
    async def api_progress(request: Request, body: ProgressRequest):
        _api_guard(request, "write")
        principal = principal_from_request(request, cfg)
        if principal.kind == "agent":
            if body.release:
                return JSONResponse(status_code=422, content={
                    "ok": False, "reason": "invalid_operation",
                    "message": "Release the claim through /api/v1/release as a separate operation.",
                })
            from loomind_bench.core.operations import OperationService

            result = OperationService(store).execute("projects", {
                "operation": "progress", "slug": body.slug, "text": body.text,
                "next_step": body.next, "expected_revision": body.expected_revision,
                "request_id": body.request_id,
            }, principal, source="http", actor_label=body.by)
            status = int(result.pop("status", 200))
            return JSONResponse(status_code=status, content=result)
        from loomind_bench.core.legacy_operations import execute_progress_compat
        res = execute_progress_compat(store, principal, body.slug, body.text,
                                      next_step=body.next, release=body.release,
                                      source="http", actor_label=body.by)
        status = int(res.pop("status", 200))
        return JSONResponse(status_code=status, content=res)

    @app.post("/api/v1/ideas")
    async def api_ideas(request: Request, body: IdeaRequest):
        _api_guard(request, "write")
        from loomind_bench.core.db import _slugify
        from loomind_bench.core.legacy_operations import execute_compat
        from loomind_bench.core.operations import OperationService
        principal = principal_from_request(request, cfg)
        slug = _slugify(body.title, "idea")
        with store._connect() as conn:
            existing = conn.execute("SELECT 1 FROM ideas WHERE slug=?", (slug,)).fetchone()
        data = {"title": body.title}
        for key, value in (("type", body.type), ("stage", body.stage),
                           ("stage_code", body.stage_code), ("body", body.body),
                           ("project_slug", body.project), ("summary", body.summary)):
            if value not in (None, ""):
                data[key] = value
        if existing:
            res = execute_compat(store, principal, "ideas", "update", id=slug, data=data,
                                 source="http", actor_label=body.by)
        else:
            res = OperationService(store).execute("ideas", {
                "operation": "create", "request_id": str(uuid.uuid4()), "data": data,
            }, principal, source="http", actor_label=body.by)
        status = int(res.pop("status", 200))
        return JSONResponse(status_code=status, content=res)

    @app.post("/api/v1/decisions")
    async def api_decisions(request: Request, body: DecisionRequest):
        _api_guard(request, "write")
        from loomind_bench.core.operations import OperationService
        principal = principal_from_request(request, cfg)
        res = OperationService(store).execute("decisions", {
            "operation": "create", "request_id": str(uuid.uuid4()),
            "data": {"question": body.question, "options": body.options,
                     "project_slug": body.project, "evidence": body.evidence,
                     "impact": body.impact, "blocking": body.blocking},
        }, principal, source="http", actor_label=body.by)
        status = int(res.pop("status", 200))
        return JSONResponse(status_code=status, content=res)

    @app.post("/api/v1/ingest/{plugin_id}")
    async def api_ingest(request: Request, plugin_id: str, body: IngestRequest):
        principal = collector_principal_from_request(request, cfg, plugin_id)
        if principal.kind == "collector":
            if not principal.allows("collector.report", "collector_snapshots:" + plugin_id):
                raise HTTPException(status_code=403, detail="Collector is not authorized for this plugin")
        else:
            _api_guard(request, "write")
        try:
            return store.ingest_plugin(plugin_id=plugin_id, principal_id=principal.principal_id,
                                       **body.model_dump(mode="json"))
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
        principal = principal_from_request(request, cfg)
        return {"projects": [p for p in store.list_projects() if r5.can(principal, p.get("slug", ""), "read", p)]}

    @app.get("/api/v1/projects/{slug}")
    async def api_project_detail(request: Request, slug: str):
        role = _api_guard(request, "read")
        principal = principal_from_request(request, cfg)
        proj = store.get_project(slug)
        if not proj:
            raise HTTPException(status_code=404, detail="project not found")
        if not r5.can(principal, slug, "read", proj):
            raise HTTPException(status_code=403, detail="没有查看该项目的权限")
        all_projs = store.list_projects(include_children=True)
        parent_slug = proj.get("parent") or ""
        parent_proj = (
            next((p for p in all_projs if p.get("slug") == parent_slug), None)
            if parent_slug
            else None
        )
        children = [p for p in all_projs if p.get("parent") == slug]
        status_data = store.get_status()
        active_claim = next(
            (c for c in (status_data.get("claimed") or []) if c.get("slug") == slug),
            None,
        )
        return {
            "project": proj,
            "parent": (
                {"slug": parent_proj["slug"], "name": parent_proj["name"]}
                if parent_proj
                else None
            ),
            "children": children,
            "active_claim": active_claim,
            "can_write": role == "write",
            "timeline": store.get_timeline(slug=slug, days=30)['items'],
            "actions": store.list_actions(slug),
            "decisions": store.list_decisions(project_slug=slug),
        }

    @app.get("/api/v1/ideas")
    async def api_ideas(request: Request):
        _api_guard(request, "read")
        return {"ideas": store.list_ideas()}

    @app.get("/api/v1/calendar")
    async def api_calendar(request: Request):
        _api_guard(request, "read")
        principal = principal_from_request(request, cfg)
        schedules = store.get_kv("schedule", {})
        projects = [p for p in store.list_projects() if r5.can(principal, p.get("slug", ""), "read", p)]
        try:
            from loomind_bench.web.viewmodels import build_calendar_viewmodel
            vm = build_calendar_viewmodel(projects, schedules)
            return {"months": vm.get("months") or []}
        except Exception:
            return {"months": []}

    @app.get("/api/v1/usage")
    async def api_usage(request: Request):
        _api_guard(request, "read")
        row = store.get_plugin_data(cfg.usage_plugin_id)
        return row["payload"] if row else {}

    from loomind_bench.core.page_txn import TxnError
    from loomind_bench.core.component_registry import RegistryError

    @app.exception_handler(TxnError)
    async def config_transaction_error(request: Request, exc: TxnError):
        return JSONResponse(exc.as_dict(), status_code={'conflict': 409, 'not_found': 404}.get(exc.reason, 422))

    @app.exception_handler(RegistryError)
    async def component_registry_error(request: Request, exc: RegistryError):
        return JSONResponse(exc.as_dict(), status_code=422)

    @app.exception_handler(PageError)
    async def page_error(request: Request, exc: PageError):
        status = {'not_found': 404, 'conflict': 409, 'read_only': 403}.get(exc.reason, 422)
        return JSONResponse(status_code=status, content=dict(exc.as_dict(), detail=exc.message))

    @app.exception_handler(LayoutError)
    async def layout_error(request: Request, exc: LayoutError):
        return JSONResponse(status_code=422, content=dict(detail=str(exc), errors=exc.errors))

    @app.get('/api/v1/theme')
    async def api_theme(request: Request):
        _api_guard(request, 'read')
        from loomind_bench.page_system.theme_store import read_appearance
        try:
            return read_appearance(page_dir.parent/'theme.json')
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.put('/api/v1/theme')
    async def api_save_theme(request: Request):
        _api_guard(request, 'write')
        from loomind_bench.page_system.theme_store import save_appearance
        import jsonschema
        try:
            return save_appearance(page_dir.parent/'theme.json', await request.json())
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, OSError, jsonschema.ValidationError) as exc:
            raise HTTPException(status_code=422, detail=getattr(exc, 'message', str(exc))) from exc

    @app.get('/api/v1/pages')
    async def api_custom_pages(request: Request, response: Response):
        _api_guard(request, 'read')
        expires = session_expiry(request, cfg.auth) if cfg.auth.enabled else None
        if expires is not None and expires - time.time() < RENEWAL_WINDOW:
            issue_user_session(request, response, cfg.auth)
            response.headers["Cache-Control"] = "no-store"
        locale = request.state.locale_context.locale
        out = []
        for rec in definitions(page_dir):
            if not rec['hidden'] and cfg.modules.get(rec['id'], True):
                out.append(dict(id=rec['id'], label=page_files.label_for(rec, locale), route=rec['route'], kind='dashboard' if rec['components'] or rec.get('schema') else 'legacy'))
        seen = {p['id'] for p in out}
        routes = {p['route'] for p in out}
        for cp in cfg.custom_pages:
            if cp.id not in seen and cp.route not in routes and cfg.modules.get(cp.id, True):
                out.append(dict(id=cp.id, label=cp.label_for(locale), route=cp.route, kind='legacy'))
        out.extend(p for p in SYSTEM_PAGES if cfg.module_enabled(p['id']))
        for item in out:
            if item['id'] in ('ideas', 'calendar') and os.getenv("R8_DISABLE_" + item['id'].upper()) == "1":
                item["legacy_view"] = True
        return {'pages': out}

    @app.get('/api/v1/pages/{page_id}')
    async def api_custom_page(request: Request, page_id: str):
        _api_guard(request, 'read')
        if not cfg.modules.get(page_id, True):
            raise HTTPException(status_code=404, detail='page disabled')
        locale = request.state.locale_context.locale
        from loomind_bench.core import page_editor, page_txn
        if not page_files.ID_RE.fullmatch(page_id):
            raise HTTPException(status_code=404, detail='无效页面 ID')
        with page_txn.page_lock(page_dir, page_id):
            rec = next((r for r in definitions(page_dir) if r['id'] == page_id), None)
            if rec:
                definition = public_definition(rec, locale)
                if has_business_view(page_id) or rec['components'] or rec.get('schema'):
                    # View identity is registered by page id. Definition overrides
                    # may change presentation but cannot change the source or make
                    # a read-only projection writable.
                    if has_business_view(page_id):
                        computed = business_data(page_id, store, cfg, request.state.locale_context,
                                                 project_filter=_r5_visible_filter(request),
                                                 principal=principal_from_request(request, cfg))
                        payload = dict(data=computed, revision=0)
                        writable = False
                    else:
                        payload = pages.read_data(page_id)
                        writable = True
                    managed = (page_dir / page_id / "app.json").is_file()
                    layout = pages.read_layout(page_id)
                    return dict(
                        definition=definition,
                        **{k: definition[k] for k in ('id', 'label', 'route')},
                        data=payload['data'],
                        revision=payload['revision'],
                        bindings=definition.get('bindings') or {},
                        layout=layout['layout'],
                        layout_revision=layout['revision'],
                        config_revision=page_editor.revision(page_dir, page_id),
                        project_gallery=(page_id == "projects" and layout.get("source") == "builtin"
                                         and os.getenv("R8_DISABLE_PROJECTS") != "1"
                                         and not any((page_dir / page_id / name).exists()
                                                     for name in ("page.json", "binding.json", "layout.json", "app.json"))),
                        layout_source=layout.get('source'),
                        layout_based_on=layout.get('basedOn'),
                        capabilities=dict(writeData=writable and not managed, saveLayout=not managed),
                    )
                return dict(definition, data=rec['data'], source='file')
        cp = next((p for p in cfg.custom_pages if p.id == page_id), None)
        if cp:
            return dict(id=cp.id, label=cp.label_for(locale), route=cp.route, data=store.get_kv(cp.kv_key, {}) if cp.kv_key else {})
        raise HTTPException(status_code=404, detail='page not found')

    @app.get('/api/v1/pages/{page_id}/data')
    async def api_page_data(request: Request, page_id: str):
        payload = await api_custom_page(request, page_id)
        return dict(data=payload['data'], revision=payload.get('revision', 0), schema=payload.get('definition', {}).get('schema', {}))

    @app.put('/api/v1/pages/{page_id}/data')
    async def api_write_page_data(request: Request, page_id: str):
        _api_guard(request, 'write')
        body = await request.json()
        if not isinstance(body, dict) or 'data' not in body:
            raise HTTPException(status_code=422, detail='data and revision required')
        result = pages.write_data(page_id, body['data'], body.get('revision'))
        return result


    @app.put('/api/v1/pages/{page_id}/edit')
    async def api_page_edit(request: Request, page_id: str):
        """一次提交整次编辑的结果：组件清单、绑定、布局。

        编辑模式下所有改动都只落在浏览器里——增、删、移动、缩放。退出编辑时
        提交一次，不会中途每拖一下就写盘。三份配置在同一个事务里改完，中途
        失败整体回滚。
        """
        _api_guard(request, 'write')
        from loomind_bench.core import page_editor, page_txn
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='需要一个对象')

        def read_edit_data():
            definition = next(r for r in definitions(page_dir) if r['id'] == page_id)
            if has_business_view(page_id):
                data = business_data(page_id, store, cfg, request.state.locale_context,
                                     project_filter=_r5_visible_filter(request))
            else:
                data = pages.read_data(page_id)['data']
            return data, definition.get('schema', {})

        try:
            return page_editor.save_edit(page_dir, page_id, body, read_edit_data)
        except (page_txn.TxnError, ValueError, TypeError) as exc:
            detail = exc.as_dict() if isinstance(exc, page_txn.TxnError) else str(exc)
            status = {'conflict': 409, 'app_managed': 409, 'not_found': 404, 'protected_slot': 422}.get(getattr(exc, 'reason', ''), 422)
            raise HTTPException(status_code=status, detail=detail)

    @app.post('/api/v1/pages/{page_id}/components')
    async def api_add_component(request: Request, page_id: str, body: dict):
        """Add a component instance to a page.

        The instance starts with no data binding — it renders blank until
        someone points it at data. Guessing a path would show the wrong value
        under the right label, which is harder to notice than an empty card.
        """
        _api_guard(request, 'write')

        if not isinstance(body.get('revision'), str) or not body['revision']:
            raise HTTPException(status_code=422, detail='需要读取的配置 revision')
        from loomind_bench.core import page_txn
        from loomind_bench.core.page_components import ComponentError, add_component
        try:
            return add_component(
                page_dir,
                page_id,
                str(body.get('type') or ''),
                body.get('props') if isinstance(body.get('props'), dict) else None,
                body.get('size') if isinstance(body.get('size'), list) else None,
                expected_revision=body['revision'],
            )
        except (ComponentError, page_txn.TxnError) as exc:
            status = {'app_managed': 409, 'conflict': 409, 'protected_slot': 422, 'invalid_config': 422, 'invalid_layout': 422}.get(exc.reason, 404)
            raise HTTPException(status_code=status, detail=exc.as_dict())

    @app.delete('/api/v1/pages/{page_id}/components/{component_id}')
    async def api_remove_component(request: Request, page_id: str, component_id: str, revision: str = Query(min_length=1)):
        """Remove a component instance and its boxes from every breakpoint."""
        _api_guard(request, 'write')

        from loomind_bench.core import page_txn
        from loomind_bench.core.page_components import ComponentError, remove_component
        try:
            return remove_component(page_dir, page_id, component_id, expected_revision=revision)
        except (ComponentError, page_txn.TxnError) as exc:
            status = {'app_managed': 409, 'conflict': 409, 'protected_slot': 422, 'invalid_config': 422, 'invalid_layout': 422}.get(exc.reason, 404)
            raise HTTPException(status_code=status, detail=exc.as_dict())

    @app.get('/api/v1/components')
    async def api_components(request: Request):
        """组件目录：标准组件 + instance/components/ 里的自定义组件。

        编辑模式的侧栏读这个接口。清单写死在前端意味着新加的组件在界面上
        永远看不到——用户只能靠 MCP 或手改配置，而界面才是他真正在用的地方。
        """
        _api_guard(request, 'read')
        from loomind_bench.core.component_registry import ComponentRegistry

        registry = ComponentRegistry(components_dir=page_dir.parent / 'components')
        items = registry.listing()
        return dict(
            components=items,
            standard=[c for c in items if c.get('source') == 'standard'],
            custom=[c for c in items if c.get('source') == 'custom'],
            count=len(items),
        )

    @app.get('/api/v1/pages/{page_id}/layout')
    async def api_page_layout(request: Request, page_id: str):
        _api_guard(request, 'read')
        return pages.read_layout(page_id)

    @app.put('/api/v1/pages/{page_id}/layout')
    async def api_write_page_layout(request: Request, page_id: str):
        _api_guard(request, 'write')
        body = await request.json()
        if not isinstance(body, dict) or 'layout' not in body:
            raise HTTPException(status_code=422, detail='layout and revision required')
        return pages.write_layout(page_id, body['layout'], body.get('revision'))

    # ── Static assets and instance extensions ───────────────────────────────
    # HTTP MCP is an exact route so the child transport sees its configured
    # ``/mcp`` path. Mounting it would strip the prefix before FastMCP routing.
    app.add_route(
        "/mcp",
        MCPAuthASGIApp(mcp_sub_app, cfg, oauth_verifier=oauth_adapter),
        methods=["GET", "POST", "DELETE", "OPTIONS"],
        name="mcp-http",
    )
    if oauth_adapter is not None:
        app.router.routes.extend(oauth_adapter.routes())

    # Publish only registered executable artifacts and safe visual assets. The
    # underlying page/component/static directories contain private definitions,
    # JSON data and source files, so they must not be mounted wholesale.
    page_dir.mkdir(parents=True, exist_ok=True)
    component_dir = page_dir.parent / "components"
    component_dir.mkdir(parents=True, exist_ok=True)
    register_private_asset_routes(app, cfg, page_dir, lambda request: _api_guard(request, "read"))

    # ── SPA ────────────────────────────────────────────────────────────────
    # The React client is the only UI. Templates are gone; anything that is not
    # an API or asset route returns index.html and lets the client router decide.
    webdist = BASE_DIR.parent / "webdist"
    if (webdist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=str(webdist / "assets")), name="spa-assets")

        @app.middleware("http")
        async def spa_shell(request: Request, call_next):
            path = request.url.path
            if (
                path.startswith(("/api/", "/mcp", "/custom-static/", "/assets/", "/custom-pages/", "/custom-components/",
                                "/oauth/", "/.well-known/oauth-"))
                or path in ("/authorize", "/token", "/register", "/revoke", "/healthz", "/now.json", "/llms.txt", "/llms-full.txt")
            ):
                return await call_next(request)
            # index.html 决定了加载哪个 JS 包。它被缓存住，用户就会一直跑旧
            # 前端——接口已经改了，页面还在请求重构前的路径，表现出来是 404。
            # 带 hash 的 assets 可以长缓存，这个壳必须每次回源。
            return HTMLResponse(
                (webdist / "index.html").read_text(encoding="utf-8"),
                headers={"Cache-Control": "no-cache, must-revalidate"},
            )
    else:
        import logging
        logging.getLogger(__name__).error(
            "webdist/index.html is missing — run `cd web && npm ci && npm run build`."
        )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Content-Security-Policy", spa_csp)
        return response

    return app
