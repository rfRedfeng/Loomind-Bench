"""FastAPI dynamic workspace application with SSR templates, SSE, REST API, and MCP 2.0 Streamable HTTP."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route
from starlette.exceptions import HTTPException as StarletteHTTPException

from loomind_bench import __version__
from loomind_bench.web.auth import MCPAuthASGIApp, check_csrf, extract_role_from_request, resolve_token_role
from loomind_bench.config import SiteConfig, load_config
from loomind_bench.core.connections import ConnectionConflict
from loomind_bench.core import page_files
from loomind_bench.core.page_store import PageStore, PageError
from loomind_bench.core.page_runtime import definitions, business_data, public_definition, BUILTIN_DIR, SYSTEM_PAGES
from loomind_bench.core.layout import LayoutError
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.i18n import LocaleContext, request_locale
from loomind_bench.i18n.messages import operation_response, validation_response, present_result, N_
from loomind_bench.core.domain_codes import project_code
from loomind_bench.agent.mcp import build_mcp_http_app, create_mcp_server, get_mcp_runtime_info
from loomind_bench.core.schemas import ClaimRequest, DecisionRequest, IdeaRequest, IngestRequest, LocalePreferenceRequest, PluginRegistration, ProgressRequest, ReleaseRequest, LoginRequest
from loomind_bench.core.validator import IDEA_STAGES, StyleValidationError
from loomind_bench.web.viewmodels import (
    build_calendar_viewmodel,
    build_usage_viewmodel,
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
    page_dir = Path(cfg.config_file).parent / "pages" if cfg.config_file else Path("instance/pages")
    event_bus = EventBus()
    store = db or LoomindDB(cfg.resolved_db_path(), cfg, event_bus=event_bus)
    if store.event_bus is None:
        store.event_bus = event_bus

    pages = PageStore(store, page_dir)
    mcp = create_mcp_server(store, cfg)
    mcp_sub_app, mcp_session_manager = build_mcp_http_app(mcp, cfg)
    mcp_info = get_mcp_runtime_info()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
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

    def _html_guard(request: Request) -> tuple[Optional[str], Optional[RedirectResponse], Optional[str]]:
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            nxt = quote(request.url.path + (("?" + request.url.query) if request.url.query else ""))
            return None, RedirectResponse(url="/login?next=" + nxt, status_code=302), None
        q_tok = request.query_params.get("k") if src == "query" else None
        return role, None, q_tok

    def _current_role(request: Request) -> Optional[str]:
        role, _source = extract_role_from_request(request, cfg)
        return role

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

    @app.post("/api/v1/login")
    async def api_login(request: Request, body: LoginRequest):
        """Exchange a token for a session cookie. The SPA calls this."""
        role = resolve_token_role(body.token, cfg)
        if role is None:
            raise HTTPException(
                status_code=401,
                detail=request.state.locale_context.t(
                    "Invalid token. Check your read or write token."
                ),
            )
        resp = JSONResponse({"ok": True, "role": role})
        resp.set_cookie(
            cfg.auth.cookie_name,
            (body.token or "").strip(),
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            max_age=31536000,
        )
        return resp

    @app.get("/api/v1/session")
    async def api_session(request: Request):
        """Tell the SPA whether the current visitor may write."""
        role = _current_role(request)
        return {"authenticated": role is not None or not cfg.auth.enabled,
                "role": role or ("write" if not cfg.auth.enabled else "read"),
                "auth_enabled": cfg.auth.enabled,
                "site_title": cfg.site_title,
                "site_subtitle": cfg.site_subtitle}

    @app.post("/api/v1/logout")
    async def api_logout():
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
            "timeline": store.get_timeline(slug=slug, days=30)['items'],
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
        from loomind_bench.page_system.theme import read_theme
        try:
            return read_theme(page_dir.parent/'theme.json')
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get('/api/v1/pages')
    async def api_custom_pages(request: Request):
        _api_guard(request, 'read')
        locale = request.state.locale_context.locale
        out = []
        for rec in definitions(page_dir):
            if not rec['hidden'] and cfg.modules.get(rec['id'], True):
                out.append(dict(id=rec['id'], label=page_files.label_for(rec, locale), route=rec['route'], kind='dashboard' if rec['components'] else 'legacy'))
        seen = {p['id'] for p in out}
        routes = {p['route'] for p in out}
        for cp in cfg.custom_pages:
            if cp.id not in seen and cp.route not in routes and cfg.modules.get(cp.id, True):
                out.append(dict(id=cp.id, label=cp.label_for(locale), route=cp.route, kind='legacy'))
        out.extend(p for p in SYSTEM_PAGES if cfg.module_enabled(p['id']))
        return {'pages': out}

    @app.get('/api/v1/pages/{page_id}')
    async def api_custom_page(request: Request, page_id: str):
        _api_guard(request, 'read')
        if not cfg.modules.get(page_id, True):
            raise HTTPException(status_code=404, detail='page disabled')
        locale = request.state.locale_context.locale
        rec = next((r for r in definitions(page_dir) if r['id'] == page_id), None)
        if rec:
            definition = public_definition(rec, locale)
            if rec['components']:
                # Where the definition file lives says nothing about where the
                # data comes from. Built-in pages compute their data from the
                # business tables; only pages without a handler read site_kv.
                # Letting the file location decide meant editing a page once
                # (which writes an instance copy) silently emptied its data.
                try:
                    computed = business_data(page_id, store, cfg, request.state.locale_context)
                    payload = dict(data=computed, revision=0)
                    writable = False
                except KeyError:
                    payload = pages.read_data(page_id)
                    writable = True
                layout = pages.read_layout(page_id)
                return dict(
                    definition=definition,
                    **{k: definition[k] for k in ('id', 'label', 'route')},
                    data=payload['data'],
                    revision=payload['revision'],
                    bindings=definition.get('bindings') or {},
                    layout=layout['layout'],
                    layout_revision=layout['revision'],
                    layout_source=layout.get('source'),
                    layout_based_on=layout.get('basedOn'),
                    capabilities=dict(writeData=writable, saveLayout=True),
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
        from loomind_bench.core import page_components, page_txn, regions as region_layout
        from loomind_bench.core.component_registry import ComponentRegistry

        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='需要一个对象')

        components = body.get('components')
        layout = body.get('layout')
        bindings = body.get('bindings') or {}

        if not isinstance(components, list) or not components:
            raise HTTPException(status_code=422, detail='components 必须是非空数组')
        if not isinstance(layout, dict) or not isinstance(bindings, dict):
            raise HTTPException(status_code=422, detail='layout 和 bindings 必须是对象')

        registry = ComponentRegistry(components_dir=page_dir.parent / 'components')
        declare = registry.declared_inputs()

        def validate(new_state):
            page_doc = new_state.get('page.json') or {}
            comps = page_doc.get('components') or []
            if len({c.get('id') for c in comps}) != len(comps):
                raise page_txn.TxnError('invalid_config', '组件 id 重复')
            comp_ids = {c.get('id') for c in comps}
            types = {c.get('id'): c.get('type') for c in comps}

            for comp in comps:
                if registry.get(comp.get('type')) is None:
                    raise page_txn.TxnError(
                        'unknown_component', '组件类型没有注册：%s' % comp.get('type')
                    )

            for cid, inputs in (new_state.get('binding.json') or {}).items():
                if cid not in comp_ids:
                    raise page_txn.TxnError('invalid_config', '%r 有绑定但没有对应组件' % cid)
                declared = set((declare.get(types.get(cid)) or {}).keys())
                for name in inputs:
                    if declared and name not in declared:
                        raise page_txn.TxnError(
                            'invalid_binding',
                            '%s 没有输入 %r，它声明的是 %s'
                            % (types.get(cid), name, sorted(declared)),
                        )

            lay = new_state.get('layout.json') or {}
            for bp in ('desktop', 'mobile'):
                regions = region_layout.normalize({bp: lay.get(bp)})[bp]
                problems = region_layout.check_regions(comps, regions, bp)
                if problems:
                    raise page_txn.TxnError('invalid_layout', '%s 布局不合法' % bp, problems)

        def mutate(current):
            # 前端只负责组件清单、绑定和布局；route / purpose / schema 属于
            # 页面定义本身，由后端读现值，不让编辑流程碰到。
            page_doc = current.get('page.json')
            if page_doc is None:
                target = page_components._builtin_path(page_id)
                if target is None:
                    raise page_txn.TxnError('not_found', '页面 %r 不存在' % page_id)
                page_doc = json.loads(target.read_text(encoding='utf-8'))
            return {
                'page.json': dict(page_doc, components=components),
                'binding.json': (bindings or None),
                'layout.json': layout,
            }

        try:
            result = page_txn.mutate(page_dir, page_id, mutate, validate)
        except page_txn.TxnError as exc:
            raise HTTPException(status_code=422, detail=exc.as_dict())

        return dict(result, components=len(components))

    @app.post('/api/v1/pages/{page_id}/components')
    async def api_add_component(request: Request, page_id: str, body: dict):
        """Add a component instance to a page.

        The instance starts with no data binding — it renders blank until
        someone points it at data. Guessing a path would show the wrong value
        under the right label, which is harder to notice than an empty card.
        """
        role = _current_role(request)
        if not cfg.auth.enabled or role == 'write':
            pass
        else:
            raise HTTPException(status_code=403, detail='write token required')

        from loomind_bench.core.page_components import ComponentError, add_component
        page_dir = Path(getattr(cfg, 'config_file', 'instance/site.json')).parent / 'pages'
        try:
            return add_component(
                page_dir,
                page_id,
                str(body.get('type') or ''),
                body.get('props') if isinstance(body.get('props'), dict) else None,
                body.get('size') if isinstance(body.get('size'), list) else None,
            )
        except ComponentError as exc:
            raise HTTPException(status_code=404, detail=exc.as_dict())

    @app.delete('/api/v1/pages/{page_id}/components/{component_id}')
    async def api_remove_component(request: Request, page_id: str, component_id: str):
        """Remove a component instance and its boxes from every breakpoint."""
        role = _current_role(request)
        if not cfg.auth.enabled or role == 'write':
            pass
        else:
            raise HTTPException(status_code=403, detail='write token required')

        from loomind_bench.core.page_components import ComponentError, remove_component
        page_dir = Path(getattr(cfg, 'config_file', 'instance/site.json')).parent / 'pages'
        try:
            return remove_component(page_dir, page_id, component_id)
        except ComponentError as exc:
            raise HTTPException(status_code=404, detail=exc.as_dict())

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
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    extra_static = cfg.resolved_extra_static_dir()
    if extra_static is not None and extra_static.exists():
        app.mount("/custom-static", StaticFiles(directory=str(extra_static)), name="custom-static")

    # Page components written by an agent: instance/pages/<id>.js
    page_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/custom-pages", StaticFiles(directory=str(page_dir)), name="custom-pages")

    component_dir = page_dir.parent / "components"
    component_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/custom-components", StaticFiles(directory=str(component_dir)), name="custom-components")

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
                path.startswith(("/api/", "/mcp", "/static/", "/custom-static/", "/assets/", "/custom-pages/", "/custom-components/"))
                or path in ("/healthz", "/now.json", "/llms.txt")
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

    return app
