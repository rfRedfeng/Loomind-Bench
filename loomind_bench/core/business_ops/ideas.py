"""Versioned idea and exact note maintenance operations."""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate, text_field
from loomind_bench.core.r8_covers import write_cover
from loomind_bench.core.db import _slugify
from loomind_bench.core.domain_codes import legacy_stage
from loomind_bench.core.operations import OperationFailure
from loomind_bench.core.validator import StyleValidationError, validate_idea_input


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    record_id = request.get("id") or request.get("slug")
    with service.db._connect() as conn:
        if record_id:
            row = conn.execute("SELECT * FROM ideas WHERE slug=?", (record_id,)).fetchone()
            idea_rows = [row] if row else []
        else:
            idea_rows = conn.execute("SELECT * FROM ideas ORDER BY updated_at DESC,slug ASC").fetchall()
        note_rows = conn.execute("SELECT * FROM idea_notes ORDER BY date ASC,id ASC").fetchall()
    notes: dict[str, list[dict[str, Any]]] = {}
    for row in note_rows:
        notes.setdefault(row["idea_slug"], []).append(dict(row))
    records = []
    for row in idea_rows:
        record = dict(row)
        record["notes"] = notes.get(record["slug"], [])
        records.append(record)
    if record_id and not records:
        return {"ok": False, "reason": "record_not_found", "status": 404,
                "resource": "ideas", "id": record_id}
    return {"ok": True, "resource": "ideas", "id": record_id,
            "revision": records[0]["revision"] if record_id else None,
            "data": records[0] if record_id else {"records": records}}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "id", "slug"})
        return read(service, request)
    if operation not in {"create", "update", "archive", "restore", "add_note", "update_note", "delete_note"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "ideas", "operation": operation}
    service._check_fields(request, {"operation", "id", "expected_revision", "request_id", "data"})
    data = request.get("data") or {}
    if operation in {"create", "update"}:
        allowed = {"title", "type", "stage", "stage_code", "project_slug", "summary", "body", "recompute_summary", "cover"}
        required = {"title"} if operation == "create" else set()
    elif operation in {"archive", "restore"}:
        allowed, required = set(), set()
    elif operation == "add_note":
        allowed, required = {"text", "date"}, {"text"}
    else:
        allowed, required = {"text", "date", "note_id"}, {"note_id"}
    clean_object(data, allowed, required=required)
    if "recompute_summary" in data and type(data["recompute_summary"]) is not bool:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/recompute_summary", "message": "expected boolean"}])
    slug = str(request.get("id") or "").strip()
    note_id = None
    if operation in {"update", "archive", "restore", "add_note", "update_note", "delete_note"} and not slug:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/id", "message": "idea slug required"}])
    if operation in {"update_note", "delete_note"}:
        raw_note_id = data.get("note_id") if isinstance(data, dict) else None
        # Note IDs remain their original integer primary keys and are never re-keyed.
        note_id = request.get("note_id") or raw_note_id
        if type(note_id) is not int or note_id < 1:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/note_id", "message": "positive integer required"}])

    note_operation = operation in {"add_note", "update_note", "delete_note"}

    def load_revision(conn):
        if operation == "create":
            return None
        if note_operation and operation != "add_note":
            row = conn.execute("SELECT revision FROM idea_notes WHERE id=? AND idea_slug=?",
                               (note_id, slug)).fetchone()
        else:
            row = conn.execute("SELECT revision FROM ideas WHERE slug=?", (slug,)).fetchone()
        return int(row["revision"]) if row else None

    def apply(conn, revision, now_ts, now_iso):
        if operation == "create":
            title = text_field(data, "title", minimum=1, maximum=240)
            idea_slug = _slugify(title, "idea")
            if conn.execute("SELECT 1 FROM ideas WHERE slug=?", (idea_slug,)).fetchone():
                raise OperationFailure("record_conflict", 409, id=idea_slug,
                                       message="Use update with the existing stable slug.")
            stage = _stage(data)
            idea_type = _optional_text(data, "type", 200, default="待整理")
            body = _optional_text(data, "body", 20000, default="")
            summary = _optional_text(data, "summary", 150, default="")
            if not summary and body:
                summary = _summary(body)
            project_slug = _project_slug(service, conn, data.get("project_slug", ""))
            validate_idea_input(title, stage, body, summary, service.db.config)
            conn.execute(
                "INSERT INTO ideas(slug,title,type,stage,project_slug,summary,body,shelved,source,created_at,updated_at,revision,summary_source) "
                "VALUES(?,?,?,?,?,?,?,0,?,?,?,1,?)",
                (idea_slug, title, idea_type, stage, project_slug, summary, body,
                 source or "legacy", now_iso, now_iso, "derived" if not data.get("summary") and summary else "user"),
            )
            if "cover" in data:
                write_cover(service.db, conn, principal, "ideas", idea_slug, project_slug, data["cover"])
            fresh = conn.execute("SELECT * FROM ideas WHERE slug=?", (idea_slug,)).fetchone()
            return Mutation(idea_slug, 1, dict(fresh), event_kind="idea", event_slug=project_slug,
                            summary="记录想法：" + title, detail=idea_slug,
                            affected_pages=("ideas", "projects", "activity"))

        if note_operation:
            idea = conn.execute("SELECT slug,project_slug FROM ideas WHERE slug=?", (slug,)).fetchone()
            if idea is None:
                raise OperationFailure("record_not_found", 404, resource="ideas", id=slug)
            if operation == "add_note":
                note_text = text_field(data, "text", minimum=1, maximum=20000)
                note_date = _note_date(data.get("date"), now_iso[:10])
                cursor = conn.execute(
                    "INSERT INTO idea_notes(idea_slug,date,text,source,revision) VALUES(?,?,?,?,1)",
                    (slug, note_date, note_text, source or "legacy"),
                )
                created_id = int(cursor.lastrowid)
                conn.execute("UPDATE ideas SET updated_at=?,revision=revision+1 WHERE slug=?", (now_iso, slug))
                note = dict(conn.execute("SELECT * FROM idea_notes WHERE id=?", (created_id,)).fetchone())
                idea_revision = int(conn.execute("SELECT revision FROM ideas WHERE slug=?", (slug,)).fetchone()[0])
                note["idea_revision"] = idea_revision
                return Mutation(str(created_id), 1, note, event_kind="idea_note",
                                event_slug=idea["project_slug"], summary="补充想法笔记",
                                detail=slug + ":" + str(created_id),
                                affected_pages=("ideas", "projects", "activity"))
            note = conn.execute("SELECT * FROM idea_notes WHERE id=? AND idea_slug=?", (note_id, slug)).fetchone()
            if note is None:
                raise OperationFailure("record_not_found", 404, resource="idea_notes", id=note_id)
            if operation == "delete_note":
                note_revision = int(note["revision"]) + 1
                conn.execute("DELETE FROM idea_notes WHERE id=?", (note_id,))
                result = {"id": note_id, "idea_slug": slug, "deleted": True, "revision": note_revision}
                conn.execute("UPDATE ideas SET updated_at=?,revision=revision+1 WHERE slug=?", (now_iso, slug))
                note_changed = True
            else:
                changes = {}
                if "text" in data:
                    changes["text"] = text_field(data, "text", minimum=1, maximum=20000)
                if "date" in data:
                    changes["date"] = _note_date(data["date"], note["date"])
                if not changes:
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data", "message": "text or date required"}])
                note_changed = any(note[key] != value for key, value in changes.items())
                if note_changed:
                    columns = ",".join(key + "=?" for key in changes)
                    conn.execute("UPDATE idea_notes SET " + columns + ",revision=revision+1 WHERE id=?",
                                 [*changes.values(), note_id])
                    conn.execute("UPDATE ideas SET updated_at=?,revision=revision+1 WHERE slug=?", (now_iso, slug))
                result = dict(conn.execute("SELECT * FROM idea_notes WHERE id=?", (note_id,)).fetchone())
                result["idea_revision"] = int(conn.execute("SELECT revision FROM ideas WHERE slug=?", (slug,)).fetchone()[0])
            idea_revision = int(conn.execute("SELECT revision FROM ideas WHERE slug=?", (slug,)).fetchone()[0])
            if operation == "delete_note":
                result["idea_revision"] = idea_revision
            return Mutation(str(note_id), int(result["revision"]), result, changed=note_changed, event_kind="idea_note",
                            event_slug=idea["project_slug"], summary="删除想法笔记" if operation == "delete_note" else "更新想法笔记",
                            detail=slug + ":" + str(note_id),
                            affected_pages=("ideas", "projects", "activity"))

        row = conn.execute("SELECT * FROM ideas WHERE slug=?", (slug,)).fetchone()
        if row is None:
            raise OperationFailure("record_not_found", 404, resource="ideas", id=slug)
        old_revision = int(row["revision"])
        if operation in {"archive", "restore"}:
            target = int(operation == "archive")
            changed = int(row["shelved"]) != target
            if changed:
                conn.execute("UPDATE ideas SET shelved=?,updated_at=?,revision=? WHERE slug=? AND revision=?",
                             (target, now_iso, old_revision + 1, slug, old_revision))
        else:
            changes = {}
            if "title" in data:
                changes["title"] = text_field(data, "title", minimum=1, maximum=240)
            if "type" in data:
                changes["type"] = _optional_text(data, "type", 200)
            if "stage" in data or "stage_code" in data:
                changes["stage"] = _stage(data, current=row["stage"])
            if "project_slug" in data:
                changes["project_slug"] = _project_slug(service, conn, data["project_slug"])
            if "body" in data:
                changes["body"] = _optional_text(data, "body", 20000)
            if data.get("recompute_summary") is True:
                changes["summary"] = _summary(changes.get("body", row["body"]))
                changes["summary_source"] = "derived"
            elif "summary" in data:
                changes["summary"] = _optional_text(data, "summary", 150)
                changes["summary_source"] = "user"
            elif data.get("recompute_summary") not in (None, False):
                raise OperationFailure("validation_failed", 422,
                                       errors=[{"path": "/data/recompute_summary", "message": "expected boolean"}])
            validate_idea_input(changes.get("title", row["title"]), changes.get("stage", row["stage"]),
                                changes.get("body", row["body"]), changes.get("summary", row["summary"]),
                                service.db.config)
            cover_changed = False
            if "cover" in data:
                project = changes.get("project_slug", row["project_slug"])
                cover_changed = write_cover(service.db, conn, principal, "ideas", slug, project, data["cover"])
            changed = cover_changed or any(row[key] != value for key, value in changes.items())
            if changed:
                changes["updated_at"] = now_iso
                columns = ",".join(key + "=?" for key in changes)
                conn.execute("UPDATE ideas SET " + columns + ",revision=? WHERE slug=? AND revision=?",
                             [*changes.values(), old_revision + 1, slug, old_revision])
        new_revision = old_revision + 1 if changed else old_revision
        fresh = dict(conn.execute("SELECT * FROM ideas WHERE slug=?", (slug,)).fetchone())
        return Mutation(slug, new_revision, fresh, changed=changed, event_kind="idea",
                        event_slug=fresh.get("project_slug") or "",
                        summary={"update": "更新想法", "archive": "收起想法", "restore": "恢复想法"}[operation],
                        detail=slug, affected_pages=("ideas", "projects", "activity"))

    result = mutate(service, "ideas", operation, request, principal, source, actor_label,
                    load_revision, apply, create=operation == "create", event_kind="idea")
    if operation in {"add_note", "update_note", "delete_note"}:
        # A note changes its own revision; the idea revision is returned separately.
        result["idea_revision"] = result["data"].get("idea_revision", 0)
        result["revision"] = int(result["data"].get("revision", result["revision"]))
        result["resource_revision"] = result["revision"]
    return result


def _stage(data: dict[str, Any], current: str | None = None) -> str:
    try:
        return legacy_stage(data.get("stage", current), data.get("stage_code"),
                            default="idea" if current is None else "idea")
    except ValueError as exc:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/stage", "message": str(exc)}]) from exc


def _project_slug(service, conn, value: Any) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/project_slug", "message": "expected string"}])
    slug = service.db.resolve_project_slug(conn, value)
    if not slug:
        raise OperationFailure("record_not_found", 404, resource="projects", id=value)
    return slug


def _optional_text(data: dict[str, Any], key: str, maximum: int, default: str | None = None) -> str:
    if key not in data:
        return default or ""
    value = data[key]
    if not isinstance(value, str):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + key, "message": "expected string"}])
    value = value.strip()
    if len(value) > maximum:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + key, "message": "too long"}])
    return value


def _summary(body: str) -> str:
    plain = re.sub(r"[#>*`\-\[\]()!|]", " ", body)
    return re.sub(r"\s+", " ", plain).strip()[:140]


def _note_date(value: Any, fallback: str) -> str:
    if value is None:
        return fallback
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/date", "message": "expected YYYY-MM-DD"}])
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/date", "message": "invalid calendar date"}]) from exc
    return value
