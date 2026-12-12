"""Versioned action item records."""
from __future__ import annotations

from typing import Any

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate, next_id, text_field
from loomind_bench.core.operations import OperationFailure


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    record_id = request.get("id")
    project_slug = request.get("project_slug") or request.get("slug")
    with service.db._connect() as conn:
        if record_id:
            rows = conn.execute("SELECT * FROM actions WHERE id=?", (record_id,)).fetchall()
        elif project_slug:
            rows = conn.execute("SELECT * FROM actions WHERE project_slug=? ORDER BY created_at DESC",
                                (project_slug,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM actions ORDER BY created_at DESC").fetchall()
    records = [dict(row) for row in rows]
    if record_id and not records:
        return {"ok": False, "reason": "record_not_found", "status": 404,
                "resource": "actions", "id": record_id}
    return {"ok": True, "resource": "actions", "id": record_id,
            "revision": records[0]["revision"] if record_id else None,
            "data": records[0] if record_id else {"records": records}}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "id", "slug", "project_slug"})
        return read(service, request)
    if operation not in {"create", "update", "complete", "reopen", "archive"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "actions", "operation": operation}
    service._check_fields(request, {"operation", "id", "expected_revision", "request_id", "data"})
    data = request.get("data") or {}
    allowed = {
        "create": {"title", "why", "project_slug"},
        "update": {"title", "why", "project_slug"},
        "complete": set(), "reopen": set(), "archive": set(),
    }[operation]
    clean_object(data, allowed, required={"title"} if operation == "create" else set())
    record_id = str(request.get("id") or "").strip()
    if operation != "create" and not record_id:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/id", "message": "required"}])

    def load_revision(conn):
        if operation == "create":
            return None
        row = conn.execute("SELECT revision FROM actions WHERE id=?", (record_id,)).fetchone()
        return int(row["revision"]) if row else None

    def apply(conn, revision, now_ts, now_iso):
        if operation == "create":
            title = text_field(data, "title", minimum=1, maximum=500)
            why = _optional(data, "why", 10000)
            project_ref = _optional(data, "project_slug", 128)
            project_slug = service.db.resolve_project_slug(conn, project_ref) if project_ref else ""
            if project_ref and not project_slug:
                raise OperationFailure("record_not_found", 404, resource="projects", id=project_ref)
            project = conn.execute("SELECT name FROM projects WHERE slug=?", (project_slug,)).fetchone() if project_slug else None
            action_id = next_id(conn, "actions", "action",
                                (row[0] for row in conn.execute("SELECT id FROM actions")))
            conn.execute(
                "INSERT INTO actions(id,project_slug,project_label,title,why,source,status,created_at,revision) "
                "VALUES(?,?,?,?,?,?, 'open',?,1)",
                (action_id, project_slug, project["name"] if project else "", title, why,
                 source or "legacy", now_iso),
            )
            record = dict(conn.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone())
            return Mutation(action_id, 1, record, event_kind="action", event_slug=project_slug,
                            summary="新增行动项：" + title, detail=action_id,
                            affected_pages=("overview", "projects", "activity"))

        row = conn.execute("SELECT * FROM actions WHERE id=?", (record_id,)).fetchone()
        if row is None:
            raise OperationFailure("record_not_found", 404, resource="actions", id=record_id)
        old_revision = int(row["revision"])
        if operation == "update":
            changes = {}
            if "title" in data:
                changes["title"] = text_field(data, "title", minimum=1, maximum=500)
            if "why" in data:
                changes["why"] = _optional(data, "why", 10000)
            if "project_slug" in data:
                project_ref = _optional(data, "project_slug", 128)
                project_slug = service.db.resolve_project_slug(conn, project_ref) if project_ref else ""
                if project_ref and not project_slug:
                    raise OperationFailure("record_not_found", 404, resource="projects", id=project_ref)
                changes["project_slug"] = project_slug
                project = conn.execute("SELECT name FROM projects WHERE slug=?", (project_slug,)).fetchone() if project_slug else None
                changes["project_label"] = project["name"] if project else ""
            if not changes:
                raise OperationFailure("validation_failed", 422,
                                       errors=[{"path": "/data", "message": "at least one field is required"}])
            changed = any(row[key] != value for key, value in changes.items())
        else:
            target_status = {"complete": "completed", "reopen": "open", "archive": "archived"}[operation]
            allowed_from = {"complete": {"open"}, "reopen": {"completed", "archived"},
                            "archive": {"open", "completed"}}[operation]
            if row["status"] not in allowed_from and row["status"] != target_status:
                raise OperationFailure("invalid_transition", 409, status=row["status"])
            changes = {"status": target_status}
            changed = row["status"] != target_status
        new_revision = old_revision + 1 if changed else old_revision
        if changed:
            columns = ",".join(key + "=?" for key in changes)
            conn.execute("UPDATE actions SET " + columns + ",revision=? WHERE id=? AND revision=?",
                         [*changes.values(), new_revision, record_id, old_revision])
        fresh = dict(conn.execute("SELECT * FROM actions WHERE id=?", (record_id,)).fetchone())
        summary = {"update": "更新行动项", "complete": "完成行动项", "reopen": "重新打开行动项",
                   "archive": "归档行动项"}[operation]
        return Mutation(record_id, new_revision, fresh, changed=changed, event_kind="action",
                        event_slug=fresh.get("project_slug") or "", summary=summary,
                        detail=record_id, affected_pages=("overview", "projects", "activity"))

    return mutate(service, "actions", operation, request, principal, source, actor_label,
                  load_revision, apply, create=operation == "create", event_kind="action")


def _optional(data: dict[str, Any], key: str, maximum: int) -> str:
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > maximum:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + key, "message": "expected string"}])
    return value.strip()
