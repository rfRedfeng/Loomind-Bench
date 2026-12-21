"""Read-only workspace health and page metadata resources."""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loomind_bench.core.page_catalog import page_catalog


def _resolve_usage_tz(cfg: Any, raw: dict[str, Any] | None) -> tuple[Any, str]:
    for candidate in (getattr(cfg, "display_time_zone", ""), (raw or {}).get("timezone")):
        if isinstance(candidate, str) and candidate.strip():
            name = candidate.strip()
            try:
                return ZoneInfo(name), name
            except ZoneInfoNotFoundError:
                continue
    generated = (raw or {}).get("generated")
    if isinstance(generated, str) and generated.strip():
        try:
            dt = datetime.fromisoformat(generated.strip())
            if dt.tzinfo is not None:
                return dt.tzinfo, dt.tzname() or str(dt.tzinfo)
        except ValueError:
            pass
    return timezone.utc, "UTC"


def _base_snapshot(db, locale: Any = None, now_ts: float | None = None) -> dict[str, Any]:
    plugin_id = db.config.usage_plugin_id
    snapshot = db.get_plugin_data(plugin_id)
    locale_str = getattr(locale, "locale", locale)
    connections = db.get_connections(now_ts=now_ts, locale=locale_str or db.config.agent_locale)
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


def usage_projections(
    db,
    *,
    now_ts: float | None = None,
    locale: Any = None,
    _snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministic read-only usage projections distinguishing capability, data, and zero."""
    snap = _snapshot if _snapshot is not None else _base_snapshot(db, locale=locale, now_ts=now_ts)
    raw = snap.get("raw") if isinstance(snap.get("raw"), dict) else None
    tz_obj, tz_name = _resolve_usage_tz(db.config, raw)
    ts = time.time() if now_ts is None else float(now_ts)
    today_key = datetime.fromtimestamp(ts, tz=tz_obj).date().isoformat()
    snapshot_at = snap.get("snapshot_at")
    health = snap.get("health")
    retained = bool(snap.get("retained_snapshot"))

    def _entry(
        *,
        status: str,
        reason: str,
        unit: str,
        time_window: str,
        value: int | float | None = None,
        data_available: bool = False,
        date_str: str | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": status,
            "reason": reason,
            "data_available": data_available,
            "value": value,
            "value_is_zero": (value == 0) if data_available and value is not None else False,
            "unit": unit,
            "time_window": time_window,
            "scope": "workspace",
            "timezone": tz_name,
            "updated_at": snapshot_at,
            "health": health,
            "retained_snapshot": retained,
        }
        if date_str is not None:
            out["date"] = date_str
        return out

    cfg = db.config
    if hasattr(cfg, "module_enabled") and not cfg.module_enabled("usage"):
        return {
            "today_tokens": _entry(status="capability_unavailable", reason="disabled", unit="tokens", time_window="today", date_str=today_key),
            "total_tokens": _entry(status="capability_unavailable", reason="disabled", unit="tokens", time_window="cumulative"),
            "today_cost": _entry(status="capability_unavailable", reason="disabled", unit="USD", time_window="today", date_str=today_key),
        }

    if health == "empty" and snap.get("connection") is None:
        return {
            "today_tokens": _entry(status="capability_unavailable", reason="uninstalled", unit="tokens", time_window="today", date_str=today_key),
            "total_tokens": _entry(status="capability_unavailable", reason="uninstalled", unit="tokens", time_window="cumulative"),
            "today_cost": _entry(status="capability_unavailable", reason="uninstalled", unit="USD", time_window="today", date_str=today_key),
        }

    if health in {"failed", "partial"}:
        return {
            "today_tokens": _entry(status="data_unavailable", reason="collection_failed", unit="tokens", time_window="today", date_str=today_key),
            "total_tokens": _entry(status="data_unavailable", reason="collection_failed", unit="tokens", time_window="cumulative"),
            "today_cost": _entry(status="data_unavailable", reason="collection_failed", unit="USD", time_window="today", date_str=today_key),
        }

    if health == "stale":
        return {
            "today_tokens": _entry(status="data_unavailable", reason="stale", unit="tokens", time_window="today", date_str=today_key),
            "total_tokens": _entry(status="data_unavailable", reason="stale", unit="tokens", time_window="cumulative"),
            "today_cost": _entry(status="data_unavailable", reason="stale", unit="USD", time_window="today", date_str=today_key),
        }

    if raw is None or health == "empty":
        return {
            "today_tokens": _entry(status="data_unavailable", reason="empty", unit="tokens", time_window="today", date_str=today_key),
            "total_tokens": _entry(status="data_unavailable", reason="empty", unit="tokens", time_window="cumulative"),
            "today_cost": _entry(status="data_unavailable", reason="empty", unit="USD", time_window="today", date_str=today_key),
        }

    days = raw.get("days")
    if isinstance(days, dict) and today_key in days:
        slot = days[today_key]
        raw_val = slot.get("total") if isinstance(slot, dict) else slot
        if type(raw_val) is not bool and isinstance(raw_val, (int, float)):
            today_tokens = _entry(
                status="ready",
                reason="ok",
                unit="tokens",
                time_window="today",
                value=int(raw_val),
                data_available=True,
                date_str=today_key,
            )
        else:
            today_tokens = _entry(status="data_unavailable", reason="invalid_window_value", unit="tokens", time_window="today", date_str=today_key)
    else:
        today_tokens = _entry(status="data_unavailable", reason="no_data_for_window", unit="tokens", time_window="today", date_str=today_key)

    totals = raw.get("totals")
    raw_total = totals.get("tokens") if isinstance(totals, dict) else None
    if type(raw_total) is not bool and isinstance(raw_total, (int, float)):
        total_tokens = _entry(
            status="ready",
            reason="ok",
            unit="tokens",
            time_window="cumulative",
            value=int(raw_total),
            data_available=True,
        )
    else:
        total_tokens = _entry(status="data_unavailable", reason="no_total_tokens", unit="tokens", time_window="cumulative")

    day_cost = raw.get("day_cost")
    if isinstance(day_cost, dict) and today_key in day_cost and type(day_cost[today_key]) is not bool and isinstance(day_cost[today_key], (int, float)):
        today_cost = _entry(
            status="ready",
            reason="ok",
            unit="USD",
            time_window="today",
            value=float(day_cost[today_key]),
            data_available=True,
            date_str=today_key,
        )
    else:
        today_cost = _entry(status="data_unavailable", reason="no_data_for_window", unit="USD", time_window="today", date_str=today_key)

    return {
        "today_tokens": today_tokens,
        "total_tokens": total_tokens,
        "today_cost": today_cost,
    }


def usage_snapshot(db, locale: Any = None, now_ts: float | None = None) -> dict[str, Any]:
    snap = _base_snapshot(db, locale=locale, now_ts=now_ts)
    snap["projections"] = usage_projections(db, now_ts=now_ts, locale=locale, _snapshot=snap)
    return snap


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
