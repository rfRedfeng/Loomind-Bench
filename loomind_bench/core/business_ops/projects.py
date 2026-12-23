"""Versioned project record and detail operations."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate, next_id
from loomind_bench.core.db import iso_from_ts
from loomind_bench.core.domain_codes import project_code
from loomind_bench.core.operations import OperationFailure
from loomind_bench.core.project_organization import (
    OrganizationError,
    merge_organization,
    validate_definition_targets,
)
from loomind_bench.core.validator import validate_progress_text


_JSON_COLUMNS = {
    "brief_refs": "brief_refs_json", "focus": "focus_json", "blocks": "blocks_json",
    "issues": "issues_json", "resources": "resources_json", "progress": "progress_json",
    "extra": "extra_json",
}
_SCALARS = {
    "name", "kind", "path", "status", "domain", "visibility", "deadline", "what",
    "doing", "next", "note", "parent", "is_main", "agent_claimable", "detail_type",
    "goal", "brief",
}


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    slug = str(request.get("slug") or request.get("id") or "").strip()
    if not slug:
        return {"ok": True, "resource": "projects", "data": {"records": service.db.list_projects()}}
    project = service.db.get_project(slug)
    if project is None:
        return {"ok": False, "reason": "record_not_found", "status": 404,
                "resource": "projects", "id": slug}
    return {"ok": True, "resource": "projects", "id": slug,
            "revision": project["revision"], "data": project}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "slug", "id"})
        return read(service, request)
    if operation == "progress":
        service._check_fields(request, {"operation", "slug", "text", "next_step",
                                        "expected_revision", "request_id"})
        return service._project_progress(request, principal, source, actor_label)
    if operation == "organization_update":
        service._check_fields(request, {"operation", "slug", "id", "expected_revision", "request_id", "data"})
        return _organization_update(service, request, principal, source, actor_label)
    if operation not in {"update", "detail_update", "detail_delete", "archive", "restore"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "projects", "operation": operation}
    allowed_top = {"operation", "slug", "id", "expected_revision", "request_id", "data"}
    service._check_fields(request, allowed_top)
    slug = str(request.get("slug") or request.get("id") or "").strip()
    if not slug:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/slug", "message": "required"}])
    data = request.get("data") or {}
    if not isinstance(data, dict):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data", "message": "expected object"}])
    if operation in {"archive", "restore"} and data:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data", "message": "must be omitted"}])
    allowed = ((_SCALARS | set(_JSON_COLUMNS)) if operation == "update" else
               {"blocks", "issues", "resources", "next"} if operation == "detail_update" else
               {"collection", "id"} if operation == "detail_delete" else set())
    clean_object(data, allowed)
    if operation == "detail_delete" and data.get("collection") not in {"issues", "resources"}:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/collection", "message": "expected issues or resources"}])
    if operation == "detail_delete" and not isinstance(data.get("id"), str):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/id", "message": "required string"}])
    if operation == "update" and ("doing" in data or "next" in data):
        # Progress has its own validation and claim semantics; detail updates use next.
        raise OperationFailure("invalid_operation", 422,
                               message="Use progress for doing/next updates.")
    if operation == "detail_update" and not data:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data", "message": "at least one field is required"}])

    def load_revision(conn):
        row = conn.execute("SELECT revision FROM projects WHERE slug=?", (slug,)).fetchone()
        return int(row["revision"]) if row else None

    def apply(conn, revision, now_ts, now_iso):
        row = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
        if row is None:
            raise OperationFailure("record_not_found", 404, resource="projects", id=slug)
        _check_claim(conn, principal, slug, now_ts)
        try:
            archived = bool(json.loads(row["extra_json"] or "{}").get("archived"))
        except (TypeError, json.JSONDecodeError, AttributeError):
            archived = False
        if archived and operation not in {"restore"}:
            raise OperationFailure("project_archived", 409, resource="projects", id=slug)
        old_revision = int(row["revision"])
        changes: dict[str, Any] = {}
        if operation == "update":
            for key, value in data.items():
                column = _JSON_COLUMNS.get(key, key)
                if key in _JSON_COLUMNS:
                    expected_type = list if key in {"brief_refs", "issues", "resources", "progress"} else dict
                    if not isinstance(value, expected_type):
                        raise OperationFailure("validation_failed", 422,
                                               errors=[{"path": "/data/" + key,
                                                        "message": "expected " + ("array" if expected_type is list else "object")}])
                    if key == "extra":
                        if "organization" in value:
                            raise OperationFailure(
                                "validation_failed", 422,
                                errors=[{"path": "/data/extra/organization",
                                         "message": "组织规则只能通过 organization_update 修改"}],
                            )
                        try:
                            old_extra = json.loads(row["extra_json"] or "{}")
                        except (TypeError, json.JSONDecodeError):
                            old_extra = {}
                        if not isinstance(old_extra, dict):
                            old_extra = {}
                        merged = dict(old_extra)
                        merged.update(value)
                        # Organization rules and archive state are managed separately.
                        for managed in ("organization", "archived"):
                            if managed in old_extra and managed not in value:
                                merged[managed] = old_extra[managed]
                        value = merged
                    value = json.dumps(value, ensure_ascii=False)
                if key in {"is_main", "agent_claimable"}:
                    if type(value) is not bool:
                        raise OperationFailure("validation_failed", 422,
                                               errors=[{"path": "/data/" + key,
                                                        "message": "expected boolean"}])
                    value = int(value)
                elif key in _SCALARS and not isinstance(value, str):
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/" + key,
                                                    "message": "expected string"}])
                if key == "status" and project_code(value) is None:
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/status", "message": "unknown project status"}])
                changes[column] = value
        elif operation == "detail_update":
            blocks = json.loads(row["blocks_json"] or "{}")
            issues = json.loads(row["issues_json"] or "[]")
            resources = json.loads(row["resources_json"] or "[]")
            if "blocks" in data:
                if not isinstance(data["blocks"], dict):
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/blocks", "message": "expected object"}])
                blocks.update(data["blocks"])
                changes["blocks_json"] = json.dumps(blocks, ensure_ascii=False)
            for field, items, prefix in (("issues", issues, "issue"), ("resources", resources, "resource")):
                if field not in data:
                    continue
                incoming = data[field]
                if not isinstance(incoming, list) or any(not isinstance(item, dict) for item in incoming):
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/" + field,
                                                    "message": "expected array of objects"}])
                stored = {str(item.get("id")): dict(item) for item in items if item.get("id")}
                for item in incoming:
                    item_id = str(item.get("id") or "")
                    if not item_id:
                        comparable = {key: value for key, value in item.items() if key != "id"}
                        duplicate = next((stored_id for stored_id, stored_item in stored.items()
                                          if {key: value for key, value in stored_item.items() if key != "id"}
                                          == comparable), None)
                        if duplicate:
                            continue
                    if item_id and item_id not in stored:
                        raise OperationFailure("record_not_found", 404,
                                               resource="projects." + field, id=item_id)
                    if not item_id:
                        item_id = next_id(conn, "projects." + field + ":" + slug, prefix,
                                          stored.keys())
                    merged = dict(stored.get(item_id, {}))
                    merged.update(item)
                    merged["id"] = item_id
                    stored[item_id] = merged
                changes[field + "_json"] = json.dumps(list(stored.values()), ensure_ascii=False)
            if "next" in data:
                if not isinstance(data["next"], str):
                    raise OperationFailure("validation_failed", 422,
                                           errors=[{"path": "/data/next", "message": "expected string"}])
                validate_progress_text("更新项目详情", service.db.config, data["next"])
                changes["next"] = data["next"].strip()
        elif operation == "detail_delete":
            collection = data["collection"]
            column = collection + "_json"
            items = json.loads(row[column] or "[]")
            remaining = [item for item in items if str(item.get("id")) != data["id"]]
            if len(remaining) == len(items):
                raise OperationFailure("record_not_found", 404,
                                       resource="projects." + collection, id=data["id"])
            changes[column] = json.dumps(remaining, ensure_ascii=False)
        elif operation in {"archive", "restore"}:
            extra = json.loads(row["extra_json"] or "{}")
            target = operation == "archive"
            if bool(extra.get("archived")) == target:
                return Mutation(slug, old_revision, _project_data(row), changed=False)
            extra["archived"] = target
            changes["extra_json"] = json.dumps(extra, ensure_ascii=False)
            if target:
                claim = conn.execute("SELECT note FROM claims WHERE slug=?", (slug,)).fetchone()
                if claim:
                    service.db._bump_claim_revision(conn, slug)
                    conn.execute("DELETE FROM claims WHERE slug=?", (slug,))
                    conn.execute(
                        "INSERT INTO events(slug,kind,actor,summary,detail,created_at,created_ts,source,actor_label) "
                        "VALUES(?,'release',?,?,?,?,?,?,?)",
                        (slug, principal.principal_id, "归档项目时释放认领", claim["note"],
                         now_iso, now_ts, source, actor_label),
                    )

        changed = any(row[key] != value for key, value in changes.items())
        new_revision = old_revision + 1 if changed else old_revision
        if changed:
            changes["updated_at"] = now_iso
            assignments = ",".join(key + "=?" for key in changes)
            conn.execute("UPDATE projects SET " + assignments + ",revision=? WHERE slug=? AND revision=?",
                         [*changes.values(), new_revision, slug, old_revision])
        fresh = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
        event_kind = "project_archive" if operation == "archive" else "project_restore" if operation == "restore" else "project_detail"
        summary = {"update": "更新项目字段", "detail_update": "更新项目详情",
                   "detail_delete": "删除项目详情项", "archive": "归档项目", "restore": "恢复项目"}[operation]
        output_data = _project_data(fresh)
        if operation == "detail_delete":
            output_data["deleted"] = {"collection": data["collection"], "id": data["id"]}
        return Mutation(slug, new_revision, output_data, changed=changed,
                        event_kind=event_kind, event_slug=slug, summary=summary,
                        detail=",".join(data.keys()),
                        affected_pages=("overview", "projects", "calendar", "activity"))

    return mutate(service, "projects", operation, request, principal, source, actor_label,
                  load_revision, apply, event_kind="project_detail")


def _organization_paths(service) -> tuple[Path, Path]:
    page_store = getattr(service, "page_store", None)
    pages_dir = getattr(page_store, "pages_dir", None)
    if pages_dir is not None:
        pages_path = Path(pages_dir)
        return pages_path, pages_path.parent / "datasets"
    config = getattr(getattr(service, "db", None), "config", None)
    config_file = getattr(config, "config_file", None)
    if config_file:
        instance = Path(config_file).parent
        return instance / "pages", instance / "datasets"
    return Path("instance/pages"), Path("instance/datasets")


def _organization_update(service, request: dict[str, Any], principal, source: str, actor_label: str) -> dict[str, Any]:
    slug = str(request.get("slug") or request.get("id") or "").strip()
    if not slug:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/slug", "message": "required"}])
    if not (
        principal.allows("write", "projects")
        or principal.allows("write", f"project:{slug}")
    ):
        raise OperationFailure("forbidden", 403, resource="projects", operation="organization_update", id=slug)
    data = request.get("data")
    if not isinstance(data, dict):
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data", "message": "expected object"}])
    if set(data) == {"organization"}:
        data = data["organization"]
        if not isinstance(data, dict):
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/organization", "message": "expected object"}])
    request_id = service._require_request_id(request)
    request_hash = service._request_hash("projects", "organization_update", request)
    pages_dir, datasets_dir = _organization_paths(service)
    now_ts = time.time()
    now_iso = iso_from_ts(now_ts)
    changed = False
    result: dict[str, Any]
    with service.db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            prior = service._receipt(conn, principal.principal_id, request_id, request_hash)
            if prior is not None:
                conn.execute("ROLLBACK")
                return prior
            row = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
            current_revision = int(row["revision"]) if row is not None else None
            expected = request.get("expected_revision")
            if type(expected) is not int:
                raise OperationFailure("revision_required", 422, current_revision=current_revision)
            if row is None:
                raise OperationFailure("record_not_found", 404, resource="projects", id=slug)
            if expected != current_revision:
                old_extra_probe: Any = {}
                try:
                    old_extra_probe = json.loads(row["extra_json"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    pass
                org_probe = old_extra_probe.get("organization") if isinstance(old_extra_probe, dict) else None
                org_rev_probe = org_probe.get("revision") if isinstance(org_probe, dict) else None
                raise OperationFailure(
                    "revision_conflict", 409,
                    current_revision=current_revision,
                    organization_revision=org_rev_probe,
                )
            _check_claim(conn, principal, slug, now_ts)
            try:
                old_extra = json.loads(row["extra_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                old_extra = {}
            if not isinstance(old_extra, dict):
                old_extra = {}
            if old_extra.get("archived"):
                raise OperationFailure("project_archived", 409, resource="projects", id=slug)
            old_org = old_extra.get("organization")
            previous = old_org if isinstance(old_org, dict) else None
            try:
                new_org, changed = merge_organization(previous, data, project_slug=slug)
                validate_definition_targets(
                    new_org, project_slug=slug, pages_dir=pages_dir, datasets_dir=datasets_dir,
                )
            except OrganizationError as exc:
                raise OperationFailure(exc.reason, exc.status, **exc.details) from exc

            event_id = None
            new_project_revision = current_revision
            if changed:
                new_extra = dict(old_extra)
                new_extra["organization"] = new_org
                new_project_revision = current_revision + 1
                cursor = conn.execute(
                    "UPDATE projects SET extra_json=?, updated_at=?, revision=? "
                    "WHERE slug=? AND revision=?",
                    (json.dumps(new_extra, ensure_ascii=False), now_iso,
                     new_project_revision, slug, current_revision),
                )
                if cursor.rowcount != 1:
                    raise OperationFailure("revision_conflict", 409, current_revision=current_revision)
                cursor = conn.execute(
                    "INSERT INTO events (slug,kind,actor,summary,detail,created_at,created_ts,source,actor_label) "
                    "VALUES (?,'project_detail',?,?,?,?,?,?,?)",
                    (slug, principal.principal_id, "更新项目组织规则",
                     f"organization_revision={new_org['revision']},areas={len(new_org['areas'])}",
                     now_iso, now_ts, source, actor_label),
                )
                event_id = int(cursor.lastrowid)
            fresh = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
            output_data = _project_data(fresh)
            result = {
                "ok": True,
                "resource": "projects",
                "id": slug,
                "revision": new_project_revision,
                "resource_revision": new_project_revision,
                "data": output_data,
                "organization": new_org,
                "organization_revision": new_org["revision"],
                "rules_version": new_org["revision"],
                "changed": changed,
                "effects": ([{"resource": "events", "id": str(event_id)}] if event_id else []),
                "affected_pages": ["overview", "projects", "calendar", "activity"],
                "duplicate": False,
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
        service.db._publish("projects", result)
    return result


def _check_claim(conn, principal, slug: str, now_ts: float) -> None:
    conn.execute("DELETE FROM claims WHERE expires_at<=?", (now_ts,))
    claim = conn.execute("SELECT principal_id,claimed_by FROM claims WHERE slug=?", (slug,)).fetchone()
    if principal.kind == "agent" and (claim is None or claim["principal_id"] != principal.principal_id):
        raise OperationFailure("claim_required", 403, resource="projects", id=slug)
    if claim and claim["principal_id"] and claim["principal_id"] != principal.principal_id:
        raise OperationFailure("held_by_other", 409, resource="projects", id=slug)
    if claim and not claim["principal_id"] and principal.kind == "agent":
        raise OperationFailure("claim_required", 403, resource="projects", id=slug)
    if (claim and not claim["principal_id"] and principal.kind == "human"
            and claim["claimed_by"] not in {"web", "workspace-user"}):
        raise OperationFailure("held_by_other", 409, resource="projects", id=slug)


def _project_data(row) -> dict[str, Any]:
    data = dict(row)
    for field, column, default in (
        ("brief_refs", "brief_refs_json", []), ("focus", "focus_json", {}),
        ("blocks", "blocks_json", {}), ("issues", "issues_json", []),
        ("resources", "resources_json", []), ("progress", "progress_json", []),
        ("extra", "extra_json", {}),
    ):
        try:
            data[field] = json.loads(data.pop(column) or json.dumps(default))
        except (TypeError, json.JSONDecodeError):
            data[field] = default
    data["is_main"] = bool(data["is_main"])
    data["agent_claimable"] = bool(data["agent_claimable"])
    return data
