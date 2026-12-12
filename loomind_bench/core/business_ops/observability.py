"""Read-only workspace health and page metadata resources."""
from __future__ import annotations

from typing import Any

from loomind_bench.core.page_catalog import page_catalog


def usage_snapshot(db, locale: Any = None) -> dict[str, Any]:
    plugin_id = db.config.usage_plugin_id
    snapshot = db.get_plugin_data(plugin_id)
    locale_str = getattr(locale, "locale", locale)
    connections = db.get_connections(locale=locale_str or db.config.agent_locale)
    plugin_health = next((item for item in connections["plugins"]
                          if item["plugin_id"] == plugin_id), None)
    if plugin_health and plugin_health.get("health") in {"failed", "partial"}:
        health = plugin_health["health"]
    elif plugin_health and plugin_health.get("health") in {"stale", "offline"}:
        health = "stale"
    elif snapshot is None:
        health = "empty"
    elif plugin_health and plugin_health.get("health") == "unverified":
        health = "unverified"
    else:
        health = "ok"
    return {
        "plugin_id": plugin_id,
        "health": health,
        "snapshot_at": snapshot.get("updated_at") if snapshot else None,
        "snapshot_status": snapshot.get("status") if snapshot else None,
        "report_status": plugin_health.get("report_status") if plugin_health else None,
        "error": ((plugin_health or {}).get("error")
                  or (snapshot.get("error", "") if snapshot else "")),
        "retained_snapshot": bool(snapshot and snapshot.get("payload")
                                  and health in {"failed", "partial", "stale", "unverified"}),
        "connection": plugin_health,
        "raw": snapshot.get("payload") if snapshot else None,
    }


def read(service, resource_id: str, request: dict[str, Any]) -> dict[str, Any]:
    if resource_id == "pages":
        service._check_fields(request, {"operation", "id"})
        if service.page_store is None:
            return {"ok": False, "reason": "page_catalog_unavailable", "status": 503,
                    "resource": "pages"}
        catalog = page_catalog(service.page_store)
        page_id = request.get("id")
        records = catalog["records"]
        if page_id:
            records = [record for record in records if record["id"] == page_id]
            if not records:
                return {"ok": False, "reason": "record_not_found", "status": 404,
                        "resource": "pages", "id": page_id}
        return {"ok": True, "resource": "pages", "revision": catalog["revision"],
                "data": records[0] if page_id else {"records": records}}

    if resource_id == "connections":
        service._check_fields(request, {"operation"})
        data = service.db.get_connections(locale=service.locale)
        return {"ok": True, "resource": "connections", "revision": None,
                "as_of": data.get("generated_at"), "data": data}

    if resource_id == "usage":
        service._check_fields(request, {"operation"})
        data = usage_snapshot(service.db, service.locale)
        return {"ok": True, "resource": "usage", "revision": None,
                "as_of": data["snapshot_at"], "data": data}

    return {"ok": False, "reason": "resource_not_found", "status": 404,
            "resource": resource_id}
