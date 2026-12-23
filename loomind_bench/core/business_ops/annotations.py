"""Human feedback annotations attached to versioned source records.

Annotations are intentionally stored outside page definitions and outside
source records.  They are keyed by project, source record and principal so a
source update, page rebuild, export, or restart never overwrites a note or a
flag.  Reads resolve visibility and source freshness dynamically from the
current permission context and dataset contents.

Stable storage invariants:

* one row per ``(project_slug, source_resource, record_id, author_id)``
* ``revision`` increments only when flagged/note actually changes
* source identity is anchored on the record's immutable ``created_at`` and
  revision at write time; if the record is deleted or replaced (different
  created_at) the annotation is marked invalid instead of re-associating
* public reads never return source bodies beyond the bounded compact snippet
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from loomind_bench.core.business_ops.common import Mutation, mutate
from loomind_bench.core.datasets import DatasetError, parse_dataset_id
from loomind_bench.core.operations import OperationFailure
from loomind_bench.core.project_organization import PROJECT_SLUG_RE

RESOURCE = "annotations"
MAX_NOTE_LENGTH = 4000
_LOCATOR_KEYS = {"project_slug", "slug", "resource", "source_resource", "record_id", "source_id"}
_MUTATION_DATA_KEYS = {
    "flag": _LOCATOR_KEYS | {"note"},
    "unflag": _LOCATOR_KEYS,
    "note": _LOCATOR_KEYS | {"note"},
    "update": _LOCATOR_KEYS | {"flagged", "note"},
}
_READ_TOP_FIELDS = {
    "operation", "collection", "id", "slug", "status", "project_slug", "data",
    "source_resource", "record_id", "author_id", "include_cleared", "include_inactive",
}
_MUTATION_TOP_FIELDS = {
    "operation", "request_id", "expected_revision", "id", "data", "project_slug", "slug",
    "source_resource", "record_id", "note", "flagged",
}


def annotation_id(project_slug: str, source_resource: str, record_id: str, author_id: str) -> str:
    key = "\x00".join((project_slug or "", source_resource, record_id, author_id))
    return "ann-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _fingerprint(source_resource: str, record_id: str, created_at: str) -> str:
    raw = "\x00".join((source_resource, record_id, created_at or ""))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _project_visible(principal, slug: str) -> bool:
    return bool(
        slug
        and (
            principal.allows("read", "projects")
            or principal.allows("read", f"project:{slug}")
        )
    )


def _validation_error(message: str, *, field: str = "data") -> OperationFailure:
    return OperationFailure(
        "validation_failed", 422,
        errors=[{"path": f"/{field}", "message": message}],
    )


def _parse_locator_string(value: Any, field: str, *, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise _validation_error("expected string", field=field)
    value = value.strip()
    if required and not value:
        raise _validation_error("required", field=field)
    if len(value) > 128:
        raise _validation_error("too long", field=field)
    return value


def _validate_dataset_resource(source_resource: str) -> str:
    if not isinstance(source_resource, str) or not source_resource.startswith("dataset."):
        raise _validation_error("仅支持 dataset.<id> 来源", field="source_resource")
    try:
        return parse_dataset_id(source_resource)
    except DatasetError as exc:
        raise OperationFailure(exc.reason, exc.status, **exc.details) from exc


def _dataset_desc(service, dataset_id: str) -> dict[str, Any]:
    try:
        return service._dataset_store().describe(dataset_id)
    except DatasetError as exc:
        raise OperationFailure(exc.reason, exc.status, **exc.details) from exc


def _dataset_record(service, principal, resource: str, record_id: str) -> dict[str, Any]:
    dataset_id = _validate_dataset_resource(resource)
    try:
        response = service._dataset_store().read(
            dataset_id, record_id=record_id, view="compact", principal=principal,
        )
    except DatasetError as exc:
        raise OperationFailure(exc.reason, exc.status, **exc.details) from exc
    data = response.get("data")
    if not isinstance(data, dict):
        raise OperationFailure("source_unavailable", 503, resource=resource, id=record_id)
    return data


def _read_source_for_write(service, principal, project_slug: str, source_resource: str,
                           record_id: str) -> dict[str, Any]:
    dataset_id = _validate_dataset_resource(source_resource)
    if not principal.allows("read", source_resource):
        raise OperationFailure("forbidden", 403, resource=source_resource)
    desc = _dataset_desc(service, dataset_id)
    dataset_project = str(desc.get("project_slug") or "")
    if project_slug and dataset_project != project_slug:
        raise OperationFailure(
            "project_mismatch", 403, resource=RESOURCE,
            project_slug=project_slug, source_resource=source_resource,
        )
    effective_project = project_slug or dataset_project
    if effective_project and not PROJECT_SLUG_RE.fullmatch(effective_project):
        raise _validation_error("无效项目 slug", field="project_slug")
    if effective_project:
        if service.db.get_project(effective_project) is None:
            raise OperationFailure("project_not_found", 404, resource="projects", id=effective_project)
        if not _project_visible(principal, effective_project):
            raise OperationFailure("forbidden", 403, resource=RESOURCE, project_slug=effective_project)
    try:
        live = _dataset_record(service, principal, source_resource, record_id)
    except OperationFailure as exc:
        if exc.reason == "record_not_found":
            raise OperationFailure(
                "source_record_not_found", 404, resource=source_resource, id=record_id,
            ) from exc
        if exc.reason in ("resource_not_found", "dataset_not_found", "not_found"):
            raise OperationFailure("source_not_found", 404, resource=source_resource) from exc
        raise
    return {
        "project_slug": effective_project,
        "dataset_id": dataset_id,
        "desc": desc,
        "live": live,
        "source_revision": int(live.get("revision") or 1),
        "source_created_at": str(live.get("created_at") or ""),
        "source_fingerprint": _fingerprint(source_resource, record_id, str(live.get("created_at") or "")),
        "source_title": str(live.get("title") or "")[:500],
    }


def _fetch_row(conn, project_slug: str, source_resource: str, record_id: str, author_id: str):
    return conn.execute(
        "SELECT * FROM annotations WHERE project_slug=? AND source_resource=? "
        "AND record_id=? AND author_id=?",
        (project_slug, source_resource, record_id, author_id),
    ).fetchone()


def _get_desc_cached(service, cache: dict[str, Any], resource: str) -> tuple[Optional[dict[str, Any]], str]:
    key = ("desc", resource)
    if key in cache:
        return cache[key]
    try:
        dataset_id = _validate_dataset_resource(resource)
        desc = service._dataset_store().describe(dataset_id)
        result = (desc, "ok")
    except OperationFailure as exc:
        result = (None, "missing" if exc.reason in (
            "resource_not_found", "dataset_not_found", "not_found",
        ) else "error")
    except DatasetError as exc:
        result = (None, "missing" if exc.reason in (
            "resource_not_found", "dataset_not_found", "not_found",
        ) else "error")
    cache[key] = result
    return result


def _get_record_cached(service, principal, cache: dict[str, Any], resource: str,
                       record_id: str) -> tuple[Optional[dict[str, Any]], str]:
    key = ("record", resource, record_id)
    if key in cache:
        return cache[key]
    try:
        dataset_id = _validate_dataset_resource(resource)
        response = service._dataset_store().read(
            dataset_id, record_id=record_id, view="compact", principal=principal,
        )
        data = response.get("data")
        result = (data, "ok") if isinstance(data, dict) else (None, "unavailable")
    except OperationFailure as exc:
        reason = "record_not_found" if exc.reason == "record_not_found" else "unavailable"
        result = (None, reason)
    except DatasetError as exc:
        if exc.reason == "record_not_found":
            reason = "record_not_found"
        elif exc.reason in ("resource_not_found", "dataset_not_found", "not_found"):
            reason = "dataset_missing"
        else:
            reason = "unavailable"
        result = (None, reason)
    cache[key] = result
    return result


def _public_row(service, principal, row: dict[str, Any], cache: dict[str, Any]) -> Optional[dict[str, Any]]:
    resource = str(row["source_resource"])
    record_id = str(row["record_id"])
    project_slug = str(row.get("project_slug") or "")
    desc, desc_state = _get_desc_cached(service, cache, resource)
    dataset_project = str(desc.get("project_slug") or "") if desc else ""
    if project_slug and dataset_project and dataset_project != project_slug:
        desc, desc_state = None, "moved"
    elif not project_slug and dataset_project and not _project_visible(principal, dataset_project):
        return None

    status = "unavailable"
    live: Optional[dict[str, Any]] = None
    if desc is None:
        status = "unavailable"
    else:
        live, record_state = _get_record_cached(service, principal, cache, resource, record_id)
        if live is None:
            if record_state == "record_not_found":
                status = "missing"
            elif record_state == "dataset_missing":
                status = "unavailable"
            else:
                status = "unavailable"
        else:
            stored_created = str(row.get("source_created_at") or "")
            live_created = str(live.get("created_at") or "")
            stored_fp = str(row.get("source_fingerprint") or "")
            live_fp = _fingerprint(resource, record_id, live_created)
            if stored_created and live_created and stored_created != live_created:
                status = "replaced"
            elif stored_fp and stored_fp != live_fp:
                status = "replaced"
            else:
                status = "active"

    stored_revision = int(row.get("source_revision") or 0)
    stored_title = str(row.get("source_title") or "") or None
    valid = status == "active"
    current_revision: Optional[int] = None
    version_changed = False
    title: Optional[str] = None
    snippet: Optional[str] = None
    if valid and live is not None:
        current_revision = int(live.get("revision") or row.get("source_revision") or 0)
        version_changed = current_revision != stored_revision
        title = live.get("title")
        if title is not None:
            title = str(title)
        snippet = str(live.get("snippet") or "")
    elif status in ("missing", "unavailable") and desc_state != "moved":
        title = stored_title

    ann_id = annotation_id(project_slug, resource, record_id, str(row["author_id"]))
    source: dict[str, Any] = {
        "resource": resource,
        "record_id": record_id,
        "id": record_id,
        "revision": stored_revision,
        "stored_revision": stored_revision,
        "current_revision": current_revision,
        "version_changed": version_changed,
        "status": status,
        "valid": valid,
        "title": title,
        "snippet": snippet,
    }
    return {
        "id": ann_id,
        "project_slug": project_slug,
        "source_resource": resource,
        "record_id": record_id,
        "source_status": status,
        "valid": valid,
        "stale": not valid,
        "version_changed": version_changed,
        "location": {
            "project_slug": project_slug,
            "source_resource": resource,
            "record_id": record_id,
        },
        "source": source,
        "author_id": str(row["author_id"]),
        "author_label": str(row.get("author_label") or row["author_id"]),
        "flagged": bool(row.get("flagged")),
        "note": str(row.get("note") or ""),
        "revision": int(row.get("revision") or 1),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _read(service, request: dict[str, Any], principal) -> dict[str, Any]:
    if not principal.allows("read", RESOURCE):
        raise OperationFailure("forbidden", 403, resource=RESOURCE)
    service._check_fields(request, _READ_TOP_FIELDS)
    data = request.get("data")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise _validation_error("expected object")

    def param(name: str, default: Any = None) -> Any:
        if name in data:
            return data[name]
        if name in request:
            return request[name]
        return default

    project_slug = param("project_slug") or param("slug") or ""
    source_resource = param("source_resource") or param("resource") or ""
    record_id = param("record_id") or param("source_id") or ""
    author_id = param("author_id") or ""
    include_cleared = param("include_cleared", False)
    include_inactive = param("include_inactive", True)
    if not isinstance(include_cleared, bool):
        raise _validation_error("include_cleared 必须为布尔值", field="include_cleared")
    if not isinstance(include_inactive, bool):
        raise _validation_error("include_inactive 必须为布尔值", field="include_inactive")

    project_slug = _parse_locator_string(project_slug, "project_slug", required=False)
    source_resource = _parse_locator_string(source_resource, "source_resource", required=False)
    record_id = _parse_locator_string(record_id, "record_id", required=False)
    author_id = _parse_locator_string(author_id, "author_id", required=False)

    annotation_id_filter = ""
    raw_id = request.get("id")
    if isinstance(raw_id, str) and raw_id.startswith("ann-"):
        annotation_id_filter = raw_id
    elif raw_id and not record_id:
        record_id = _parse_locator_string(raw_id, "record_id", required=False)

    if project_slug and not _project_visible(principal, project_slug):
        raise OperationFailure("forbidden", 403, resource=RESOURCE, project_slug=project_slug)
    if source_resource:
        _validate_dataset_resource(source_resource)
        if not principal.allows("read", source_resource):
            raise OperationFailure("forbidden", 403, resource=source_resource)

    sources = data.get("sources")
    source_filters: Optional[dict[str, Optional[set[str]]]] = None
    if sources is not None:
        if not isinstance(sources, list):
            raise _validation_error("sources 必须是数组", field="data/sources")
        source_filters = {}
        for idx, item in enumerate(sources):
            if not isinstance(item, dict):
                raise _validation_error("来源项必须是对象", field=f"data/sources/{idx}")
            entry_resource = item.get("source_resource") or item.get("resource")
            if not isinstance(entry_resource, str) or not entry_resource:
                raise _validation_error("来源 resource 必填", field=f"data/sources/{idx}/resource")
            _validate_dataset_resource(entry_resource)
            if not principal.allows("read", entry_resource):
                raise OperationFailure("forbidden", 403, resource=entry_resource)
            ids = item.get("record_ids")
            id_set: Optional[set[str]] = None
            if ids is not None:
                if not isinstance(ids, list) or any(not isinstance(v, str) or not v for v in ids):
                    raise _validation_error("record_ids 必须是非空字符串数组",
                                           field=f"data/sources/{idx}/record_ids")
                id_set = set(ids)
            source_filters[entry_resource] = id_set

    record_ids_filter: Optional[set[str]] = None
    raw_record_ids = data.get("record_ids")
    if raw_record_ids is not None:
        if (not isinstance(raw_record_ids, list)
                or any(not isinstance(v, str) or not v for v in raw_record_ids)):
            raise _validation_error("record_ids 必须是非空字符串数组", field="data/record_ids")
        record_ids_filter = set(raw_record_ids)

    clauses: list[str] = []
    params: list[Any] = []
    if project_slug:
        clauses.append("project_slug=?")
        params.append(project_slug)
    if source_resource:
        clauses.append("source_resource=?")
        params.append(source_resource)
    if record_id:
        clauses.append("record_id=?")
        params.append(record_id)
    if author_id:
        clauses.append("author_id=?")
        params.append(author_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with service.db._connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM annotations" + where + " ORDER BY updated_at DESC, id DESC"
            if False else
            "SELECT * FROM annotations" + where + " ORDER BY updated_at DESC",
            params,
        ).fetchall()]

    records: list[dict[str, Any]] = []
    cache: dict[str, Any] = {}
    for row in rows:
        ann_id = annotation_id(
            str(row.get("project_slug") or ""), str(row["source_resource"]),
            str(row["record_id"]), str(row["author_id"]),
        )
        if annotation_id_filter and ann_id != annotation_id_filter:
            continue
        if not include_cleared and not bool(row.get("flagged")) and not str(row.get("note") or ""):
            continue
        row_project = str(row.get("project_slug") or "")
        row_source = str(row["source_resource"])
        if row_project and not _project_visible(principal, row_project):
            continue
        if not principal.allows("read", row_source):
            continue
        if source_filters is not None:
            if row_source not in source_filters:
                continue
            allowed_ids = source_filters[row_source]
            if allowed_ids is not None and str(row["record_id"]) not in allowed_ids:
                continue
        if record_ids_filter is not None and str(row["record_id"]) not in record_ids_filter:
            continue
        public = _public_row(service, principal, row, cache)
        if public is None:
            continue
        if not include_inactive and not public["valid"]:
            continue
        records.append(public)
    return {
        "ok": True,
        "resource": RESOURCE,
        "id": None,
        "revision": None,
        "data": {"records": records, "total": len(records)},
    }


def _parse_note(value: Any, *, allow_empty: bool) -> str:
    if not isinstance(value, str):
        raise _validation_error("备注必须是字符串", field="data/note")
    note = value.strip()
    if not allow_empty and not note:
        raise _validation_error("备注不能为空", field="data/note")
    if len(note) > MAX_NOTE_LENGTH:
        raise _validation_error(f"备注不能超过 {MAX_NOTE_LENGTH} 字符", field="data/note")
    return note


def _event_summary(operation: str, source_resource: str, record_id: str) -> str:
    return f"标注 {source_resource}#{record_id}: {operation}"


def _execute_mutation(service, operation: str, request: dict[str, Any], principal,
                      source: str, actor_label: str) -> dict[str, Any]:
    if not principal.allows("write", RESOURCE):
        raise OperationFailure("forbidden", 403, resource=RESOURCE)
    service._check_fields(request, _MUTATION_TOP_FIELDS)
    data = request.get("data")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise _validation_error("expected object")
    unknown = sorted(set(data) - _MUTATION_DATA_KEYS[operation])
    if unknown:
        raise OperationFailure("validation_failed", 422, errors=[
            {"path": "/data/" + key, "message": "unknown field"} for key in unknown
        ])

    def pick(name: str, default: Any = None) -> Any:
        if name in data:
            return data[name]
        if name in request:
            return request[name]
        return default

    project_slug = _parse_locator_string(pick("project_slug") or pick("slug") or "",
                                         "project_slug", required=False)
    if project_slug and not PROJECT_SLUG_RE.fullmatch(project_slug):
        raise _validation_error("无效项目 slug", field="project_slug")
    source_resource = _parse_locator_string(pick("source_resource") or pick("resource") or "",
                                            "source_resource", required=True)
    if "." not in source_resource:
        raise _validation_error("仅支持 dataset.<id> 来源", field="source_resource")
    record_id = _parse_locator_string(
        pick("record_id") or pick("source_id") or request.get("id") or "",
        "record_id", required=True,
    )
    _validate_dataset_resource(source_resource)

    note_value = pick("note")
    flagged_value = pick("flagged")
    if operation == "flag":
        if flagged_value is not None and flagged_value is not True:
            raise _validation_error("flag 操作不能设置为未标记", field="data/flagged")
        note = _parse_note(note_value, allow_empty=True) if note_value is not None else None
        flagged_override: Optional[bool] = True
    elif operation == "unflag":
        if note_value is not None:
            raise _validation_error("unflag 操作不接受 note", field="data/note")
        if flagged_value is not None and flagged_value is not False:
            raise _validation_error("unflag 操作不能设置为标记", field="data/flagged")
        note = None
        flagged_override = False
    elif operation == "note":
        if flagged_value is not None:
            raise _validation_error("note 操作不接受 flagged", field="data/flagged")
        if note_value is None:
            raise _validation_error("required", field="data/note")
        note = _parse_note(note_value, allow_empty=False)
        flagged_override = None
    else:  # update
        if note_value is None and flagged_value is None:
            raise _validation_error("update 至少需要 flagged 或 note", field="data")
        if note_value is not None:
            note = _parse_note(note_value, allow_empty=True)
        else:
            note = None
        if flagged_value is not None and not isinstance(flagged_value, bool):
            raise _validation_error("flagged 必须是布尔值", field="data/flagged")
        flagged_override = flagged_value

    info = _read_source_for_write(service, principal, project_slug, source_resource, record_id)
    effective_project = info["project_slug"]
    key = (effective_project, source_resource, record_id, principal.principal_id)
    ann_id = annotation_id(*key)
    author_label = (actor_label or getattr(principal, "actor_label", "") or principal.principal_id)[:120]

    def revision_loader(conn):
        row = _fetch_row(conn, *key)
        return int(row["revision"]) if row is not None else None

    def apply(conn, revision, now_ts, now_iso):
        existing = _fetch_row(conn, *key)
        existing_flagged = bool(existing["flagged"]) if existing is not None else False
        existing_note = str(existing["note"] or "") if existing is not None else ""
        new_flagged = existing_flagged if flagged_override is None else bool(flagged_override)
        new_note = existing_note if note is None else note
        changed = (existing is None) or (new_flagged != existing_flagged) or (new_note != existing_note)
        current_rev = int(existing["revision"]) if existing is not None else 0
        new_rev = 1 if existing is None else current_rev + (1 if changed else 0)
        if changed:
            if existing is not None:
                conn.execute(
                    "UPDATE annotations SET flagged=?, note=?, source_revision=?, "
                    "source_created_at=?, source_fingerprint=?, source_title=?, "
                    "revision=?, updated_at=?, author_label=? "
                    "WHERE project_slug=? AND source_resource=? AND record_id=? AND author_id=?",
                    (
                        1 if new_flagged else 0, new_note, info["source_revision"],
                        info["source_created_at"], info["source_fingerprint"], info["source_title"],
                        new_rev, now_iso, author_label,
                        effective_project, source_resource, record_id, principal.principal_id,
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO annotations(project_slug,source_resource,record_id,author_id,"
                    "author_label,flagged,note,source_revision,source_created_at,"
                    "source_fingerprint,source_title,revision,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        effective_project, source_resource, record_id, principal.principal_id,
                        author_label, 1 if new_flagged else 0, new_note, info["source_revision"],
                        info["source_created_at"], info["source_fingerprint"], info["source_title"],
                        new_rev, now_iso, now_iso,
                    ),
                )
        row = _fetch_row(conn, *key)
        row_dict = dict(row)
        cache: dict[str, Any] = {
            ("desc", source_resource): (info["desc"], "ok"),
            ("record", source_resource, record_id): (info["live"], "ok"),
        }
        public = _public_row(service, principal, row_dict, cache)
        if public is None:
            public = {}
        return Mutation(
            record_id=ann_id,
            revision=int(row_dict["revision"]),
            data=public,
            changed=changed,
            event_kind="annotation",
            event_slug=effective_project,
            summary=_event_summary(operation, source_resource, record_id),
            detail=json.dumps({
                "flagged": bool(row_dict["flagged"]),
                "has_note": bool(str(row_dict["note"] or "")),
                "source_revision": int(row_dict["source_revision"]),
            }, ensure_ascii=False),
        )

    return mutate(
        service, RESOURCE, operation, request, principal, source, actor_label,
        revision_loader, apply, upsert=True, event_kind="annotation",
    )


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        return _read(service, request, principal)
    if operation not in ("flag", "unflag", "note", "update"):
        raise OperationFailure("invalid_operation", 422, resource=RESOURCE, operation=operation)
    return _execute_mutation(service, operation, request, principal, source, actor_label)
