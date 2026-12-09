"""Typed convenience clients that delegate to the registered data operation API."""
from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import quote


class ResourceClient:
    def __init__(self, client, resource_id: str):
        self._client = client
        self.resource_id = resource_id

    def read(self, *, id: str | None = None, slug: str | None = None,
             status: str | None = None, project_slug: str | None = None) -> dict[str, Any]:
        return self._client._request(
            "GET", f"/api/v1/data/{quote(self.resource_id, safe='')}",
            query={"id": id, "slug": slug, "status": status, "project_slug": project_slug},
        )

    def operate(self, operation: str, *, id: str | None = None, slug: str | None = None,
                expected_revision: int | None = None, data: dict[str, Any] | None = None,
                request_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"operation": operation, "request_id": request_id or str(uuid.uuid4())}
        if id is not None:
            body["id"] = str(id)
        if slug is not None:
            body["slug"] = slug
        if expected_revision is not None:
            body["expected_revision"] = expected_revision
        if data is not None:
            body["data"] = data
        try:
            return self._client._request(
                "POST", f"/api/v1/data/{quote(self.resource_id, safe='')}/operations", body=body
            )
        except Exception as exc:
            if hasattr(exc, "request_id"):
                exc.request_id = body["request_id"]
            raise


class ProjectDomainClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "projects")

    def read(self, slug: str) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/data/projects", query={"slug": slug})

    def progress(self, slug: str, text: str, *, expected_revision: int,
                 next_step: str | None = None, request_id: str | None = None) -> dict[str, Any]:
        # projects.progress has flat protocol fields for backwards compatibility.
        body = {"operation": "progress", "slug": slug, "text": text,
                "expected_revision": expected_revision, "request_id": request_id or str(uuid.uuid4())}
        if next_step is not None:
            body["next"] = next_step
        return self._send(body)

    def update(self, slug: str, *, expected_revision: int, data: dict[str, Any],
               request_id: str | None = None) -> dict[str, Any]:
        return self.operate("update", slug=slug, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def update_details(self, slug: str, *, expected_revision: int, data: dict[str, Any],
                       request_id: str | None = None) -> dict[str, Any]:
        return self.operate("detail_update", slug=slug, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def delete_detail_item(self, slug: str, collection: str, item_id: str, *,
                           expected_revision: int, request_id: str | None = None) -> dict[str, Any]:
        return self.operate("detail_delete", slug=slug, expected_revision=expected_revision,
                            data={"collection": collection, "id": item_id}, request_id=request_id)

    def delete_detail_item(self, slug: str, collection: str, item_id: str, *,
                           expected_revision: int, request_id: str | None = None) -> dict[str, Any]:
        return self.operate("detail_delete", slug=slug, expected_revision=expected_revision,
                            data={"collection": collection, "id": item_id}, request_id=request_id)

    def archive(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("archive", slug=slug, expected_revision=expected_revision, request_id=request_id)

    def restore(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("restore", slug=slug, expected_revision=expected_revision, request_id=request_id)

    def _send(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._client._request("POST", "/api/v1/data/projects/operations", body=body)
        except Exception as exc:
            if hasattr(exc, "request_id"):
                exc.request_id = body["request_id"]
            raise


class ClaimClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "claims")

    def _claim_op(self, operation: str, slug: str, *, expected_revision: int,
                  note: str = "", ttl_min: int | None = None, request_id: str | None = None):
        data = {"note": note}
        if ttl_min is not None:
            data["ttl_min"] = ttl_min
        return self.operate(operation, slug=slug, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def claim(self, slug: str, *, expected_revision: int, note: str = "",
              ttl_min: int | None = None, request_id: str | None = None):
        return self._claim_op("claim", slug, expected_revision=expected_revision,
                               note=note, ttl_min=ttl_min, request_id=request_id)

    def renew(self, slug: str, *, expected_revision: int, note: str = "",
              ttl_min: int | None = None, request_id: str | None = None):
        return self._claim_op("renew", slug, expected_revision=expected_revision,
                               note=note, ttl_min=ttl_min, request_id=request_id)

    def release(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("release", slug=slug, expected_revision=expected_revision, request_id=request_id)

    def override_release(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("override_release", slug=slug, expected_revision=expected_revision, request_id=request_id)


class IdeaClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "ideas")

    def create(self, data: dict[str, Any], *, request_id: str | None = None):
        return self.operate("create", data=data, request_id=request_id)

    def update(self, slug: str, *, expected_revision: int, data: dict[str, Any], request_id: str | None = None):
        return self.operate("update", id=slug, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def archive(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("archive", id=slug, expected_revision=expected_revision, request_id=request_id)

    def restore(self, slug: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("restore", id=slug, expected_revision=expected_revision, request_id=request_id)

    def add_note(self, slug: str, text: str, *, expected_revision: int,
                 date: str | None = None, request_id: str | None = None):
        data: dict[str, Any] = {"text": text}
        if date is not None:
            data["date"] = date
        return self.operate("add_note", id=slug, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def update_note(self, slug: str, note_id: int, *, expected_revision: int,
                    data: dict[str, Any], request_id: str | None = None):
        return self.operate("update_note", id=slug, expected_revision=expected_revision,
                            data={"note_id": note_id, **data}, request_id=request_id)

    def delete_note(self, slug: str, note_id: int, *, expected_revision: int,
                    request_id: str | None = None):
        return self.operate("delete_note", id=slug, expected_revision=expected_revision,
                            data={"note_id": note_id}, request_id=request_id)


class DecisionClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "decisions")

    def create(self, data: dict[str, Any], *, request_id: str | None = None):
        return self.operate("create", data=data, request_id=request_id)

    def update(self, decision_id: str, *, expected_revision: int, data: dict[str, Any], request_id: str | None = None):
        return self.operate("update", id=decision_id, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def resolve(self, decision_id: str, resolution: str, confirmation: str, *,
                expected_revision: int, request_id: str | None = None):
        return self.operate("resolve", id=decision_id, expected_revision=expected_revision,
                            data={"resolution": resolution, "confirmation": confirmation}, request_id=request_id)

    def reopen(self, decision_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("reopen", id=decision_id, expected_revision=expected_revision, request_id=request_id)

    def withdraw(self, decision_id: str, reason: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("withdraw", id=decision_id, expected_revision=expected_revision,
                            data={"reason": reason}, request_id=request_id)


class ScheduleClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "schedules")

    def create(self, data: dict[str, Any], *, expected_revision: int, request_id: str | None = None):
        return self.operate("create", expected_revision=expected_revision, data=data, request_id=request_id)

    def update(self, schedule_id: str, *, expected_revision: int, data: dict[str, Any], request_id: str | None = None):
        return self.operate("update", id=schedule_id, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def cancel(self, schedule_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("cancel", id=schedule_id, expected_revision=expected_revision, request_id=request_id)

    def delete(self, schedule_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("delete", id=schedule_id, expected_revision=expected_revision, request_id=request_id)


class ActionClient(ResourceClient):
    def __init__(self, client):
        super().__init__(client, "actions")

    def create(self, data: dict[str, Any], *, request_id: str | None = None):
        return self.operate("create", data=data, request_id=request_id)

    def update(self, action_id: str, *, expected_revision: int, data: dict[str, Any], request_id: str | None = None):
        return self.operate("update", id=action_id, expected_revision=expected_revision,
                            data=data, request_id=request_id)

    def complete(self, action_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("complete", id=action_id, expected_revision=expected_revision, request_id=request_id)

    def reopen(self, action_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("reopen", id=action_id, expected_revision=expected_revision, request_id=request_id)

    def archive(self, action_id: str, *, expected_revision: int, request_id: str | None = None):
        return self.operate("archive", id=action_id, expected_revision=expected_revision, request_id=request_id)
