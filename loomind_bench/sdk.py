"""Small Python client for Loomind's versioned data operations API."""
from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from loomind_bench.sdk_domains import (
    ActionClient, ClaimClient, DecisionClient, IdeaClient, ProjectDomainClient, ScheduleClient,
)


class OperationError(RuntimeError):
    """Structured HTTP or business-operation failure returned by Loomind."""

    def __init__(self, message: str, *, status: int, payload: dict[str, Any] | None = None):
        self.status = status
        self.payload = payload or {}
        self.reason = str(self.payload.get("reason") or self.payload.get("detail") or "request_failed")
        self.errors = self.payload.get("errors", [])
        self.current_revision = self.payload.get("current_revision")
        self.request_id: str | None = None
        super().__init__(message or self.reason)


class Client:
    """Connect to Loomind with an AI bearer token or another API bearer token."""

    def __init__(self, endpoint: str | None = None, token: str = "", *,
                 base_url: str | None = None, timeout: float = 15.0):
        resolved_url = endpoint or base_url
        if not resolved_url:
            raise ValueError("endpoint is required")
        if not token:
            raise ValueError("token is required")
        self.base_url = resolved_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.data = DataClient(self)
        self.builder = BuilderClient(self)
        self.projects = ProjectDomainClient(self)
        self.claims = ClaimClient(self)
        self.ideas = IdeaClient(self)
        self.decisions = DecisionClient(self)
        self.schedules = ScheduleClient(self)
        self.actions = ActionClient(self)

    def context(self, *, mode: str = "summary", resource: str | None = None,
                offset: int = 0, limit: int | None = None) -> dict[str, Any]:
        """Read the authenticated workspace context before making a change."""
        return self._request("GET", "/api/v1/context", query={
            "mode": mode, "resource": resource, "offset": offset, "limit": limit,
        })

    def search(self, query: str, *, resources: list[str] | None = None, limit: int = 6) -> dict[str, Any]:
        """Return authorized semantic candidates with source references."""
        return self._request("POST", "/api/v1/data/context/operations", body={
            "operation": "search", "data": {"query": query, "resources": resources, "limit": limit},
        })

    def similar(self, resource: str, record_id: str, *,
                resources: list[str] | None = None, limit: int = 6) -> dict[str, Any]:
        """Find candidates using the current index for an authorized record."""
        return self._request("POST", "/api/v1/data/context/operations", body={
            "operation": "similar", "data": {"source": {"resource": resource, "id": record_id},
                                              "resources": resources, "limit": limit},
        })

    def _request(self, method: str, path: str, *, query: dict[str, Any] | None = None,
                 body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = self.base_url + path
        if query:
            url += "?" + urlencode({key: value for key, value in query.items() if value is not None})
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = Request(url, data=data, method=method, headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {self.token}",
            **({"Content-Type": "application/json"} if data is not None else {}),
        })
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
                status = response.status
        except HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload = {"detail": str(exc)}
            raise OperationError(str(payload.get("message") or payload.get("detail") or exc),
                                 status=exc.code, payload=payload) from exc
        except (URLError, TimeoutError) as exc:
            raise OperationError(str(exc), status=0, payload={"reason": "connection_failed"}) from exc
        if not isinstance(payload, dict):
            raise OperationError("Loomind returned a non-object response", status=status,
                                 payload={"reason": "invalid_response"})
        if status >= 400 or payload.get("ok") is False:
            raise OperationError(str(payload.get("message") or payload.get("reason") or "Operation failed"),
                                 status=status, payload=payload)
        return payload


