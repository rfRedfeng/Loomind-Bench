"""Shared transaction and receipt handling for built-in business resources."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from loomind_bench.core.db import iso_from_ts
from loomind_bench.core.operations import OperationFailure


@dataclass
class Mutation:
    record_id: str
    revision: int
    data: Any
    changed: bool = True
    event_kind: str = "resource"
    event_slug: str = ""
    summary: str = ""
    detail: str = ""
    affected_pages: tuple[str, ...] = ()


def mutate(service, resource_id: str, operation: str, request: dict[str, Any], principal,
           source: str, actor_label: str, revision_loader: Callable,
           apply: Callable, *, create: bool = False, upsert: bool = False,
           event_kind: str = "resource",
           preflight: Callable | None = None) -> dict[str, Any]:
    """Run a record mutation, event, revision and idempotency receipt atomically."""
    request_id = service._require_request_id(request)
    request_hash = service._request_hash(resource_id, operation, request)
    now_ts = time.time()
    now_iso = iso_from_ts(now_ts)
    changed = False
    result: dict[str, Any]
    with service.db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if preflight is not None:
                preflight(conn)
            prior = service._receipt(conn, principal.principal_id, request_id, request_hash,
                                     replay_request=(resource_id, operation, request))
            if prior is not None:
                conn.execute("ROLLBACK")
                return prior
            current_revision = revision_loader(conn)
            expected = request.get("expected_revision")
            if upsert:
                if type(expected) is not int:
                    raise OperationFailure("revision_required", 422,
                                           current_revision=current_revision or 0)
                actual = current_revision if current_revision is not None else 0
                if expected != actual:
                    raise OperationFailure("revision_conflict", 409,
                                           current_revision=actual)
            elif not create:
                if type(expected) is not int:
                    raise OperationFailure("revision_required", 422,
                                           current_revision=current_revision)
                if current_revision is None:
                    raise OperationFailure("record_not_found", 404,
                                           resource=resource_id, id=request.get("id") or request.get("slug"))
                if expected != current_revision:
                    raise OperationFailure("revision_conflict", 409,
                                           current_revision=current_revision)
            mutation: Mutation = apply(conn, current_revision, now_ts, now_iso)
            changed = mutation.changed
            event_id = None
            if changed:
                cursor = conn.execute(
                    "INSERT INTO events (slug,kind,actor,summary,detail,created_at,created_ts,source,actor_label) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (mutation.event_slug, mutation.event_kind or event_kind, principal.principal_id,
                     mutation.summary, mutation.detail, now_iso, now_ts, source, actor_label),
                )
                event_id = int(cursor.lastrowid)
            result = {
                "ok": True, "resource": resource_id, "id": mutation.record_id,
                "revision": mutation.revision, "resource_revision": mutation.revision,
                "data": mutation.data, "changed": changed,
                "effects": ([{"resource": "events", "id": str(event_id)}] if event_id else []),
                "affected_pages": list(mutation.affected_pages), "duplicate": False,
            }
            service._store_receipt(conn, principal.principal_id, request_id, request_hash,
                                   result, now_iso, now_ts)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    if changed:
        service.db._publish(resource_id, result)
    return result


def next_id(conn, resource_id: str, prefix: str, existing_ids=()) -> str:
    row = conn.execute("SELECT next_value FROM resource_sequences WHERE resource_id=?",
                       (resource_id,)).fetchone()
    value = int(row["next_value"]) if row else 1
    for record_id in existing_ids:
        raw = str(record_id or "")
        if raw.startswith(prefix + "-") and raw[len(prefix) + 1:].isdigit():
            value = max(value, int(raw[len(prefix) + 1:]) + 1)
    conn.execute(
        "INSERT INTO resource_sequences(resource_id,next_value) VALUES(?,?) "
        "ON CONFLICT(resource_id) DO UPDATE SET next_value=excluded.next_value",
        (resource_id, value + 1),
    )
    return "%s-%04d" % (prefix, value)


def clean_object(value: Any, allowed: set[str], *, required: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data", "message": "expected object"}])
    unknown = sorted(set(value) - allowed)
    missing = sorted(required - set(value))
    if unknown or missing:
        errors = [{"path": "/data/" + key, "message": "unknown field"} for key in unknown]
        errors.extend({"path": "/data/" + key, "message": "required"} for key in missing)
        raise OperationFailure("validation_failed", 422, errors=errors)
    return value


def text_field(data: dict[str, Any], name: str, *, minimum: int = 0, maximum: int = 20000) -> str:
    value = data.get(name)
    if value is None:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + name, "message": "required"}])
    if not isinstance(value, str):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + name, "message": "expected string"}])
    value = value.strip()
    if len(value) < minimum or len(value) > maximum:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + name, "message": "invalid length"}])
    return value
