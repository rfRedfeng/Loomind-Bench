"""Compatibility adapters that route older write paths through OperationService."""
from __future__ import annotations

import uuid
from typing import Any

from loomind_bench.core.operations import OperationService


def execute_compat(db, principal, resource_id: str, operation: str, *, id: str | None = None,
                   slug: str | None = None, data: dict[str, Any] | None = None,
                   source: str = "", actor_label: str = "") -> dict[str, Any]:
    """Use the current revision and a fresh receipt while preserving the old call shape."""
    service = OperationService(db)
    read_request = {"operation": "read"}
    if id is not None:
        read_request["id"] = id
    if slug is not None:
        read_request["slug"] = slug
    current = service.execute(resource_id, read_request, principal)
    if not current.get("ok"):
        return current
    revision = current.get("revision")
    if revision is None:
        revision = current.get("resource_revision", 0)
    request: dict[str, Any] = {
        "operation": operation,
        "request_id": str(uuid.uuid4()),
        "expected_revision": int(revision),
    }
    if id is not None:
        request["id"] = id
    if slug is not None:
        request["slug"] = slug
    if data is not None:
        request["data"] = data
    result = service.execute(resource_id, request, principal, source=source, actor_label=actor_label)
    if resource_id == "claims" and operation == "claim" and result.get("reason") == "revision_conflict":
        latest = service.execute("claims", {"operation": "read", "slug": slug}, principal)
        claim = latest.get("data") or {}
        owner = claim.get("principal_id")
        if not claim.get("active") or owner == principal.principal_id:
            request["expected_revision"] = latest.get("revision", 0)
            request["request_id"] = str(uuid.uuid4())
            return service.execute(resource_id, request, principal, source=source, actor_label=actor_label)
        return {"ok": False, "reason": "already_claimed", "status": 409, "slug": slug,
                "claimed_by": claim.get("claimed_by"), "note": claim.get("note", "")}
    return result


def execute_progress_compat(db, principal, slug: str, text: str, *, next_step: str | None = None,
                            release: bool = False, source: str = "",
                            actor_label: str = "") -> dict[str, Any]:
    """Keep the old progress call shape while using CAS and shared operation receipts."""
    service = OperationService(db)
    current = service.execute("projects", {"operation": "read", "slug": slug}, principal)
    if not current.get("ok"):
        return current
    request_id = str(uuid.uuid4())
    request = {
        "operation": "progress", "slug": slug, "text": text,
        "expected_revision": current["revision"], "request_id": request_id,
    }
    if next_step is not None:
        request["next_step"] = next_step
    result = service.execute("projects", request, principal, source=source, actor_label=actor_label)
    if result.get("ok") and release:
        released = execute_compat(db, principal, "claims", "release", slug=slug,
                                  source=source, actor_label=actor_label)
        result["released"] = bool(released.get("ok"))
    return result
