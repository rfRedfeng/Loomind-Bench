"""HTTP adapter for registered business resources."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from loomind_bench.config import SiteConfig
from loomind_bench.core.datasets import is_dataset_resource
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.schemas import DataOperationRequest
from loomind_bench.web.auth import check_csrf, extract_role_from_request, principal_from_request


def create_data_router(db: LoomindDB, config: SiteConfig, page_store=None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/data", tags=["data"])
    operations = OperationService(db, page_store)

    def _principal(request: Request, *, write: bool = False) -> Principal:
        principal = principal_from_request(request, config)
        if write:
            role, source = extract_role_from_request(request, config)
            if role not in ("write", "write_only"):
                raise HTTPException(status_code=403, detail="Write token required")
            check_csrf(request, source)
        return principal

    def _response(result: dict[str, Any]) -> JSONResponse:
        payload = dict(result)
        status = int(payload.pop("status", 200))
        return JSONResponse(status_code=status, content=payload)

    @router.get("")
    async def list_data(request: Request):
        return operations.definitions(_principal(request))

    @router.get("/{resource_id}/definition")
    async def describe_resource(resource_id: str, request: Request):
        principal = _principal(request)
        result = operations.execute(resource_id, {"operation": "describe"}, principal)
        return _response(result)

    @router.get("/{resource_id}/records/{record_id}")
    async def read_record(resource_id: str, record_id: str, request: Request,
                          collection: str | None = Query(default=None)):
        result = operations.execute(resource_id, {
            "operation": "read", "collection": collection, "id": record_id,
        }, _principal(request))
        return _response(result)

    @router.get("/{resource_id}")
    async def read_resource(resource_id: str, request: Request,
                            collection: str | None = Query(default=None),
                            id: str | None = Query(default=None),
                            slug: str | None = Query(default=None),
                            status: str | None = Query(default=None),
                            project_slug: str | None = Query(default=None),
                            q: str | None = Query(default=None),
                            sort: str | None = Query(default=None),
                            offset: int | None = Query(default=None, ge=0),
                            limit: int | None = Query(default=None, ge=1, le=500)):
        if is_dataset_resource(resource_id):
            query_data: dict[str, Any] = {k: v for k, v in (("q", q), ("offset", offset), ("limit", limit)) if v is not None}
            if sort:
                parsed_sort = []
                for part in sort.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    if ":" in part:
                        f, d = part.split(":", 1)
                        parsed_sort.append({"field": f.strip(), "dir": d.strip()})
                    else:
                        parsed_sort.append({"field": part, "dir": "asc"})
                if parsed_sort:
                    query_data["sort"] = parsed_sort
            payload: dict[str, Any] = {"operation": "read", "id": id}
            if query_data:
                payload["data"] = query_data
            return _response(operations.execute(resource_id, payload, _principal(request)))
        result = operations.execute(resource_id, {
            "operation": "read", "collection": collection, "id": id, "slug": slug,
            "status": status, "project_slug": project_slug,
        }, _principal(request))
        return _response(result)

    @router.post("/{resource_id}/operations")
    async def execute_operation(resource_id: str, request: Request, body: DataOperationRequest):
        is_search = resource_id == "context" and body.operation in ("search", "similar")
        principal = _principal(request, write=not is_search and body.operation not in ("read", "describe", "aggregate"))
        payload = body.model_dump(exclude_none=True)
        # OperationService uses a protocol-neutral field name internally.
        if "next" in payload:
            payload["next_step"] = payload.pop("next")
        if is_search:
            return _response(await run_in_threadpool(operations.execute, resource_id, payload, principal,
                                                    source="http", actor_label=principal.actor_label))
        return _response(operations.execute(resource_id, payload, principal, source="http",
                                            actor_label=principal.actor_label))

    return router
