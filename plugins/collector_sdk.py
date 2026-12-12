"""Standard-library collector client. Ship this file alongside bundled collectors."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote


def build_report(payload: dict, status: str = "ok", error: str = "", data_at: str | None = None) -> dict:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    return {"schema_version": "1.0", "report_id": str(uuid.uuid4()),
            "collected_at": now, "data_at": (data_at or now) if status in ("ok", "partial") else None,
            "status": status, "error": error, "payload": payload}


def post_json(url: str, token: str, body: dict, attempts: int = 3) -> dict:
    """Retry transient delivery failures with the SAME report_id and body."""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                raise
            if attempt + 1 == attempts:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt + 1 == attempts:
                raise
        time.sleep(0.25 * (2 ** attempt))
    raise RuntimeError("No delivery attempts configured")


def register(server_url: str, plugin_id: str, token: str, registration: dict) -> dict:
    """Register a producer and its sources using a workspace write credential."""
    url = server_url.rstrip("/") + "/api/v1/plugins/" + quote(plugin_id, safe="") + "/register"
    return post_json(url, token, registration)


def send_report(server_url: str, plugin_id: str, token: str, body: dict) -> dict:
    """Send a snapshot with a plugin-scoped credential and return its receipt."""
    url = server_url.rstrip("/") + "/api/v1/ingest/" + quote(plugin_id, safe="")
    return post_json(url, token, body)


def deliver(cfg: dict, default_id: str, report: dict, dry_run: bool = False, count: int | None = None) -> int:
    pid = str(cfg.get("plugin_id") or default_id)
    registration: dict[str, Any] = {
        "schema_version": "1.0", "name": pid,
        "heartbeat_timeout_seconds": 3600, "stale_after_seconds": 86400,
        **(cfg.get("registration") or {}),
    }
    registration.setdefault("sources", [{"id": pid, "name": registration["name"], "scope": "Collector snapshot"}])
    # Bundled collectors expose a grouped source; custom clients can report finer-grained results.
    if report["status"] != "heartbeat" and "source_results" not in report:
        report["source_results"] = [
            {"source_id": s["id"], "status": report["status"], "error": report["error"],
             "data_at": report.get("data_at"), "count": count}
            for s in registration["sources"]
        ]
    if dry_run:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    token = os.environ.get(cfg.get("token_env") or "LOOMIND_WRITE_TOKEN", "")
    report_token = os.environ.get(cfg.get("report_token_env") or cfg.get("token_env") or "LOOMIND_WRITE_TOKEN", "")
    base = (cfg.get("server_url") or "http://127.0.0.1:8130").rstrip("/")
    register(base, pid, token, registration)
    send_report(base, pid, report_token, report)
    print("Ingested %s snapshot (%s)." % (pid, report["status"]))
    return 1 if report["status"] == "failed" else 0
