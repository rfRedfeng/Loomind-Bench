"""Decision records with explicit open, resolved and withdrawn transitions."""
from __future__ import annotations

import json
from typing import Any

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate, next_id, text_field
from loomind_bench.core.operations import OperationFailure
from loomind_bench.core.identity import can_confirm
from loomind_bench.core.validator import validate_decision_input


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    record_id = request.get("id")
    with service.db._connect() as conn:
        if record_id:
            row = conn.execute("SELECT * FROM decisions WHERE id=?", (record_id,)).fetchone()
            rows = [row] if row else []
        else:
            filters, params = [], []
            status = request.get("status")
            project_slug = request.get("project_slug") or request.get("slug")
            if status:
                filters.append("status=?")
                params.append(status)
            if project_slug:
                filters.append("project_slug=?")
                params.append(project_slug)
            where = " WHERE " + " AND ".join(filters) if filters else ""
            rows = conn.execute("SELECT * FROM decisions" + where +
                                " ORDER BY status ASC,blocking DESC,created_at DESC", params).fetchall()
    records = [_record(row) for row in rows]
    if record_id and not records:
        return {"ok": False, "reason": "record_not_found", "status": 404,
                "resource": "decisions", "id": record_id}
    return {"ok": True, "resource": "decisions", "id": record_id,
            "revision": records[0]["revision"] if record_id else None,
            "data": records[0] if record_id else {"records": records}}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "id", "status", "project_slug", "slug"})
        return read(service, request)
    if operation not in {"create", "update", "resolve", "reopen", "withdraw"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "decisions", "operation": operation}
    service._check_fields(request, {"operation", "id", "expected_revision", "request_id", "data"})
    record_id = str(request.get("id") or "").strip()
    data = request.get("data") or {}
    fields = {
        "create": {"question", "options", "project_slug", "evidence", "impact", "blocking"},
        "update": {"question", "options", "evidence", "impact", "blocking"},
        "resolve": {"resolution", "confirmation"},
        "reopen": set(),
        "withdraw": {"reason"},
    }[operation]
    clean_object(data, fields, required=( {"question", "options", "project_slug"} if operation == "create" else
                                         {"resolution", "confirmation"} if operation == "resolve" else
                                         {"reason"} if operation == "withdraw" else set()))
    if operation != "create" and not record_id:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/id", "message": "required"}])

    def load_revision(conn):
        if operation == "create":
            return None
        row = conn.execute("SELECT revision FROM decisions WHERE id=?", (record_id,)).fetchone()
        return int(row["revision"]) if row else None

    def apply(conn, revision, now_ts, now_iso):
        if operation == "create":
            question = text_field(data, "question", minimum=1, maximum=2000)
            options = data.get("options")
            if not isinstance(options, list) or not options or any(not isinstance(item, str) or not item.strip() for item in options):
                raise OperationFailure("validation_failed", 422,
                                       errors=[{"path": "/data/options", "message": "expected non-empty string array"}])
            project_ref = text_field(data, "project_slug", minimum=1, maximum=128)
            project_slug = service.db.resolve_project_slug(conn, project_ref)
            if not project_slug:
                raise OperationFailure("record_not_found", 404, resource="projects", id=project_ref)
            evidence = _optional_text(data, "evidence", 10000)
            impact = _optional_text(data, "impact", 10000)
            blocking = _boolean(data, "blocking", False)
            clean_options = [item.strip() for item in options]
            validate_decision_input(question, clean_options, evidence, impact, service.db.config)
            did = next_id(conn, "decisions", "decision",
                          (r[0] for r in conn.execute("SELECT id FROM decisions")))
            conn.execute(
                "INSERT INTO decisions(id,project_slug,project_label,question,options_json,evidence,impact,blocking,status,resolution,created_at,closed_at,revision) "
                "VALUES(?,?,?,?,?,?,?,?,'open','',?,'',1)",
                (did, project_slug, project_ref, question,
                 json.dumps(clean_options, ensure_ascii=False),
                 evidence, impact, int(blocking), now_iso),
            )
            row = conn.execute("SELECT * FROM decisions WHERE id=?", (did,)).fetchone()
            return Mutation(did, 1, _record(row), event_kind="decision",
                            event_slug=project_slug, summary="新增待决：" + question,
                            detail=did, affected_pages=("overview", "projects", "activity"))

        row = conn.execute("SELECT * FROM decisions WHERE id=?", (record_id,)).fetchone()
        if row is None:
            raise OperationFailure("record_not_found", 404, resource="decisions", id=record_id)
        old_revision = int(row["revision"])
        status = row["status"]
        if operation == "update":
            if status != "open":
                raise OperationFailure("invalid_transition", 409, status=status,
                                       message="Reopen a decision before editing it.")
            changes = {}
            for key in ("question", "evidence", "impact"):
                if key in data:
                    changes[key] = text_field(data, key, minimum=1 if key == "question" else 0,
                                              maximum=10000)
            if "options" in data:
                opts = data["options"]
                if not isinstance(opts, list) or not opts or any(not isinstance(item, str) or not item.strip() for item in opts):
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/options", "message": "expected non-empty string array"}])
                changes["options_json"] = json.dumps([item.strip() for item in opts], ensure_ascii=False)
            if "blocking" in data:
                changes["blocking"] = int(_boolean(data, "blocking", False))
            if not changes:
                raise OperationFailure("validation_failed", 422,
                                       errors=[{"path": "/data", "message": "at least one field is required"}])
            final_options = json.loads(changes.get("options_json", row["options_json"]) or "[]")
            validate_decision_input(changes.get("question", row["question"]), final_options,
                                    changes.get("evidence", row["evidence"]),
                                    changes.get("impact", row["impact"]), service.db.config)
        elif operation == "resolve":
            if status != "open":
                raise OperationFailure("invalid_transition", 409, status=status)
            resolution = text_field(data, "resolution", minimum=1, maximum=10000)
            confirmation = text_field(data, "confirmation", minimum=1, maximum=10000)
            changes = {"status": "resolved", "resolution": resolution,
                       "resolution_evidence": confirmation, "closed_at": now_iso}
            event_detail = "依据：" + confirmation
        elif operation == "withdraw":
            if status != "open":
                raise OperationFailure("invalid_transition", 409, status=status)
            reason = text_field(data, "reason", minimum=1, maximum=10000)
            changes = {"status": "withdrawn", "resolution": reason,
                       "resolution_evidence": "", "closed_at": now_iso}
            event_detail = reason
        else:  # reopen
            if status == "resolved" and not can_confirm(principal):
                raise OperationFailure("human_confirmation_required", 403, resource="decisions")
            if status not in {"resolved", "withdrawn"}:
                raise OperationFailure("invalid_transition", 409, status=status)
            changes = {"status": "open", "resolution": "",
                       "resolution_evidence": "", "closed_at": ""}
            event_detail = row["resolution"] or ""
        if operation == "update":
            event_detail = ",".join(data.keys())
        changed = any(row[key] != value for key, value in changes.items())
        new_revision = old_revision + 1 if changed else old_revision
        if changed:
            sets = ",".join(key + "=?" for key in changes)
            conn.execute("UPDATE decisions SET " + sets + ",revision=? WHERE id=? AND revision=?",
                         [*changes.values(), new_revision, record_id, old_revision])
        fresh = conn.execute("SELECT * FROM decisions WHERE id=?", (record_id,)).fetchone()
        return Mutation(record_id, new_revision, _record(fresh), changed=changed,
                        event_kind="decision", event_slug=row["project_slug"],
                        summary={"update": "更新待决", "resolve": "确认决策", "reopen": "重新打开决策",
                                 "withdraw": "撤回待决"}[operation],
                        detail=event_detail, affected_pages=("overview", "projects", "activity"))

    return mutate(service, "decisions", operation, request, principal, source, actor_label,
                  load_revision, apply, create=operation == "create", event_kind="decision")


def _record(row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["options"] = json.loads(data.pop("options_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        data["options"] = []
    data["blocking"] = bool(data["blocking"])
    return data


def _optional_text(data: dict[str, Any], key: str, maximum: int) -> str:
    if key not in data:
        return ""
    value = data[key]
    if not isinstance(value, str) or len(value) > maximum:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + key, "message": "expected string"}])
    return value.strip()


def _boolean(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if type(value) is not bool:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/" + key, "message": "expected boolean"}])
    return value
