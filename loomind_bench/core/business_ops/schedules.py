"""Schedule entries stored in the legacy KV envelope with resource revisions."""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate, next_id
from loomind_bench.core.operations import OperationFailure


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    with service.db._connect() as conn:
        row = conn.execute("SELECT value_json,revision FROM site_kv WHERE key='schedule'").fetchone()
    if row:
        try:
            payload = json.loads(row["value_json"])
        except (TypeError, json.JSONDecodeError):
            raise OperationFailure("resource_corrupt", 500, resource="schedules")
        revision = int(row["revision"])
    else:
        payload, revision = {}, 0
    items = payload.get("items") or []
    record_id = request.get("id")
    if record_id:
        item = next((entry for entry in items if str(entry.get("id")) == str(record_id)), None)
        if item is None:
            return {"ok": False, "reason": "record_not_found", "status": 404,
                    "resource": "schedules", "id": record_id}
        data = item
    else:
        data = {"items": items}
    return {"ok": True, "resource": "schedules", "id": record_id,
            "revision": revision, "resource_revision": revision, "data": data}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "id"})
        return read(service, request)
    if operation not in {"create", "update", "cancel", "delete"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "schedules", "operation": operation}
    service._check_fields(request, {"operation", "id", "expected_revision", "request_id", "data"})
    record_id = str(request.get("id") or "").strip()
    data = request.get("data") or {}
    allowed = {"date", "time", "title", "note", "timezone"} if operation in {"create", "update"} else set()
    required = {"date", "title"} if operation == "create" else set()
    clean_object(data, allowed, required=required)
    if operation != "create" and not record_id:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/id", "message": "required"}])

    def load_revision(conn):
        row = conn.execute("SELECT revision FROM site_kv WHERE key='schedule'").fetchone()
        return int(row["revision"]) if row else 0

    def apply(conn, revision, now_ts, now_iso):
        row = conn.execute("SELECT value_json FROM site_kv WHERE key='schedule'").fetchone()
        try:
            envelope = json.loads(row["value_json"]) if row else {}
        except (TypeError, json.JSONDecodeError):
            raise OperationFailure("resource_corrupt", 500, resource="schedules")
        items = list(envelope.get("items") or [])
        if any(not isinstance(item, dict) for item in items):
            raise OperationFailure("resource_corrupt", 500, resource="schedules")
        if operation == "create":
            new_id = next_id(conn, "schedules", "schedule", (item.get("id") for item in items))
            item = _build_item(data, source, service.db.config.display_time_zone or "UTC")
            item.update({"id": new_id, "status": "scheduled", "source": source or "legacy"})
            items.append(item)
            changed = True
            summary = "新增日程：" + item["title"]
        else:
            found = next((index for index, value in enumerate(items)
                          if str(value.get("id")) == record_id), None)
            if found is None:
                raise OperationFailure("record_not_found", 404, resource="schedules", id=record_id)
            item = dict(items[found])
            if operation == "update":
                changes = _build_item(data, source, service.db.config.display_time_zone or "UTC", partial=True)
                changed = any(item.get(key) != value for key, value in changes.items())
                item.update(changes)
                summary = "更新日程：" + str(item.get("title") or "")
            elif operation == "cancel":
                changed = item.get("status") != "cancelled"
                if changed:
                    item["status"] = "cancelled"
                    item["cancelled_source"] = source or "legacy"
                summary = "取消日程：" + str(item.get("title") or "")
            else:
                deleted = items.pop(found)
                changed = True
                item = deleted
                summary = "删除日程：" + str(item.get("title") or "")
            if operation != "delete":
                items[found] = item
            new_id = record_id
        items.sort(key=lambda value: (str(value.get("date") or ""), str(value.get("time") or ""),
                                      str(value.get("id") or "")))
        new_revision = revision + 1 if changed else revision
        envelope["items"] = items
        envelope["updated_at"] = now_iso
        conn.execute(
            "INSERT INTO site_kv(key,value_json,updated_at,revision) VALUES('schedule',?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at,revision=excluded.revision",
            (json.dumps(envelope, ensure_ascii=False), now_iso, new_revision),
        )
        returned = None if operation == "delete" else item
        return Mutation(new_id, new_revision, returned, changed=changed,
                        event_kind="schedule", summary=summary, detail=str(item.get("date") or ""),
                        affected_pages=("calendar", "activity"))

    # The schedule list is one resource: every writer must compare its revision,
    # including create, to avoid overwriting another concurrent list mutation.
    return mutate(service, "schedules", operation, request, principal, source, actor_label,
                  load_revision, apply, event_kind="schedule")


def _build_item(data: dict[str, Any], source: str, default_timezone: str, *, partial: bool = False) -> dict[str, Any]:
    result = {}
    if not partial or "date" in data:
        value = data.get("date")
        if not isinstance(value, str):
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/date", "message": "expected YYYY-MM-DD"}])
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/date", "message": "invalid calendar date"}]) from exc
        result["date"] = value
    if not partial or "title" in data:
        title = data.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 240:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/title", "message": "required, max 240 chars"}])
        result["title"] = title.strip()
    if not partial or "time" in data:
        value = data.get("time", "")
        if not isinstance(value, str) or (value and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value)):
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/time", "message": "expected HH:MM or empty"}])
        result["time"] = value
    if not partial or "note" in data:
        value = data.get("note", "")
        if not isinstance(value, str) or len(value) > 10000:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/note", "message": "expected string up to 10000 chars"}])
        result["note"] = value
    if not partial or "timezone" in data:
        timezone = data.get("timezone", default_timezone)
        if not isinstance(timezone, str) or not timezone:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/timezone", "message": "expected IANA timezone"}])
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise OperationFailure("validation_failed", 422,
                                   errors=[{"path": "/data/timezone", "message": "unknown IANA timezone"}]) from exc
        result["timezone"] = timezone
    return result