class DataClient:
    def __init__(self, client: Client):
        self._client = client

    def list(self) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/data")

    def describe(self, resource_id: str) -> dict[str, Any]:
        return self._client._request("GET", f"/api/v1/data/{quote(resource_id, safe='')}/definition")

    def read(
        self,
        resource_id: str,
        *,
        collection: str | None = None,
        id: str | None = None,
        slug: str | None = None,
        q: str | None = None,
        offset: int | None = None,
        limit: int | None = None,
        view: str | None = None,
        snippet_chars: int | None = None,
        max_bytes: int | None = None,
        section: str | int | None = None,
        after_id: str | None = None,
        fields: list[str] | tuple[str, ...] | None = None,
        capability_id: str | None = None,
        local_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import json as _json
        return self._client._request(
            "GET",
            f"/api/v1/data/{quote(resource_id, safe='')}",
            query={
                "collection": collection,
                "id": id,
                "slug": slug,
                "q": q,
                "offset": offset,
                "limit": limit,
                "view": view,
                "snippet_chars": snippet_chars,
                "max_bytes": max_bytes,
                "section": str(section) if section is not None else None,
                "after_id": after_id,
                "fields": ",".join(fields) if fields else None,
                "capability_id": capability_id,
                "local_id": local_id,
                "params": _json.dumps(params, ensure_ascii=False) if params is not None else None,
            },
        )

    def relations(
        self,
        resource_id: str,
        id: str,
        *,
        direction: str = "both",
        depth: int = 1,
        target_resources: list[str] | tuple[str, ...] | None = None,
        limit_per_relation: int = 5,
        offset: int = 0,
        after_id: str | None = None,
        max_bytes: int = 8192,
        snippet_chars: int = 180,
        include_aggregates: bool = True,
    ) -> dict[str, Any]:
        return self._client._request(
            "GET",
            f"/api/v1/data/{quote(resource_id, safe='')}/records/{quote(id, safe='')}/relations",
            query={
                "direction": direction,
                "depth": depth,
                "target_resources": ",".join(target_resources) if target_resources else None,
                "limit_per_relation": limit_per_relation,
                "offset": offset,
                "after_id": after_id,
                "max_bytes": max_bytes,
                "snippet_chars": snippet_chars,
                "include_aggregates": str(include_aggregates).lower(),
            },
        )

    def create(self, resource_id: str, *, collection: str | None = None, data: dict[str, Any],
               request_id: str | None = None) -> dict[str, Any]:
        return self._operate(resource_id, "create", collection=collection, data=data,
                             request_id=request_id)

    def update(self, resource_id: str, *, collection: str | None, id: str,
               expected_revision: int, data: dict[str, Any],
               request_id: str | None = None) -> dict[str, Any]:
        return self._operate(resource_id, "update", collection=collection, id=id,
                             expected_revision=expected_revision, data=data, request_id=request_id)

    def delete(self, resource_id: str, *, collection: str | None, id: str,
               expected_revision: int, request_id: str | None = None) -> dict[str, Any]:
        return self._operate(resource_id, "delete", collection=collection, id=id,
                             expected_revision=expected_revision, request_id=request_id)

    def _operate(self, resource_id: str, operation: str, **fields: Any) -> dict[str, Any]:
        fields["request_id"] = fields.get("request_id") or str(uuid.uuid4())
        body = {"operation": operation, **fields}
        request_id = str(body["request_id"])
        try:
            return self._client._request(
                "POST", f"/api/v1/data/{quote(resource_id, safe='')}/operations", body=body
            )
        except OperationError as exc:
            exc.request_id = request_id
            raise


class ProjectClient:
    def __init__(self, client: Client):
        self._client = client

    def read(self, slug: str) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/data/projects", query={"slug": slug})

    def progress(self, slug: str, text: str, *, expected_revision: int,
                 next_step: str | None = None, request_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "operation": "progress", "slug": slug, "text": text,
            "expected_revision": expected_revision,
            "request_id": request_id or str(uuid.uuid4()),
        }
        if next_step is not None:
            body["next"] = next_step
        try:
            return self._client._request("POST", "/api/v1/data/projects/operations", body=body)
        except OperationError as exc:
            exc.request_id = body["request_id"]
            raise


class BuilderClient:
    """Thin SDK wrapper around /api/v1/builder/discover."""

    def __init__(self, client: Client):
        self._client = client

    def discover(
        self,
        *,
        app_id: str | None = None,
        view: str | None = None,
        project_slug: str | None = None,
        known_revision: int | None = None,
        known_authorization: str | None = None,
        capability_id: str | None = None,
        plugin_id: str | None = None,
        kind: str | None = None,
        object_type: str | None = None,
        component: str | None = None,
        required_action: str | None = None,
        required_roles: list[str] | tuple[str, ...] | None = None,
        unit: str | None = None,
        time_window: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        max_bytes: int | None = None,
    ) -> dict[str, Any]:
        query_params: dict[str, Any] = {
            "app_id": app_id,
            "view": view,
            "project_slug": project_slug,
            "known_revision": known_revision,
            "known_authorization": known_authorization,
            "capability_id": capability_id,
            "plugin_id": plugin_id,
            "kind": kind,
            "object_type": object_type,
            "component": component,
            "required_action": required_action,
            "required_roles": ",".join(required_roles) if required_roles else None,
            "unit": unit,
            "time_window": time_window,
            "limit": limit,
            "max_bytes": max_bytes,
        }
        if offset:
            query_params["offset"] = offset
        return self._client._request("GET", "/api/v1/builder/discover", query=query_params)

    def overview(self) -> dict[str, Any]:
        """Read overview instances, legacy cards and authorized source views."""
        return self._client._request("GET", "/api/v1/builder/overview")

    def preview_overview(
        self,
        operations: list[dict[str, Any]],
        *,
        expected_revision: str | None = None,
        source_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Preview semantic overview card operations, optionally atomically with an app view patch."""
        body: dict[str, Any] = {"mode": "overview", "operations": operations}
        if expected_revision is not None:
            body["expected_revision"] = expected_revision
        if source_patch is not None:
            body["source_patch"] = source_patch
        return self._client._request("POST", "/api/v1/builder/preview", body=body)
