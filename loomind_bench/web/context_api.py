"""Authenticated text and JSON context endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from loomind_bench.config import SiteConfig
from loomind_bench.core.context_snapshot import (
    ContextAccessError, build_context, render_context_text,
)
from loomind_bench.core.db import LoomindDB
from loomind_bench.web.auth import principal_from_request


def create_context_router(db: LoomindDB, page_store, config: SiteConfig) -> APIRouter:
    router = APIRouter(tags=["context"])

    def _context(request: Request, *, mode: str, resource: str | None,
                 offset: int, limit: int | None):
        principal = principal_from_request(request, config)
        try:
            return build_context(db, page_store, principal, mode=mode,
                                 locale=request.state.locale_context.locale,
                                 resource_id=resource, offset=offset, limit=limit)
        except ContextAccessError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.reason) from exc

    @router.get("/api/v1/context")
    async def api_context(request: Request,
                          mode: str = Query("summary", pattern="^(summary|full)$"),
                          resource: str | None = Query(default=None),
                          offset: int = Query(default=0, ge=0),
                          limit: int | None = Query(default=None, ge=1, le=500)):
        return _context(request, mode=mode, resource=resource, offset=offset, limit=limit)

    @router.get("/llms.txt", response_class=PlainTextResponse)
    async def llms_summary(request: Request,
                           resource: str | None = Query(default=None),
                           offset: int = Query(default=0, ge=0),
                           limit: int | None = Query(default=None, ge=1, le=500)):
        if config.dashboard_view != "off" and resource is None:
            from loomind_bench.dashboard.routes import text_index

            try:
                context = _context(request, mode="summary", resource=resource, offset=offset, limit=limit)
            except HTTPException as exc:
                if exc.status_code != 401 or config.dashboard_view != "demo":
                    raise
                return PlainTextResponse(text_index(config))
            return PlainTextResponse(text_index(config) + "\n" + render_context_text(context, config.site_title, full=False))
        context = _context(request, mode="summary", resource=resource, offset=offset, limit=limit)
        return PlainTextResponse(render_context_text(context, config.site_title, full=False),
                                 media_type="text/plain; charset=utf-8")

    @router.get("/llms-full.txt", response_class=PlainTextResponse)
    async def llms_full(request: Request,
                        resource: str | None = Query(default=None),
                        offset: int = Query(default=0, ge=0),
                        limit: int | None = Query(default=None, ge=1, le=500)):
        context = _context(request, mode="full", resource=resource, offset=offset, limit=limit)
        return PlainTextResponse(render_context_text(context, config.site_title, full=True),
                                 media_type="text/plain; charset=utf-8")

    return router
