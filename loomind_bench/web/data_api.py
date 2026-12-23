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


def create_data_router(db: LoomindDB, config: SiteConfig, page_store=None, provider_registry=None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/data", tags=["data"])
    operations = OperationService(db, page_store, provider_registry=provider_registry)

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

    @router.get("/{resource_id}/records/{record_id}/relations")
    async def read_record_relations(
        resource_id: str,
        record_id: str,
        request: Request,
        direction: str = Query(default="both"),
        depth: int = Query(default=1),
        target_resources: str | None = Query(default=None),
        limit_per_relation: int = Query(default=5, ge=1, le=50),
        offset: int = Query(default=0, ge=0),
        after_id: str | None = Query(default=None),
        max_bytes: int = Query(default=8192, ge=512, le=32768),
        snippet_chars: int = Query(default=180, ge=40, le=1000),
        include_aggregates: bool = Query(default=True),
    ):
        opts: dict[str, Any] = {
            "direction": direction,
            "depth": depth,
            "limit_per_relation": limit_per_relation,
            "offset": offset,
            "max_bytes": max_bytes,
            "snippet_chars": snippet_chars,
            "include_aggregates": include_aggregates,
        }
        if target_resources is not None:
            opts["target_resources"] = [s.strip() for s in target_resources.split(",") if s.strip()]
        if after_id is not None:
            opts["after_id"] = after_id
        result = operations.execute(resource_id, {
            "operation": "relations",
            "id": record_id,
            "data": opts,
        }, _principal(request))
        return _response(result)

    @router.get("/{resource_id}/records/{record_id}")
    async def read_record(
        resource_id: str,
        record_id: str,
        request: Request,
        collection: str | None = Query(default=None),
        view: str | None = Query(default=None),
        section: str | None = Query(default=None),
        snippet_chars: int | None = Query(default=None, ge=40, le=1000),
    ):
        if is_dataset_resource(resource_id):
            opts: dict[str, Any] = {}
            if view is not None:
                opts["view"] = view
            if section is not None:
                opts["section"] = section
            if snippet_chars is not None:
                opts["snippet_chars"] = snippet_chars
            payload: dict[str, Any] = {"operation": "read", "id": record_id}
            if opts:
                payload["data"] = opts
            return _response(operations.execute(resource_id, payload, _principal(request)))
        result = operations.execute(resource_id, {
            "operation": "read", "collection": collection, "id": record_id,
        }, _principal(request))
        return _response(result)

    @router.get("/{resource_id}")
    async def read_resource(
        resource_id: str,
        request: Request,
        collection: str | None = Query(default=None),
        id: str | None = Query(default=None),
        slug: str | None = Query(default=None),
        status: str | None = Query(default=None),
        project_slug: str | None = Query(default=None),
        source_resource: str | None = Query(default=None),
        record_id: str | None = Query(default=None),
        author_id: str | None = Query(default=None),
        include_cleared: bool | None = Query(default=None),
        q: str | None = Query(default=None),
        sort: str | None = Query(default=None),
        offset: int | None = Query(default=None, ge=0),
        limit: int | None = Query(default=None, ge=1, le=500),
        view: str | None = Query(default=None),
        snippet_chars: int | None = Query(default=None, ge=40, le=1000),
        max_bytes: int | None = Query(default=None, ge=512, le=65536),
        section: str | None = Query(default=None),
        after_id: str | None = Query(default=None),
        fields: str | None = Query(default=None),
        capability_id: str | None = Query(default=None),
        local_id: str | None = Query(default=None),
        params: str | None = Query(default=None),
    ):
        if is_dataset_resource(resource_id):
            query_data: dict[str, Any] = {
                k: v for k, v in (
                    ("q", q), ("offset", offset), ("limit", limit),
                    ("view", view), ("snippet_chars", snippet_chars),
                    ("max_bytes", max_bytes), ("section", section), ("after_id", after_id),
                )
                if v is not None
            }
            if fields is not None:
                query_data["fields"] = [f.strip() for f in fields.split(",") if f.strip()]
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
        if capability_id is not None or local_id is not None or params is not None:
            import json as _json
            prov_data: dict[str, Any] = {}
            if capability_id is not None:
                prov_data["capability_id"] = capability_id
            if local_id is not None:
                prov_data["local_id"] = local_id
            if params is not None:
                try:
                    parsed_params = _json.loads(params)
                except ValueError as exc:
                    return JSONResponse(status_code=422, content={"ok": False, "reason": "validation_failed", "field": "params", "message": str(exc)})
                if not isinstance(parsed_params, dict):
                    return JSONResponse(status_code=422, content={"ok": False, "reason": "validation_failed", "field": "params", "message": "params 必须是 JSON 对象"})
                prov_data["params"] = parsed_params
            return _response(operations.execute(resource_id, {"operation": "read", "data": prov_data}, _principal(request)))
        payload = {
            "operation": "read", "collection": collection, "id": id, "slug": slug,
            "status": status, "project_slug": project_slug,
        }
        for key, value in (
            ("source_resource", source_resource), ("record_id", record_id),
            ("author_id", author_id), ("include_cleared", include_cleared),
        ):
            if value is not None:
                payload[key] = value
        result = operations.execute(resource_id, payload, _principal(request))
        return _response(result)

    @router.post("/{resource_id}/operations")
    async def execute_operation(resource_id: str, request: Request, body: DataOperationRequest):
        is_search = resource_id == "context" and body.operation in ("search", "similar")
        principal = _principal(request, write=not is_search and body.operation not in ("read", "describe", "aggregate", "relations"))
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
