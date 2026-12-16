"""Permission-filtered JSON and text snapshots for AI clients."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loomind_bench.core.datasets import is_dataset_resource
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.resources import list_resources


class ContextAccessError(ValueError):
    def __init__(self, reason: str, status: int = 403):
        self.reason = reason
        self.status = status
        super().__init__(reason)


_SECRET_KEYS = {
    "token", "user_token", "read_token", "write_token", "collector_tokens",
    "password", "secret", "api_key", "access_key", "authorization", "cookie",
    "private_key", "credential", "credentials", "config_file", "db_path",
}


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _safe(item) for key, item in value.items()
                if str(key).lower() not in _SECRET_KEYS}
    if isinstance(value, list):
        return [_safe(item) for item in value]
    return value


def _compact_record(resource_id: str, row: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "projects": ("slug", "name", "kind", "status", "deadline", "doing", "next", "revision"),
        "claims": ("slug", "claimed_by", "note", "expires_at", "revision", "active"),
        "ideas": ("slug", "title", "type", "stage", "project_slug", "summary", "revision", "shelved"),
        "decisions": ("id", "project_slug", "question", "options", "blocking", "status", "revision"),
        "schedules": ("id", "date", "time", "timezone", "title", "status", "source"),
        "actions": ("id", "project_slug", "title", "status", "source", "revision"),
        "custom.reading": ("id", "title", "note"),
    }.get(resource_id)
    if fields is None:
        return row
    selected = {key: row[key] for key in fields if key in row}
    if resource_id == "custom.reading" and isinstance(selected.get("note"), str):
        selected["note"] = selected["note"][:300]
        if len(row.get("note", "")) > 300:
            selected["note_truncated"] = True
    return selected


def _array_slot(resource_id: str, data: Any) -> tuple[str | None, list[Any] | None]:
    if not isinstance(data, dict):
        return None, None
    preferred = "items" if resource_id == "schedules" else "records"
    rows = data.get(preferred)
    return (preferred, rows) if isinstance(rows, list) else (None, None)


def _page_resource(result: dict[str, Any], resource_id: str, mode: str,
                   offset: int, limit: int) -> dict[str, Any]:
    data = _safe(result.get("data"))
    if mode == "summary" and resource_id == "usage" and isinstance(data, dict):
        raw = data.pop("raw", None)
        if isinstance(raw, dict):
            data["raw_summary"] = {
                key: raw[key] for key in ("totals", "generated", "pc_status", "pc_last_ok")
                if key in raw
            }
            days = raw.get("days")
            data["raw_summary"]["days_count"] = len(days) if isinstance(days, dict) else 0
            source_rows = raw.get("sources")
            if isinstance(source_rows, list):
                data["raw_summary"]["sources"] = [
                    {key: row[key] for key in ("key", "name", "tokens", "cost") if key in row}
                    for row in source_rows if isinstance(row, dict)
                ]
    elif mode == "summary" and resource_id == "connections" and isinstance(data, dict):
        data = {
            "generated_at": data.get("generated_at"), "summary": data.get("summary", {}),
            "plugins": [{key: item.get(key) for key in (
                "plugin_id", "name", "health", "reason_code", "last_report_at",
                "last_success_at", "data_at", "report_status", "error",
                "retained_snapshot", "recent_collection_count", "recent_success_rate",
            )} for item in data.get("plugins", [])],
            "sources": [{key: item.get(key) for key in (
                "id", "name", "plugin_id", "health", "reason_code", "last_report_at",
                "last_success_at", "data_at", "error", "count",
            )} for item in data.get("sources", [])],
        }
    slot, rows = _array_slot(resource_id, data)
    if rows is None:
        return {
            **{key: result[key] for key in ("revision", "as_of") if key in result},
            "data": data,
        }
    total = len(rows)
    selected = rows[offset:offset + limit]
    if mode == "summary":
        selected = [_compact_record(resource_id, item) if isinstance(item, dict) else item
                    for item in selected]
    data[slot] = selected
    return {
        **{key: result[key] for key in ("revision", "as_of") if key in result},
        "data": data,
        "pagination": {
            "offset": offset, "limit": limit, "total": total,
            "next_offset": offset + limit if offset + limit < total else None,
        },
    }


def build_context(db, page_store, principal: Principal, *, mode: str = "summary",
                  locale: str | None = None, resource_id: str | None = None,
                  offset: int = 0, limit: int | None = None) -> dict[str, Any]:
    if mode not in {"summary", "full"}:
        raise ContextAccessError("invalid_mode", 422)
    if type(offset) is not int or offset < 0:
        raise ContextAccessError("invalid_offset", 422)
    limit = limit if limit is not None else (20 if mode == "summary" else 100)
    if type(limit) is not int or limit < 1 or limit > 500:
        raise ContextAccessError("invalid_limit", 422)
    if offset and not resource_id:
        raise ContextAccessError("resource_required_for_offset", 422)

    service = OperationService(db, page_store, locale)
    readable = {item["id"] for item in service.definitions(principal)["resources"]}
    if resource_id and resource_id not in readable:
        raise ContextAccessError("forbidden_resource", 403)

    if resource_id and is_dataset_resource(resource_id):
        req_data: dict[str, Any] = {"offset": offset, "limit": limit}
        if mode == "summary":
            req_data["view"] = "compact"
        result = service.execute(resource_id, {"operation": "read", "data": req_data}, principal, source="context")
        if result.get("ok"):
            ds_payload = _safe(result.get("data"))
            ds_entry: dict[str, Any] = {
                "dataset_revision": result.get("dataset_revision"),
                "data": ds_payload,
            }
        else:
            ds_entry = {"unavailable": {"reason": result.get("reason", "read_failed"), "retry": f"GET /api/v1/data/{resource_id}"}}
        return {
            "schema_version": "1.0",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "mode": mode,
            "authorization": {
                "scope": "Only resources granted to the authenticated principal are included.",
                "resource_ids": [resource_id],
                "pages_included": False,
            },
            "resources": {resource_id: ds_entry},
            "omissions": {
                "unauthorized": "Resources outside the principal's grants are omitted.",
                "sensitive_fields": "Credentials and deployment paths are excluded.",
                "pagination": "Array resources are paged; use resource=<id> and offset=next_offset to continue.",
                "schedule_details": "Full mode retains schedule notes, time zones and sources.",
            },
        }

    context_resources: list[str] = []
    for spec in list_resources():
        rid = spec["id"]
        if rid == "pages" or not spec.get("context", {}).get("include"):
            continue
        if rid in readable and (resource_id is None or resource_id == rid):
            context_resources.append(rid)

    resources: dict[str, Any] = {}
    for rid in context_resources:
        result = service.execute(rid, {"operation": "read"}, principal, source="context")
        if result.get("ok"):
            resources[rid] = _page_resource(result, rid, mode, offset, limit)
        else:
            resources[rid] = {"unavailable": {
                "reason": result.get("reason", "read_failed"),
                "retry": f"GET /api/v1/data/{rid}",
            }}

    pages = None
    if "pages" in readable and (resource_id is None or resource_id == "pages"):
        result = service.execute("pages", {"operation": "read"}, principal, source="context")
        if result.get("ok"):
            pages = _page_resource(result, "pages", mode, offset, limit)

    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": mode,
        "authorization": {
            "scope": "Only resources granted to the authenticated principal are included.",
            "resource_ids": sorted(context_resources),
            "pages_included": pages is not None,
        },
        "resources": resources,
        **({"pages": pages} if pages is not None else {}),
        "omissions": {
            "unauthorized": "Resources outside the principal's grants are omitted.",
            "sensitive_fields": "Credentials and deployment paths are excluded.",
            "pagination": "Array resources are paged; use resource=<id> and offset=next_offset to continue.",
            "schedule_details": "Full mode retains schedule notes, time zones and sources.",
        },
    }


def render_context_text(context: dict[str, Any], site_title: str, *, full: bool) -> str:
    import json

    mode_name = "Full workspace context" if full else "Workspace context"
    lines = [f"# {site_title} · {mode_name}", "",
             f"Generated: {context['generated_at']}",
             "Scope: authenticated principal grants only.",
             "Read exact records at /api/v1/data/{resource}; write through the declared operation API.",
             "Check the returned revision before writing and read back the committed result.", ""]
    if context.get("pages"):
        lines.extend(["## Pages", "```json",
                      json.dumps(context["pages"], ensure_ascii=False, indent=2), "```", ""])
    for resource_id, result in context.get("resources", {}).items():
        lines.extend([f"## {resource_id}", "```json",
                      json.dumps(result, ensure_ascii=False, indent=2), "```", ""])
    lines.extend(["## Omitted data", "```json",
                  json.dumps(context["omissions"], ensure_ascii=False, indent=2), "```", ""])
    return "\n".join(lines)
