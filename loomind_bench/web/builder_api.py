"""HTTP endpoints for the deterministic Builder (discover, preview, publish)."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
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
    async def discover(request: Request, app_id: str | None = None):
        try:
            return builder.discover(_principal(request), app_id)
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict())

    @router.get("/view-ref")
    async def view_ref(request: Request, app_id: str, view_id: str):
        principal = _principal(request, write=False)
        try:
            payload = builder.resolve_view_ref(app_id, view_id, principal)
            return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})
        except BuilderError as exc:
            return JSONResponse(status_code=exc.status, content=exc.as_dict(), headers={"Cache-Control": "no-store"})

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
