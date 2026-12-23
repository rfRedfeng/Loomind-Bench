"""HTTP endpoints for the deterministic Builder (discover, preview, publish)."""
from __future__ import annotations

import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from loomind_bench.config import SiteConfig
from loomind_bench.core.builder import BuilderError, BuilderService
from loomind_bench.core.identity import Principal
from loomind_bench.web.auth import check_csrf, extract_role_from_request, principal_from_request


def create_builder_router(config: SiteConfig, builder: BuilderService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/builder", tags=["builder"])

    def _principal(request: Request, *, write: bool = False) -> Principal:
        principal = principal_from_request(request, config)
        if write:
            role, source = extract_role_from_request(request, config)
            if role != "write":
                raise HTTPException(status_code=403, detail="Write token required")
            check_csrf(request, source)
        return principal

    @router.get("/discover")
    async def discover(
        request: Request,
        app_id: str | None = None,
        view: str | None = None,
        project_slug: str | None = None,
        known_revision: int | None = Query(default=None, ge=0),
        known_authorization: str | None = None,
        capability_id: str | None = None,
        plugin_id: str | None = None,
        kind: str | None = None,
        object_type: str | None = None,
        component: str | None = None,
        required_action: str | None = None,
        required_roles: str | None = None,
        unit: str | None = None,
        time_window: str | None = None,
        limit: int | None = Query(default=None, ge=1, le=50),
        offset: int = Query(default=0, ge=0),
        max_bytes: int | None = Query(default=None, ge=512, le=32768),
    ):
        parsed_roles = (
            [r.strip() for r in required_roles.split(",") if r.strip()]
            if required_roles is not None
            else None
        )
        try:
            return builder.discover(
                _principal(request),
                app_id,
                view=view,
                project_slug=project_slug,
                known_revision=known_revision,
                known_authorization=known_authorization,
                capability_id=capability_id,
                plugin_id=plugin_id,
                kind=kind,
                object_type=object_type,
                component=component,
                required_action=required_action,
                required_roles=parsed_roles,
                unit=unit,
                time_window=time_window,
                limit=limit,
                offset=offset,
                max_bytes=max_bytes,
            )
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict())

    @router.get("/view-ref")
    async def view_ref(request: Request, app_id: str, view_id: str, params: str | None = None):
        principal = _principal(request, write=False)
        params_override = None
        if params is not None:
            try:
                params_override = json.loads(params)
            except json.JSONDecodeError:
                return JSONResponse(status_code=422, content={"ok": False, "reason": "validation_failed", "message": "params 必须是 JSON 对象"}, headers={"Cache-Control": "no-store"})
            if not isinstance(params_override, dict):
                return JSONResponse(status_code=422, content={"ok": False, "reason": "validation_failed", "message": "params 必须是对象"}, headers={"Cache-Control": "no-store"})
        try:
            payload = builder.resolve_view_ref(app_id, view_id, principal, params_override=params_override)
            return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict(), headers={"Cache-Control": "no-store"})

    @router.get("/overview")
    async def overview(request: Request):
        principal = _principal(request, write=False)
        try:
            return builder.overview_summary(principal)
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict())

    @router.post("/preview")
    async def preview(request: Request):
        principal = _principal(request, write=True)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="需要声明对象")
        try:
            if body.get("mode") == "patch":
                return builder.preview_patch(
                    body.get("app_id"),
                    body.get("expected_revision"),
                    body.get("operations"),
                    principal,
                )
            if body.get("mode") == "overview":
                return builder.preview_overview(
                    body.get("operations"),
                    principal,
                    expected_revision=body.get("expected_revision"),
                    source_patch=body.get("source_patch"),
                )
            if body.get("mode") == "rollback":
                return builder.preview_rollback(
                    body.get("app_id"),
                    body.get("expected_revision"),
                    principal,
                    target_revision=body.get("target_revision"),
                )
            if body.get("mode") == "delete":
                return builder.preview_delete(
                    body.get("app_id"),
                    body.get("expected_revision"),
                    principal,
                    delete_datasets=body.get("delete_datasets", False),
                )
            return builder.preview(body, principal)
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict())

    @router.post("/publish")
    async def publish(request: Request):
        principal = _principal(request, write=True)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="需要对象")
        try:
            return builder.publish(body.get("plan_id"), body.get("request_id"), principal,
                                   confirm_delete_datasets=body.get("confirm_delete_datasets"))
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict())

    return router
