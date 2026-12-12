"""Collector registry, bounded report history, and read-time health evaluation."""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime

from loomind_bench.i18n import LocaleContext
from loomind_bench.i18n.messages import HEALTH_MESSAGES
from loomind_bench.core.schemas import IngestRequest, PluginRegistration


class ConnectionConflict(ValueError):
    """A source is owned by another collector, or a report is out of order."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _timestamp(value: str | None) -> float:
    return datetime.fromisoformat(value).timestamp() if value else 0


def validate_plugin_id(plugin_id: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", plugin_id):
        raise ValueError("plugin_id must be 1-128 letters, digits, dots, underscores or hyphens")
    return plugin_id


class ConnectionsMixin:
    def register_plugin(self, plugin_id: str, registration: dict, now_ts: float | None = None) -> dict:
        pid = validate_plugin_id(plugin_id)
        spec = PluginRegistration.model_validate(registration)
        now = _iso(now_ts if now_ts is not None else time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT value_json FROM site_kv WHERE key='sources'").fetchone()
                doc = json.loads(row[0]) if row else {"sources": []}
                sources = {s["id"]: s for s in doc.get("sources", [])}
                for source in spec.sources:
                    previous = sources.get(source.id, {})
                    if previous.get("plugin_id") not in (None, "", pid):
                        raise ConnectionConflict("source %s belongs to another plugin" % source.id)
                    sources[source.id] = {**previous, **source.model_dump(), "mode": "auto", "plugin_id": pid}
                doc["sources"] = list(sources.values())
                conn.execute(
                    "INSERT INTO site_kv (key, value_json, updated_at) VALUES ('sources', ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                    "updated_at=excluded.updated_at, revision=site_kv.revision+1",
                    (json.dumps(doc, ensure_ascii=False), now),
                )
                conn.execute(
                    "INSERT INTO plugin_registry VALUES (?, ?, ?, ?, ?) ON CONFLICT(plugin_id) DO UPDATE SET name=excluded.name, heartbeat_timeout_seconds=excluded.heartbeat_timeout_seconds, stale_after_seconds=excluded.stale_after_seconds",
                    (pid, spec.name, spec.heartbeat_timeout_seconds, spec.stale_after_seconds, now),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        result = {"ok": True, "schema_version": "1.0", "plugin_id": pid, "sources": [s.id for s in spec.sources]}
        self._publish("registry", result)
        return result

    def _record_plugin_report(self, conn, pid: str, report: IngestRequest, ts: float,
                              request_hash: str = "") -> tuple[dict, bool]:
        """Called inside the same transaction as snapshot and domain writes."""
        rid = report.report_id or str(uuid.uuid4())
        old = conn.execute("SELECT * FROM plugin_reports WHERE plugin_id=? AND report_id=?", (pid, rid)).fetchone()
        if old:
            if old["request_hash"] and old["request_hash"] != request_hash:
                raise ConnectionConflict("report_id was already used with different content")
            return {"ok": True, "schema_version": "1.0", "plugin_id": pid, "report_id": rid,
                    "status": old["status"], "updated_at": old["received_at"], "duplicate": True}, True
        previous = conn.execute("SELECT * FROM plugin_runtime WHERE plugin_id=?", (pid,)).fetchone()
        prev = dict(previous) if previous else {}
        collected = report.collected_at.isoformat() if report.collected_at else None
        data_at = report.data_at.isoformat() if report.data_at else collected
        timestamps = [report.collected_at, report.data_at] + [s.data_at for s in report.source_results]
        if any(t and t.timestamp() > ts + 300 for t in timestamps):
            raise ValueError("report timestamps must not be more than 300 seconds in the future")
        if report.status != "heartbeat" and collected and prev.get("collected_at") and _timestamp(collected) < _timestamp(prev["collected_at"]):
            raise ConnectionConflict("collected_at predates the latest collection report")
        row = conn.execute("SELECT value_json FROM site_kv WHERE key='sources'").fetchone()
        sources = {s["id"]: s for s in json.loads(row[0]).get("sources", [])} if row else {}
        for source in report.source_results:
            if sources.get(source.source_id, {}).get("plugin_id") != pid:
                raise ConnectionConflict("source %s is not registered to this plugin" % source.source_id)
        now = _iso(ts)
        collection = report.status != "heartbeat"
        usable = report.status in ("ok", "partial")
        failures = (0 if report.status == "ok" else int(prev.get("consecutive_failures", 0)) + 1) if collection else int(prev.get("consecutive_failures", 0))
        conn.execute(
            """INSERT INTO plugin_runtime VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plugin_id) DO UPDATE SET last_report_at=excluded.last_report_at,
            last_success_at=excluded.last_success_at, last_snapshot_at=excluded.last_snapshot_at,
            data_at=excluded.data_at, collected_at=excluded.collected_at,
            collection_status=excluded.collection_status, report_status=excluded.report_status,
            error=excluded.error, consecutive_failures=excluded.consecutive_failures""",
            (pid, now, now if report.status == "ok" else prev.get("last_success_at"),
             now if usable else prev.get("last_snapshot_at"), data_at if usable else prev.get("data_at"),
             collected if collection and collected else prev.get("collected_at"),
             report.status if collection else prev.get("collection_status", "empty"), report.status,
             report.error if collection else prev.get("error", ""), failures),
        )
        for source in report.source_results:
            old_source = conn.execute("SELECT * FROM source_runtime WHERE source_id=?", (source.source_id,)).fetchone()
            sp = dict(old_source) if old_source else {}
            good = source.status in ("ok", "partial")
            conn.execute(
                """INSERT INTO source_runtime VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET status=excluded.status, last_report_at=excluded.last_report_at,
                last_success_at=excluded.last_success_at, last_snapshot_at=excluded.last_snapshot_at,
                data_at=excluded.data_at, error=excluded.error, count=excluded.count,
                consecutive_failures=excluded.consecutive_failures""",
                (source.source_id, source.status, now, now if source.status == "ok" else sp.get("last_success_at"),
                 now if good else sp.get("last_snapshot_at"),
                 (source.data_at.isoformat() if source.data_at else data_at) if good else sp.get("data_at"),
                 source.error, source.count, 0 if source.status == "ok" else int(sp.get("consecutive_failures", 0)) + 1),
            )
        conn.execute(
            "INSERT INTO plugin_reports (plugin_id, report_id, status, error, received_at, collected_at, source_results_json, request_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, rid, report.status, report.error, now, collected,
             json.dumps([s.model_dump(mode="json") for s in report.source_results], ensure_ascii=False), request_hash),
        )
        conn.execute(
            "DELETE FROM plugin_reports WHERE plugin_id=? AND id NOT IN (SELECT id FROM plugin_reports WHERE plugin_id=? ORDER BY id DESC LIMIT 100)",
            (pid, pid),
        )
        return {"ok": True, "schema_version": "1.0", "plugin_id": pid, "report_id": rid,
                "status": report.status, "updated_at": now, "duplicate": False}, False

    def plugin_report_history(self, plugin_id: str, limit: int = 20) -> dict:
        pid = validate_plugin_id(plugin_id)
        with self._connect() as conn:
            rows = conn.execute("SELECT report_id,status,error,received_at,collected_at,source_results_json FROM plugin_reports WHERE plugin_id=? ORDER BY id DESC LIMIT ?", (pid, max(1, min(100, limit)))).fetchall()
        reports = []
        for row in rows:
            item = dict(row)
            item["source_results"] = json.loads(item.pop("source_results_json"))
            reports.append(item)
        return {"schema_version": "1.0", "plugin_id": pid, "reports": reports}

    def get_connections(self, now_ts: float | None = None, locale: str | None = None) -> dict:
        ts = now_ts if now_ts is not None else time.time()
        ctx = LocaleContext(locale or self.config.agent_locale)
        with self._connect() as conn:
            # Read all registry/runtime rows in one SQLite snapshot.
            conn.execute("BEGIN")
            registry = {r["plugin_id"]: dict(r) for r in conn.execute("SELECT * FROM plugin_registry")}
            runtime = {r["plugin_id"]: dict(r) for r in conn.execute("SELECT * FROM plugin_runtime")}
            snapshots = {r["plugin_id"]: dict(r) for r in conn.execute("SELECT plugin_id,updated_at FROM plugin_data")}
            source_runtime = {r["source_id"]: dict(r) for r in conn.execute("SELECT * FROM source_runtime")}
            recent = {r["plugin_id"]: dict(r) for r in conn.execute(
                "SELECT plugin_id, COUNT(*) AS collections, SUM(status='ok') AS successes FROM plugin_reports WHERE status != 'heartbeat' GROUP BY plugin_id")}

            row = conn.execute("SELECT value_json FROM site_kv WHERE key='sources'").fetchone()
            sources = json.loads(row[0]).get("sources", []) if row else []
            conn.execute("COMMIT")
        plugins = []
        by_id = {}
        for pid in sorted(set(registry) | set(runtime) | set(snapshots)):
            spec = registry.get(pid, {})
            state = runtime.get(pid, {})
            timeout = spec.get("heartbeat_timeout_seconds", 3600)
            stale = spec.get("stale_after_seconds", 86400)
            health, reason = self._connection_health(state, ts, timeout, stale, pid in snapshots)
            item = {"plugin_id": pid, "name": spec.get("name", pid), "registered": pid in registry,
                    "health": health, "reason_code": reason, "reason_params": ({"timeout_seconds": timeout} if reason == "collector.report_timeout" else {"stale_after_seconds": stale} if reason == "collector.stale" else {}), "reason": ctx.t(HEALTH_MESSAGES[reason]), "heartbeat_timeout_seconds": timeout, "stale_after_seconds": stale,
                    "last_report_at": state.get("last_report_at"), "last_success_at": state.get("last_success_at"),
                    "data_at": state.get("data_at"), "snapshot_at": state.get("last_snapshot_at") or snapshots.get(pid, {}).get("updated_at"),
                    "report_status": state.get("report_status"), "error": state.get("error", ""),
                    "consecutive_failures": state.get("consecutive_failures", 0),
                    "recent_collection_count": recent.get(pid, {}).get("collections", 0),
                    "recent_success_rate": (recent[pid]["successes"] / recent[pid]["collections"]) if pid in recent else None,
                    "retained_snapshot": bool(pid in snapshots and state.get("collection_status") == "failed"),
                    "source_ids": [s["id"] for s in sources if s.get("plugin_id") == pid]}
            plugins.append(item)
            by_id[pid] = item
        output_sources = []
        for source in sources:
            source = dict(source)
            plugin = by_id.get(source.get("plugin_id"))
            sr = source_runtime.get(source["id"])
            mode = source.get("mode", "planned")
            if mode in ("manual", "planned"):
                health, reason = ("manual", "source.manual") if mode == "manual" else ("planned", "source.planned")
            elif not plugin:
                health, reason = "unbound", "source.unbound"
            elif plugin["health"] == "offline":
                health, reason = "offline", plugin["reason_code"]
            elif sr:
                state = {**sr, "collection_status": sr["status"]}
                health, reason = self._connection_health(state, ts, plugin["heartbeat_timeout_seconds"], plugin["stale_after_seconds"], False)
            else:
                health, reason = "empty", "source.empty"
            source.update(health=health, reason_code=reason, reason_params={}, reason=ctx.t(HEALTH_MESSAGES[reason]), health_scope="source" if sr else "registration",
                          last_report_at=sr.get("last_report_at") if sr else None,
                          last_success_at=sr.get("last_success_at") if sr else None,
                          data_at=sr.get("data_at") if sr else None, error=sr.get("error", "") if sr else "",
                          count=sr.get("count") if sr else None,
                          consecutive_failures=sr.get("consecutive_failures", 0) if sr else 0)
            output_sources.append(source)
        summary = {}
        for plugin in plugins:
            summary[plugin["health"]] = summary.get(plugin["health"], 0) + 1
        return {"schema_version": "1.0", "generated_at": _iso(ts), "summary": summary, "plugins": plugins, "sources": output_sources}

    @staticmethod
    def _connection_health(state: dict, ts: float, timeout: int, stale: int, imported: bool) -> tuple[str, str]:
        if not state:
            return ("unverified", "collector.imported") if imported else ("empty", "collector.empty")
        if ts - _timestamp(state.get("last_report_at")) > timeout:
            return "offline", "collector.report_timeout"
        status = state.get("collection_status", "empty")
        if status in ("failed", "partial"):
            return status, ("collector.failed" if status == "failed" else "collector.partial")
        if not state.get("last_snapshot_at"):
            return "empty", "collector.heartbeat_only"
        if not state.get("data_at"):
            return "unverified", "collector.no_data_time"
        if ts - _timestamp(state["data_at"]) > stale:
            return "stale", "collector.stale"
        return "ok", "collector.ok"
