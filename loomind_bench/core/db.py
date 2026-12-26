"""SQLite WAL storage and atomic claim/progress/timeline/idea/decision engine."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from loomind_bench.config import SiteConfig
from loomind_bench.i18n.messages import N_
from loomind_bench.core.domain_codes import add_codes, legacy_stage, project_code, stage_code as normalize_stage_code
from loomind_bench.core.validator import issue, StyleValidationError
from loomind_bench.core.connections import ConnectionConflict, ConnectionsMixin, validate_plugin_id
from loomind_bench.core.schemas import IngestRequest
from loomind_bench.core.events import EventBus
from loomind_bench.core.validator import (
    redact_text,
    validate_decision_input,
    validate_idea_input,
    validate_progress_text,
)


def now_ts_val() -> float:
    return time.time()


def iso_from_ts(ts: Optional[float] = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone()
    return dt.isoformat(timespec="seconds")


def ts_from_iso(value: str) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value).timestamp()
    except Exception:
        return 0.0


def hhmm_from_iso(value: str) -> str:
    if not value:
        return ""
    if "T" in value and len(value) >= 16:
        return value[11:16]
    return value[:5]


def date_from_iso(value: str) -> str:
    if not value:
        return ""
    return value[:10]


def days_until(date_str: str) -> Optional[int]:
    if not date_str:
        return None
    try:
        y, m, d = [int(x) for x in str(date_str).split("-")[:3]]
        return (date(y, m, d) - date.today()).days
    except Exception:
        return None


def _slugify(text: str, prefix: str = "item") -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fa5]+", "-", (text or "").strip()).strip("-")
    if cleaned:
        return cleaned[:60]
    digest = hashlib.sha1((text or str(time.time())).encode("utf-8")).hexdigest()[:10]
    return "%s-%s" % (prefix, digest)


def _ascii_id(text: str, prefix: str = "dec") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    if len(cleaned) >= 4:
        return cleaned[:48]
    digest = hashlib.sha1((text or str(time.time())).encode("utf-8")).hexdigest()[:8]
    return ("%s-%s-%s" % (prefix, cleaned, digest)).strip("-")


def _first_action(next_text: str) -> str:
    parts = [p.strip() for p in (next_text or "").split("→") if p.strip()]
    return parts[0] if parts else (next_text or "").strip()


class LoomindDB(ConnectionsMixin):
    """Thread-safe and process-safe SQLite workspace store."""

    def __init__(
        self,
        db_path: Path | str,
        config: SiteConfig,
        event_bus: Optional[EventBus] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.config = config
        self.instance_dir = Path(config.config_file).parent if getattr(config, "config_file", None) else self.db_path.parent
        self.event_bus = event_bus
        self.init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    slug TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT DEFAULT 'code',
                    path TEXT DEFAULT '',
                    status TEXT DEFAULT '进行',
                    domain TEXT DEFAULT '',
                    visibility TEXT DEFAULT 'public',
                    deadline TEXT DEFAULT '',
                    what TEXT DEFAULT '',
                    doing TEXT DEFAULT '',
                    next TEXT DEFAULT '',
                    note TEXT DEFAULT '',
                    parent TEXT DEFAULT '',
                    is_main INTEGER DEFAULT 0,
                    agent_claimable INTEGER DEFAULT 1,
                    detail_type TEXT DEFAULT 'engineering',
                    goal TEXT DEFAULT '',
                    brief TEXT DEFAULT '',
                    brief_refs_json TEXT DEFAULT '[]',
                    focus_json TEXT DEFAULT '{}',
                    blocks_json TEXT DEFAULT '{}',
                    issues_json TEXT DEFAULT '[]',
                    resources_json TEXT DEFAULT '[]',
                    progress_json TEXT DEFAULT '[]',
                    extra_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS claims (
                    slug TEXT PRIMARY KEY REFERENCES projects(slug) ON DELETE CASCADE,
                    claimed_by TEXT NOT NULL,
                    note TEXT DEFAULT '',
                    claimed_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    updated_at TEXT NOT NULL,
                    principal_id TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS claim_revisions (
                    slug TEXT PRIMARY KEY REFERENCES projects(slug) ON DELETE CASCADE,
                    revision INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT DEFAULT '',
                    kind TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL,
                    message_code TEXT,
                    message_params_json TEXT,
                    source TEXT NOT NULL DEFAULT '',
                    actor_label TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_events_slug_ts ON events(slug, created_ts DESC);
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(created_ts DESC);

                CREATE TABLE IF NOT EXISTS decisions (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT DEFAULT '',
                    project_label TEXT DEFAULT '',
                    question TEXT NOT NULL,
                    options_json TEXT NOT NULL,
                    evidence TEXT DEFAULT '',
                    impact TEXT DEFAULT '',
                    blocking INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'open',
                    resolution TEXT DEFAULT '',
                    resolution_evidence TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    closed_at TEXT DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS ideas (
                    slug TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    type TEXT DEFAULT '待整理',
                    stage TEXT DEFAULT '想法',
                    project_slug TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    body TEXT DEFAULT '',
                    shelved INTEGER DEFAULT 0,
                    source TEXT DEFAULT 'mcp',
                    summary_source TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );

                -- Keep source identifiers and thumbnails out of SELECT * and legacy exports.
                CREATE TABLE IF NOT EXISTS r8_covers (
                    project TEXT UNIQUE REFERENCES projects(slug) ON DELETE CASCADE,
                    idea TEXT UNIQUE REFERENCES ideas(slug) ON DELETE CASCADE,
                    descriptor TEXT NOT NULL,
                    thumbnail BLOB,
                    CHECK ((project IS NULL) <> (idea IS NULL))
                );

                CREATE TABLE IF NOT EXISTS idea_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idea_slug TEXT NOT NULL REFERENCES ideas(slug) ON DELETE CASCADE,
                    date TEXT NOT NULL,
                    text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS actions (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT DEFAULT '',
                    project_label TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    why TEXT DEFAULT '',
                    source TEXT DEFAULT '',
                    status TEXT DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS associations (
                    id TEXT PRIMARY KEY,
                    source_resource TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_revision INTEGER NOT NULL,
                    target_resource TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    target_revision INTEGER NOT NULL,
                    rationale TEXT NOT NULL,
                    limitations TEXT NOT NULL,
                    verification TEXT NOT NULL,
                    proposed_by TEXT NOT NULL,
                    reviewed_by TEXT NOT NULL DEFAULT '',
                    review_note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'candidate',
                    revision INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source_resource,source_id,source_revision,target_resource,target_id,target_revision)
                );

                CREATE TABLE IF NOT EXISTS project_preferences (
                    principal_id TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    flagged INTEGER NOT NULL DEFAULT 0,
                    tracking INTEGER NOT NULL DEFAULT 0,
                    layout TEXT NOT NULL DEFAULT 'gallery',
                    PRIMARY KEY(principal_id, slug)
                );

                CREATE TABLE IF NOT EXISTS annotations (
                    project_slug TEXT NOT NULL DEFAULT '',
                    source_resource TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    author_id TEXT NOT NULL,
                    author_label TEXT NOT NULL DEFAULT '',
                    flagged INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    source_revision INTEGER NOT NULL DEFAULT 0,
                    source_created_at TEXT NOT NULL DEFAULT '',
                    source_fingerprint TEXT NOT NULL DEFAULT '',
                    source_title TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_slug, source_resource, record_id, author_id)
                );
                CREATE INDEX IF NOT EXISTS idx_annotations_source
                    ON annotations(source_resource, record_id);
                CREATE INDEX IF NOT EXISTS idx_annotations_project
                    ON annotations(project_slug, updated_at DESC);

                CREATE TABLE IF NOT EXISTS plugin_data (
                    plugin_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    status TEXT DEFAULT 'ok',
                    error TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS plugin_registry (
                    plugin_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    heartbeat_timeout_seconds INTEGER NOT NULL,
                    stale_after_seconds INTEGER NOT NULL,
                    registered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plugin_runtime (
                    plugin_id TEXT PRIMARY KEY,
                    last_report_at TEXT NOT NULL,
                    last_success_at TEXT,
                    last_snapshot_at TEXT,
                    data_at TEXT,
                    collected_at TEXT,
                    collection_status TEXT NOT NULL,
                    report_status TEXT NOT NULL,
                    error TEXT NOT NULL,
                    consecutive_failures INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_runtime (
                    source_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    last_report_at TEXT NOT NULL,
                    last_success_at TEXT,
                    last_snapshot_at TEXT,
                    data_at TEXT,
                    error TEXT NOT NULL,
                    count INTEGER,
                    consecutive_failures INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plugin_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plugin_id TEXT NOT NULL,
                    report_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    collected_at TEXT,
                    source_results_json TEXT NOT NULL,
                    request_hash TEXT NOT NULL DEFAULT '',
                    UNIQUE(plugin_id, report_id)
                );
                CREATE INDEX IF NOT EXISTS idx_plugin_reports_history ON plugin_reports(plugin_id, id DESC);

                CREATE TABLE IF NOT EXISTS collector_receipts (
                    plugin_id TEXT NOT NULL,
                    report_id TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    principal_id TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL,
                    committed_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    PRIMARY KEY(plugin_id, report_id)
                );
                CREATE INDEX IF NOT EXISTS idx_collector_receipts_expiry ON collector_receipts(expires_at);

                CREATE TABLE IF NOT EXISTS site_kv (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS operation_receipts (
                    principal_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    committed_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    PRIMARY KEY (principal_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS idx_operation_receipts_expiry ON operation_receipts(expires_at);

                CREATE TABLE IF NOT EXISTS resource_sequences (
                    resource_id TEXT PRIMARY KEY,
                    next_value INTEGER NOT NULL
                );
                """
            )

            conn.execute("BEGIN IMMEDIATE")
            try:
                kv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(site_kv)")}
                if "revision" not in kv_cols:
                    conn.execute("ALTER TABLE site_kv ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
                project_cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)")}
                if "revision" not in project_cols:
                    conn.execute("ALTER TABLE projects ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
                claim_cols = {r["name"] for r in conn.execute("PRAGMA table_info(claims)")}
                if "principal_id" not in claim_cols:
                    conn.execute("ALTER TABLE claims ADD COLUMN principal_id TEXT NOT NULL DEFAULT ''")
                if "revision" not in claim_cols:
                    conn.execute("ALTER TABLE claims ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
                for table in ("decisions", "ideas", "idea_notes", "actions"):
                    cols = {r["name"] for r in conn.execute("PRAGMA table_info(" + table + ")")}
                    if "revision" not in cols:
                        conn.execute("ALTER TABLE " + table + " ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
                idea_cols = {r["name"] for r in conn.execute("PRAGMA table_info(ideas)")}
                if "summary_source" not in idea_cols:
                    conn.execute("ALTER TABLE ideas ADD COLUMN summary_source TEXT NOT NULL DEFAULT 'legacy'")
                decision_cols = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)")}
                if "resolution_evidence" not in decision_cols:
                    conn.execute("ALTER TABLE decisions ADD COLUMN resolution_evidence TEXT NOT NULL DEFAULT ''")
                report_cols = {r["name"] for r in conn.execute("PRAGMA table_info(plugin_reports)")}
                if "request_hash" not in report_cols:
                    conn.execute("ALTER TABLE plugin_reports ADD COLUMN request_hash TEXT NOT NULL DEFAULT ''")
                # Backfill a stable ID once for old schedule entries. Keep duplicate
                # date/title pairs as separate records; list order is the tie breaker.
                schedule = conn.execute("SELECT value_json FROM site_kv WHERE key='schedule'").fetchone()
                if schedule:
                    try:
                        schedule_data = json.loads(schedule["value_json"])
                        schedule_items = schedule_data.get("items") or []
                        max_schedule_id = 0
                        for item in schedule_items:
                            raw_id = str(item.get("id") or "") if isinstance(item, dict) else ""
                            if raw_id.startswith("schedule-") and raw_id[9:].isdigit():
                                max_schedule_id = max(max_schedule_id, int(raw_id[9:]))
                        changed_schedule = False
                        for item in schedule_items:
                            if not isinstance(item, dict):
                                continue
                            if not item.get("id"):
                                max_schedule_id += 1
                                item["id"] = "schedule-%04d" % max_schedule_id
                                changed_schedule = True
                            if "status" not in item:
                                item["status"] = "scheduled"
                                changed_schedule = True
                            if "source" not in item:
                                item["source"] = "legacy"
                                changed_schedule = True
                        if changed_schedule:
                            conn.execute(
                                "UPDATE site_kv SET value_json=?, revision=revision+1 WHERE key='schedule'",
                                (json.dumps(schedule_data, ensure_ascii=False),),
                            )
                        conn.execute(
                            "INSERT INTO resource_sequences(resource_id,next_value) VALUES('schedules',?) "
                            "ON CONFLICT(resource_id) DO UPDATE SET next_value=MAX(next_value,excluded.next_value)",
                            (max_schedule_id + 1,),
                        )
                    except (TypeError, json.JSONDecodeError, AttributeError):
                        # Leave corrupt legacy payloads untouched for explicit repair.
                        pass
                conn.execute(
                    "INSERT OR IGNORE INTO claim_revisions(slug, revision) SELECT slug, revision FROM claims"
                )
                for project_row in conn.execute("SELECT slug,issues_json,resources_json FROM projects").fetchall():
                    detail_changed = False
                    migrated = {}
                    for field, prefix in (("issues_json", "issue"), ("resources_json", "resource")):
                        try:
                            items = json.loads(project_row[field] or "[]")
                        except (TypeError, json.JSONDecodeError):
                            continue
                        if not isinstance(items, list):
                            continue
                        largest = 0
                        for item in items:
                            item_id = str(item.get("id") or "") if isinstance(item, dict) else ""
                            if item_id.startswith(prefix + "-") and item_id[len(prefix) + 1:].isdigit():
                                largest = max(largest, int(item_id[len(prefix) + 1:]))
                        field_changed = False
                        for item in items:
                            if isinstance(item, dict) and not item.get("id"):
                                largest += 1
                                item["id"] = "%s-%04d" % (prefix, largest)
                                field_changed = True
                        if field_changed:
                            migrated[field] = json.dumps(items, ensure_ascii=False)
                            detail_changed = True
                    if detail_changed:
                        conn.execute(
                            "UPDATE projects SET issues_json=COALESCE(?,issues_json),resources_json=COALESCE(?,resources_json),revision=revision+1 WHERE slug=?",
                            (migrated.get("issues_json"), migrated.get("resources_json"), project_row["slug"]),
                        )
                columns = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
                for name in ("message_code", "message_params_json", "source", "actor_label"):
                    if name not in columns:
                        conn.execute("ALTER TABLE events ADD COLUMN " + name + " TEXT")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise


    def _system_event(self, conn, code: str, params: dict) -> None:
        conn.execute("UPDATE events SET message_code=?, message_params_json=? WHERE id=last_insert_rowid()",
                     (code, json.dumps(params, ensure_ascii=False)))

    @staticmethod
    def _bump_claim_revision(conn: sqlite3.Connection, slug: str) -> int:
        conn.execute(
            "INSERT INTO claim_revisions(slug,revision) VALUES(?,1) "
            "ON CONFLICT(slug) DO UPDATE SET revision=claim_revisions.revision+1",
            (slug,),
        )
        return int(conn.execute("SELECT revision FROM claim_revisions WHERE slug=?", (slug,)).fetchone()[0])

    def _publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        if self.event_bus is not None:
            self.event_bus.publish(event_type, payload)

    def resolve_project_slug(self, conn: sqlite3.Connection, ref: str) -> str:
        raw = (ref or "").strip()
        if not raw:
            return ""
        rows = conn.execute("SELECT slug, name, parent FROM projects").fetchall()
        slugs = {r["slug"]: r for r in rows}

        # 1. Explicit alias configured in SiteConfig
        alias_target = self.config.project_aliases.get(raw)
        if alias_target and alias_target in slugs:
            return alias_target

        # 2. Exact slug
        if raw in slugs:
            return raw

        # 3. Case-insensitive slug
        lower = raw.lower()
        for s in slugs:
            if s.lower() == lower:
                return s

        # 4. Exact name
        for r in rows:
            if (r["name"] or "").strip() == raw:
                return r["slug"]

        # 5. Prefix before " · "
        ref_head = raw.split(" · ")[0].strip().lower()
        for r in rows:
            name_head = (r["name"] or "").split(" · ")[0].strip().lower()
            if name_head and (name_head == lower or name_head == ref_head):
                return r["slug"]

        # 6. Substring match preferring top-level projects
        top_first = sorted(rows, key=lambda r: (1 if r["parent"] else 0, -len(r["slug"])))
        for r in top_first:
            s_low = r["slug"].lower()
            n_low = (r["name"] or "").lower()
            if lower in n_low or (len(s_low) >= 3 and s_low in lower):
                return r["slug"]

        return ""

    def health_check(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return bool(row and row[0] == 1)

    # ── Core Agent Loop Operations ────────────────────────────────────────────

    def get_status(self, now_ts: Optional[float] = None) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else now_ts_val()
        with self._connect() as conn:
            proj_rows = conn.execute(
                "SELECT * FROM projects ORDER BY is_main DESC, CASE WHEN deadline = '' THEN 1 ELSE 0 END, deadline ASC, slug ASC"
            ).fetchall()

            claim_rows = conn.execute(
                """
                SELECT c.*, p.name AS project_name, p.next AS project_next, p.status AS project_status
                FROM claims c
                JOIN projects p ON p.slug = c.slug
                WHERE c.expires_at > ?
                ORDER BY c.claimed_at DESC
                """,
                (ts,),
            ).fetchall()

            open_decs = conn.execute(
                "SELECT * FROM decisions WHERE status = 'open' ORDER BY blocking DESC, created_at DESC"
            ).fetchall()

            recent_rows = conn.execute(
                "SELECT * FROM events ORDER BY created_ts DESC, id DESC LIMIT 15"
            ).fetchall()

        active_claim_slugs = {r["slug"] for r in claim_rows}
        blocking_slugs = {r["project_slug"] for r in open_decs if r["blocking"] and r["project_slug"]}

        focus = None
        available: List[Dict[str, Any]] = []
        for p in proj_rows:
            try:
                archived = bool(json.loads(p["extra_json"] or "{}").get("archived"))
            except (TypeError, json.JSONDecodeError, AttributeError):
                archived = False
            if p["is_main"] and focus is None and not archived:
                focus = {
                    "slug": p["slug"],
                    "name": p["name"],
                    "status": p["status"],
                    "deadline": p["deadline"] or None,
                    "days_left": days_until(p["deadline"]),
                    "doing": p["doing"],
                    "next": p["next"],
                }
            if (
                not p["parent"]
                and not archived
                and project_code(p["status"]) not in (None, "paused")
                and bool(p["agent_claimable"])
                and bool((p["next"] or "").strip())
                and p["slug"] not in active_claim_slugs
                and p["slug"] not in blocking_slugs
            ):
                available.append(
                    {
                        "slug": p["slug"],
                        "name": p["name"],
                        "action": _first_action(p["next"]),
                        "next": p["next"],
                        "status": p["status"],
                        "kind": p["kind"],
                        "visibility": p["visibility"],
                        "path": p["path"],
                        "domain": p["domain"],
                        "is_main": bool(p["is_main"]),
                        "from": "projects.next",
                    }
                )

        claimed: List[Dict[str, Any]] = []
        for c in claim_rows:
            c_ts = ts_from_iso(c["claimed_at"])
            since_min = max(0, int((ts - c_ts) // 60)) if c_ts else 0
            expires_in_min = max(0, int((float(c["expires_at"]) - ts + 59) // 60))
            claimed.append(
                {
                    "slug": c["slug"],
                    "name": c["project_name"],
                    "action": _first_action(c["project_next"]),
                    "by": c["claimed_by"],
                    "note": c["note"],
                    "claimed_at": c["claimed_at"],
                    "since_min": since_min,
                    "expires_in_min": expires_in_min,
                }
            )

        blocked: List[Dict[str, Any]] = []
        for d in open_decs:
            blocked.append(
                {
                    "id": d["id"],
                    "slug": d["project_slug"],
                    "project": d["project_label"] or d["project_slug"],
                    "question": d["question"],
                    "options": json.loads(d["options_json"] or "[]"),
                    "evidence": d["evidence"],
                    "impact": d["impact"],
                    "blocking": bool(d["blocking"]),
                    "why": "待拍板",
                }
            )

        recent: List[Dict[str, Any]] = []
        for ev in recent_rows:
            recent.append(
                {
                    "id": ev["id"],
                    "at": hhmm_from_iso(ev["created_at"]),
                    "date": date_from_iso(ev["created_at"]),
                    "slug": ev["slug"],
                    "kind": ev["kind"],
                    "actor": ev["actor"],
                    "what": ev["summary"],
                    "message_code": ev["message_code"],
                    "message_params": json.loads(ev["message_params_json"] or "{}"),
                }
            )

        return add_codes({
            "generated_at": iso_from_ts(ts),
            "focus": focus,
            "available": available,
            "claimed": claimed,
            "blocked": blocked,
            "recent": recent,
        })

    def claim(
        self,
        slug: str,
        note: str = "",
        by: str = "agent",
        ttl_min: Optional[int] = None,
        now_ts: Optional[float] = None,
        principal_id: str = "",
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else now_ts_val()
        ttl = int(ttl_min) if (ttl_min is not None and int(ttl_min) > 0) else self.config.claim_ttl_minutes
        actor = (by or "").strip() or "agent"
        clean_note = (note or "").strip()
        now_iso = iso_from_ts(ts)
        expires_at = ts + ttl * 60.0

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM claims WHERE expires_at <= ?", (ts,))
                proj = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
                if not proj:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "not_found", "slug": slug, "message_code": "operation.not_found"}
                if proj["parent"]:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "subproject",
                        "slug": slug,
                        "parent": proj["parent"],
                        "message_code": "operation.subproject",
                    }
                if project_code(proj["status"]) is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "unknown_status", "slug": slug}
                if project_code(proj["status"]) == "paused":
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "paused", "slug": slug, "message_code": "operation.paused"}
                if not proj["agent_claimable"]:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "not_claimable",
                        "slug": slug,
                        "message_code": "operation.not_claimable",
                    }

                blk = conn.execute(
                    "SELECT id, question FROM decisions WHERE project_slug = ? AND status = 'open' AND blocking = 1 LIMIT 1",
                    (slug,),
                ).fetchone()
                if blk:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "blocked",
                        "slug": slug,
                        "decision_id": blk["id"],
                        "question": blk["question"],
                        "message_code": "operation.blocked",
                    }

                from loomind_bench.core.r6_store import has_active_task_runs
                task_run = has_active_task_runs(conn, slug, ts)
                if task_run is not None:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "task_claimed",
                        "slug": slug,
                        "held_by_task": task_run["task_id"],
                        "held_by": task_run["actor_label"],
                        "workflow_id": task_run["workflow_id"],
                        "message_code": "operation.already_claimed",
                    }

                existing = conn.execute("SELECT * FROM claims WHERE slug = ?", (slug,)).fetchone()
                if existing:
                    same_owner = (
                        existing["principal_id"] == principal_id
                        if principal_id
                        else not existing["principal_id"] and existing["claimed_by"] == actor
                    )
                    if same_owner:
                        new_note = clean_note or existing["note"]
                        claim_revision = self._bump_claim_revision(conn, slug)
                        conn.execute(
                            "UPDATE claims SET claimed_by = ?, principal_id = ?, note = ?, expires_at = ?, updated_at = ?, revision = ? WHERE slug = ?",
                            (actor, principal_id, new_note, expires_at, now_iso, claim_revision, slug),
                        )
                        conn.execute("COMMIT")
                        res = {
                            "ok": True,
                            "renewed": True,
                            "slug": slug,
                            "by": actor,
                            "note": new_note,
                            "claimed_at": existing["claimed_at"],
                            "expires_in_min": ttl,
                        }
                        self._publish("claim", res)
                        return res

                    c_ts = ts_from_iso(existing["claimed_at"])
                    since_min = max(0, int((ts - c_ts) // 60)) if c_ts else 0
                    exp_in = max(0, int((float(existing["expires_at"]) - ts + 59) // 60))
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "already_claimed",
                        "slug": slug,
                        "claimed_by": existing["claimed_by"],
                        "note": existing["note"],
                        "since_min": since_min,
                        "expires_in_min": exp_in,
                        "message_code": "operation.already_claimed",
                    }

                claim_revision = self._bump_claim_revision(conn, slug)
                conn.execute(
                    "INSERT INTO claims (slug, claimed_by, note, claimed_at, expires_at, updated_at, principal_id, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (slug, actor, clean_note, now_iso, expires_at, now_iso, principal_id, claim_revision),
                )
                ev_summary = clean_note or ("认领：" + _first_action(proj["next"]))
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (slug, "claim", actor, ev_summary, proj["next"], now_iso, ts),
                )
                if not clean_note:
                    self._system_event(conn, "event.claim", {"action": _first_action(proj["next"])})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        res = {
            "ok": True,
            "renewed": False,
            "slug": slug,
            "by": actor,
            "note": clean_note,
            "claimed_at": now_iso,
            "expires_in_min": ttl,
        }
        self._publish("claim", res)
        return res

    def release(
        self,
        slug: str,
        by: str = "",
        force: bool = False,
        now_ts: Optional[float] = None,
        principal_id: str = "",
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else now_ts_val()
        now_iso = iso_from_ts(ts)
        actor = (by or "").strip()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM claims WHERE expires_at <= ?", (ts,))
                existing = conn.execute("SELECT * FROM claims WHERE slug = ?", (slug,)).fetchone()
                if not existing:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "not_claimed", "slug": slug, "message_code": "operation.not_claimed"}
                owner_matches = (
                    existing["principal_id"] == principal_id
                    if principal_id
                    else not actor or existing["claimed_by"] == actor
                )
                if not force and not owner_matches:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "reason": "held_by_other",
                        "slug": slug,
                        "claimed_by": existing["claimed_by"],
                        "message_code": "operation.held_by_other",
                    }

                self._bump_claim_revision(conn, slug)
                conn.execute("DELETE FROM claims WHERE slug = ?", (slug,))
                ev_actor = actor or existing["claimed_by"]
                ev_summary = "管理员释放锁定" if force else "归还任务"
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (slug, "release", ev_actor, ev_summary, existing["note"], now_iso, ts),
                )
                self._system_event(conn, "event.force_release" if force else "event.release", {})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        res = {"ok": True, "slug": slug, "released_from": existing["claimed_by"]}
        self._publish("release", res)
        return res

    def record_progress(
        self,
        slug: str,
        text: str,
        next_step: Optional[str] = None,
        by: str = "agent",
        release: bool = False,
        now_ts: Optional[float] = None,
        principal_id: str = "",
    ) -> Dict[str, Any]:
        validate_progress_text(text, self.config, next_step)
        ts = now_ts if now_ts is not None else now_ts_val()
        now_iso = iso_from_ts(ts)
        actor = (by or "").strip() or "agent"
        clean_text = text.strip()
        clean_next = next_step.strip() if (next_step is not None and next_step.strip()) else None

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                proj = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
                if not proj:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "reason": "not_found", "slug": slug, "message_code": "operation.not_found"}

                if principal_id:
                    conn.execute("DELETE FROM claims WHERE expires_at <= ?", (ts,))
                    claim = conn.execute("SELECT * FROM claims WHERE slug = ?", (slug,)).fetchone()
                    if claim:
                        owner = claim["principal_id"] or claim["claimed_by"]
                        legacy_human_claim = (
                            principal_id == "human:workspace"
                            and not claim["principal_id"]
                            and claim["claimed_by"] in ("web", "workspace-user")
                        )
                        if owner != principal_id and not legacy_human_claim:
                            conn.execute("ROLLBACK")
                            return {
                                "ok": False,
                                "reason": "held_by_other",
                                "slug": slug,
                                "message_code": "operation.held_by_other",
                            }

                if clean_next is not None:
                    conn.execute(
                        "UPDATE projects SET doing = ?, next = ?, updated_at = ?, revision = revision + 1 WHERE slug = ?",
                        (clean_text, clean_next, now_iso, slug),
                    )
                else:
                    conn.execute(
                        "UPDATE projects SET doing = ?, updated_at = ?, revision = revision + 1 WHERE slug = ?",
                        (clean_text, now_iso, slug),
                    )

                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (slug, "progress", actor, clean_text, clean_next or "", now_iso, ts),
                )

                released = False
                if release:
                    conn.execute("DELETE FROM claims WHERE expires_at <= ?", (ts,))
                    existing = conn.execute("SELECT * FROM claims WHERE slug = ?", (slug,)).fetchone()
                    owner_matches = False
                    if existing:
                        owner_matches = (
                            existing["principal_id"] == principal_id
                            if principal_id
                            else not actor or existing["claimed_by"] == actor or actor == "web"
                        )
                    if existing and owner_matches:
                        self._bump_claim_revision(conn, slug)
                        conn.execute("DELETE FROM claims WHERE slug = ?", (slug,))
                        conn.execute(
                            "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (slug, "release", actor, "完成并归还", clean_text, now_iso, ts),
                        )
                        self._system_event(conn, "event.completed", {})
                        released = True

                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        res = {
            "ok": True,
            "slug": slug,
            "doing": clean_text,
            "next": clean_next if clean_next is not None else proj["next"],
            "released": released,
        }
        self._publish("progress", res)
        return res

    def get_timeline(self, slug: str = "", days: int = 7, now_ts: Optional[float] = None) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else now_ts_val()
        days_int = max(1, min(365, int(days or 7)))
        cutoff_ts = ts - days_int * 86400.0
        cutoff_date = datetime.fromtimestamp(cutoff_ts).astimezone().strftime("%Y-%m-%d")
        target_slug = (slug or "").strip()

        with self._connect() as conn:
            proj_rows = conn.execute("SELECT slug, name, visibility FROM projects").fetchall()
            proj_map = {r["slug"]: dict(r) for r in proj_rows}

            if target_slug:
                ev_rows = conn.execute(
                    "SELECT * FROM events WHERE slug = ? AND created_ts >= ? ORDER BY created_ts DESC, id DESC",
                    (target_slug, cutoff_ts),
                ).fetchall()
            else:
                ev_rows = conn.execute(
                    "SELECT * FROM events WHERE created_ts >= ? ORDER BY created_ts DESC, id DESC",
                    (cutoff_ts,),
                ).fetchall()

            _act_pid = getattr(self.config, "activity_plugin_id", "desktop-git")
            _evd_pid = getattr(self.config, "evidence_plugin_id", "legacy-evidence")
            git_row = conn.execute(
                "SELECT payload_json FROM plugin_data WHERE plugin_id = ?", (_act_pid,)
            ).fetchone()
            if not git_row:
                git_row = conn.execute(
                    "SELECT payload_json FROM plugin_data WHERE plugin_id = ?", (_evd_pid,)
                ).fetchone()
            if not git_row:
                git_row = conn.execute(
                    "SELECT payload_json FROM plugin_data WHERE plugin_id = 'git-tracker'"
                ).fetchone()

        items: List[Dict[str, Any]] = []
        for ev in ev_rows:
            pinfo = proj_map.get(ev["slug"]) or {}
            items.append(
                {
                    "source": "event",
                    "slug": ev["slug"],
                    "project_name": pinfo.get("name") or ev["slug"],
                    "kind": ev["kind"],
                    "actor": ev["actor"],
                    "summary": ev["summary"],
                    "message_code": ev["message_code"],
                    "message_params": json.loads(ev["message_params_json"] or "{}"),
                    "detail": ev["detail"],
                    "hash": "",
                    "date": date_from_iso(ev["created_at"]),
                    "at": hhmm_from_iso(ev["created_at"]),
                    "created_at": ev["created_at"],
                    "internal": pinfo.get("visibility") == "internal",
                    "_sort": float(ev["created_ts"]),
                }
            )

        if git_row:
            try:
                gdata = json.loads(git_row["payload_json"] or "{}")
            except Exception:
                gdata = {}
            projs = gdata.get("projects") or {}
            for pslug, pblk in projs.items():
                if target_slug and pslug != target_slug:
                    continue
                if not isinstance(pblk, dict):
                    continue
                pinfo = proj_map.get(pslug) or {}
                internal = (pblk.get("visibility") == "internal") or (pinfo.get("visibility") == "internal")
                for c in pblk.get("commits") or []:
                    d = str(c.get("d") or "")
                    if not d or d < cutoff_date:
                        continue
                    c_ts = c.get("ts")
                    if c_ts is None:
                        try:
                            c_ts = datetime.strptime(d, "%Y-%m-%d").timestamp()
                        except Exception:
                            c_ts = 0.0
                    items.append(
                        {
                            "source": "git",
                            "slug": pslug,
                            "project_name": pinfo.get("name") or pslug,
                            "kind": "commit",
                            "actor": "git",
                            "summary": "内部项目提交（细节不公开）" if internal else str(c.get("s") or ""),
                            "message_code": "event.internal_commit" if internal else None,
                            "message_params": {},
                            "detail": "",
                            "hash": "" if internal else str(c.get("h") or ""),
                            "date": d,
                            "at": str(c.get("at") or ""),
                            "created_at": d,
                            "internal": internal,
                            "_sort": float(c_ts),
                        }
                    )

        # 采集器聚合好的 activities（desktop-git 等），每条带 at
        if git_row:
            try:
                gdata2 = json.loads(git_row["payload_json"] or "{}")
            except Exception:
                gdata2 = {}
            for a in gdata2.get("activities") or []:
                if not isinstance(a, dict):
                    continue
                d = str(a.get("date") or "")
                if not d or d < cutoff_date:
                    continue
                pslug = str(a.get("slug") or "")
                if target_slug and pslug != target_slug:
                    continue
                pinfo = proj_map.get(pslug) or {}
                internal = bool(a.get("internal")) or (pinfo.get("visibility") == "internal")
                try:
                    c_ts = datetime.strptime(d, "%Y-%m-%d").timestamp()
                except Exception:
                    c_ts = 0.0
                items.append(
                    {
                        "source": "git",
                        "slug": pslug,
                        "project_name": a.get("project") or pinfo.get("name") or pslug,
                        "kind": "commit",
                        "actor": "git",
                        "summary": "内部项目提交（细节不公开）" if internal else str(a.get("text") or ""),
                        "message_code": "event.internal_commit" if internal else None,
                        "detail": "",
                        "hash": "" if internal else str(a.get("h") or ""),
                        "date": d,
                        "at": str(a.get("at") or ""),
                        "created_at": d,
                        "internal": internal,
                        "_sort": float(c_ts),
                    }
                )

        # 插件上报（按 天+插件 聚合；失败单列）
        try:
            with self._connect() as _conn2:
                pr_rows = _conn2.execute(
                    "SELECT plugin_id, status, error, received_at FROM plugin_reports "
                    "WHERE received_at >= ? ORDER BY received_at DESC",
                    (cutoff_date,),
                ).fetchall()
        except Exception:
            pr_rows = []
        _agg = {}
        for r in pr_rows:
            d = str(r["received_at"] or "")[:10]
            if not d:
                continue
            pid = str(r["plugin_id"])
            a = _agg.setdefault((d, pid), {"n": 0, "failed": 0, "last": "", "err": ""})
            a["n"] += 1
            if not a["last"] or str(r["received_at"]) > a["last"]:
                a["last"] = str(r["received_at"])
            if str(r["status"]) != "ok":
                a["failed"] += 1
                a["err"] = str(r["error"] or "")
        for (d, pid), a in _agg.items():
            if target_slug:
                continue
            try:
                c_ts = datetime.strptime(d, "%Y-%m-%d").timestamp() + 1
            except Exception:
                c_ts = 0.0
            ok_n = a["n"] - a["failed"]
            summary = ("采集上报 %d 次" % ok_n) if a["failed"] == 0 else (
                "采集上报 %d 次，失败 %d 次：%s" % (ok_n, a["failed"], a["err"][:60]))
            items.append(
                {
                    "source": "plugin",
                    "slug": "",
                    "project_name": pid,
                    "kind": "ingest",
                    "actor": pid,
                    "summary": summary,
                    "detail": "",
                    "hash": "",
                    "date": d,
                    "at": str(a["last"])[11:16],
                    "created_at": a["last"],
                    "internal": False,
                    "_sort": float(c_ts),
                }
            )

        items.sort(key=lambda x: (x["date"], x["_sort"], x["at"]), reverse=True)
        for it in items:
            it.pop("_sort", None)

        return {
            "slug": target_slug,
            "days": days_int,
            "count": len(items),
            "items": items,
        }

    def upsert_idea(
        self,
        title: str,
        type: str = "",
        stage: Optional[str] = None,
        body: str = "",
        project: str = "",
        summary: str = "",
        by: str = "agent",
        now_ts: Optional[float] = None,
        stage_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_title = (title or "").strip()
        clean_type = (type or "").strip()
        try:
            clean_stage = legacy_stage(stage, stage_code)
        except ValueError as exc:
            code = "validation.stage_conflict" if "conflict" in str(exc) else "validation.enum"
            raise StyleValidationError([issue(code, "stage")]) from exc
        clean_body = (body or "").strip()
        clean_summary = (summary or "").strip()
        if not clean_summary and clean_body:
            plain = re.sub(r"[#>*`\-\[\]\(\)!|]", " ", clean_body)
            plain = re.sub(r"\s+", " ", plain).strip()
            clean_summary = plain[:140]
        validate_idea_input(clean_title, clean_stage, clean_body, clean_summary, self.config)

        ts = now_ts if now_ts is not None else now_ts_val()
        now_iso = iso_from_ts(ts)
        actor = (by or "").strip() or "agent"
        slug = _slugify(clean_title, "idea")

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                proj_slug = self.resolve_project_slug(conn, project) if (project or "").strip() else ""
                existing = conn.execute("SELECT created_at FROM ideas WHERE slug = ?", (slug,)).fetchone()
                created_at = existing["created_at"] if existing else now_iso
                conn.execute(
                    """
                    INSERT INTO ideas (slug, title, type, stage, project_slug, summary, body, shelved, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'mcp', ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        title = excluded.title,
                        type = excluded.type,
                        stage = excluded.stage,
                        project_slug = excluded.project_slug,
                        summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE ideas.summary END,
                        body = CASE WHEN excluded.body != '' THEN excluded.body ELSE ideas.body END,
                        updated_at = excluded.updated_at
                    """,
                    (slug, clean_title, clean_type, clean_stage, proj_slug, clean_summary, clean_body, created_at, now_iso),
                )
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (proj_slug, "idea", actor, "记录想法：%s（%s/%s）" % (clean_title, clean_type, clean_stage), slug, now_iso, ts),
                )
                self._system_event(conn, "event.idea", {"title": clean_title})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        res = {
            "ok": True,
            "slug": slug,
            "title": clean_title,
            "type": clean_type,
            "stage": clean_stage,
            "project_slug": proj_slug,
            "updated_at": now_iso,
        }
        res["stage_code"] = normalize_stage_code(clean_stage)
        self._publish("idea", res)
        return res

    def create_decision(
        self,
        question: str,
        options: List[str],
        project: str,
        evidence: str = "",
        impact: str = "",
        blocking: bool = False,
        by: str = "agent",
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        clean_q = (question or "").strip()
        clean_opts = [str(o).strip() for o in (options or []) if str(o).strip()]
        clean_ev = (evidence or "").strip()
        clean_imp = (impact or "").strip()
        validate_decision_input(clean_q, clean_opts, clean_ev, clean_imp, self.config)

        ts = now_ts if now_ts is not None else now_ts_val()
        now_iso = iso_from_ts(ts)
        actor = (by or "").strip() or "agent"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                proj_slug = self.resolve_project_slug(conn, project)
                base_id = _ascii_id((proj_slug or "dec") + "-" + clean_q[:24], "dec")
                did = base_id
                suffix = 2
                while conn.execute("SELECT 1 FROM decisions WHERE id = ?", (did,)).fetchone():
                    did = "%s-%d" % (base_id, suffix)
                    suffix += 1

                conn.execute(
                    """
                    INSERT INTO decisions (id, project_slug, project_label, question, options_json, evidence, impact, blocking, status, resolution, created_at, closed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', '', ?, '')
                    """,
                    (
                        did,
                        proj_slug,
                        (project or "").strip() or proj_slug,
                        clean_q,
                        json.dumps(clean_opts, ensure_ascii=False),
                        clean_ev,
                        clean_imp,
                        1 if blocking else 0,
                        now_iso,
                    ),
                )
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (proj_slug, "decision", actor, "新增待拍板：%s" % clean_q, did, now_iso, ts),
                )
                self._system_event(conn, "event.decision", {"question": clean_q})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        res = {
            "ok": True,
            "id": did,
            "project_slug": proj_slug,
            "question": clean_q,
            "blocking": bool(blocking),
        }
        self._publish("decision", res)
        return res

    def ingest_plugin(
        self,
        plugin_id: str,
        payload: Dict[str, Any],
        status: str = "ok",
        error: str = "",
        now_ts: Optional[float] = None,
        schema_version: str = "1.0",
        report_id: Optional[str] = None,
        collected_at: Optional[str] = None,
        data_at: Optional[str] = None,
        source_results: Optional[List[Dict[str, Any]]] = None,
        principal_id: str = "legacy:writer",
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else now_ts_val()
        now_iso = iso_from_ts(ts)
        pid = validate_plugin_id(plugin_id)
        report = IngestRequest.model_validate(dict(schema_version=schema_version,
            report_id=report_id or str(uuid.uuid4()),
            collected_at=collected_at, data_at=data_at, source_results=source_results or [],
            status=status, error=error, payload=payload))
        report_doc = report.model_dump(mode="json")
        report_hash = hashlib.sha256(json.dumps(report_doc, ensure_ascii=False, sort_keys=True,
                                                separators=(",", ":")).encode("utf-8")).hexdigest()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = conn.execute(
                    "SELECT request_hash,result_json,expires_at FROM collector_receipts WHERE plugin_id=? AND report_id=?",
                    (pid, report.report_id),
                ).fetchone()
                if prior and float(prior["expires_at"]) > ts:
                    if prior["request_hash"] != report_hash:
                        raise ConnectionConflict("report_id was already used with different content")
                    result = json.loads(prior["result_json"])
                    result["duplicate"] = True
                    conn.execute("ROLLBACK")
                    return result
                if prior:
                    conn.execute("DELETE FROM collector_receipts WHERE plugin_id=? AND report_id=?",
                                 (pid, report.report_id))
                res, duplicate = self._record_plugin_report(conn, pid, report, ts, report_hash)
                if duplicate:
                    conn.execute(
                        "INSERT INTO collector_receipts(plugin_id,report_id,request_hash,principal_id,result_json,committed_at,expires_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (pid, report.report_id, report_hash, principal_id, json.dumps(res, ensure_ascii=False),
                         now_iso, ts + 30 * 24 * 60 * 60),
                    )
                    conn.execute("COMMIT")
                    return res
                if status in ("ok", "partial"):
                    conn.execute(
                        """
                        INSERT INTO plugin_data (plugin_id, payload_json, status, error, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(plugin_id) DO UPDATE SET
                            payload_json = excluded.payload_json,
                            status = excluded.status,
                            error = excluded.error,
                            updated_at = excluded.updated_at
                        """,
                        (pid, json.dumps(payload or {}, ensure_ascii=False), status, error, now_iso),
                    )


                conn.execute(
                    "DELETE FROM collector_receipts WHERE expires_at<=?", (ts,)
                )
                conn.execute(
                    "INSERT INTO collector_receipts(plugin_id,report_id,request_hash,principal_id,result_json,committed_at,expires_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (pid, report.report_id, report_hash, principal_id, json.dumps(res, ensure_ascii=False),
                     now_iso, ts + 30 * 24 * 60 * 60),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

        self._publish("ingest", res)
        return res

    # ── Read Helpers for Web UI & Exports ─────────────────────────────────────

    def list_projects(self, include_children: bool = True) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            sql = "SELECT * FROM projects"
            if not include_children:
                sql += " WHERE parent = '' OR parent IS NULL"
            sql += " ORDER BY is_main DESC, CASE WHEN deadline = '' THEN 1 ELSE 0 END, deadline ASC, slug ASC"
            rows = conn.execute(sql).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["brief_refs"] = json.loads(d.pop("brief_refs_json") or "[]")
            d["focus"] = json.loads(d.pop("focus_json") or "{}")
            d["blocks"] = json.loads(d.pop("blocks_json") or "{}")
            d["issues"] = json.loads(d.pop("issues_json") or "[]")
            d["resources"] = json.loads(d.pop("resources_json") or "[]")
            d["progress"] = json.loads(d.pop("progress_json") or "[]")
            d["extra"] = json.loads(d.pop("extra_json") or "{}")
            d["days_left"] = days_until(d.get("deadline") or "")
            out.append(d)
        return add_codes(out)

    def project_preferences(self, principal_id: str, visible) -> Dict[str, Any]:
        allowed = set(visible) | {""}
        with self._connect() as conn:
            return {r["slug"]: dict(flagged=bool(r["flagged"]), tracking=bool(r["tracking"]), layout=r["layout"])
                    for r in conn.execute("SELECT * FROM project_preferences WHERE principal_id=?", (principal_id,))
                    if r["slug"] in allowed}

    def set_project_preference(self, principal_id: str, slug: str, field: str, value: Any):
        if not principal_id or not ((field in ("tracking", "flagged") and slug and type(value) is bool)
                                    or (field == "layout" and not slug and value in ("gallery", "list"))):
            raise ValueError("项目偏好无效")
        with self._connect() as conn:
            conn.execute(f"INSERT INTO project_preferences(principal_id,slug,{field}) VALUES(?,?,?) "
                         f"ON CONFLICT(principal_id,slug) DO UPDATE SET {field}=excluded.{field}",
                         (principal_id, slug, value))
        self._publish("project_preferences", {})
        return self.project_preferences(principal_id, [slug])[slug]

    def get_project(self, slug: str) -> Optional[Dict[str, Any]]:
        for p in self.list_projects(include_children=True):
            if p["slug"] == slug:
                return p
        return None

    def list_decisions(
        self,
        status: Optional[str] = None,
        *,
        project_slug: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        filters = []
        params: list[str] = []
        if status:
            filters.append("status = ?")
            params.append(status)
        if project_slug:
            filters.append("project_slug = ?")
            params.append(project_slug)
        where = (" WHERE " + " AND ".join(filters)) if filters else ""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions" + where + " ORDER BY status ASC, blocking DESC, created_at DESC",
                params,
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["options"] = json.loads(d.pop("options_json") or "[]")
            d["blocking"] = bool(d["blocking"])
            out.append(d)
        return add_codes(out)

    def list_ideas(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM ideas ORDER BY updated_at DESC, slug ASC").fetchall()
            notes = conn.execute("SELECT * FROM idea_notes ORDER BY date ASC, id ASC").fetchall()
        notes_map: Dict[str, List[Dict[str, Any]]] = {}
        for n in notes:
            notes_map.setdefault(n["idea_slug"], []).append(dict(n))
        out = []
        for r in rows:
            d = dict(r)
            d["notes"] = notes_map.get(d["slug"], [])
            out.append(d)
        return add_codes(out)

    def list_actions(self, project_slug: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if project_slug:
                rows = conn.execute(
                    "SELECT * FROM actions WHERE project_slug = ? ORDER BY created_at DESC",
                    (project_slug,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM actions ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def list_plugin_data(self) -> Dict[str, Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM plugin_data ORDER BY plugin_id ASC").fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            try:
                payload = json.loads(r["payload_json"] or "{}")
            except Exception:
                payload = {}
            out[r["plugin_id"]] = {
                "plugin_id": r["plugin_id"],
                "status": r["status"],
                "error": r["error"],
                "updated_at": r["updated_at"],
                "payload": payload,
            }
        return out

    def get_plugin_data(self, plugin_id: str) -> Optional[Dict[str, Any]]:
        return self.list_plugin_data().get(plugin_id)

    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM site_kv WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default

    def set_kv(self, key: str, value: Any, now_ts: Optional[float] = None) -> None:
        if key.startswith('page:'):
            raise ValueError('Page data must be written through PageStore with a revision')
        now_iso = iso_from_ts(now_ts)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if key == "sources" and isinstance(value, dict):
                    old = conn.execute("SELECT value_json FROM site_kv WHERE key='sources'").fetchone()
                    previous = json.loads(old[0]).get("sources", []) if old else []
                    merged = {s["id"]: s for s in value.get("sources", [])}
                    for source in previous:
                        if source.get("plugin_id"):
                            merged[source["id"]] = {**merged.get(source["id"], {}), **source}
                    value = {**value, "sources": list(merged.values())}
                conn.execute(
                    """
                    INSERT INTO site_kv (key, value_json, updated_at, revision)
                    VALUES (?, ?, ?, 1)
                    ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at,
                        revision = site_kv.revision + 1
                    """,
                    (key, json.dumps(value, ensure_ascii=False), now_iso),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    def append_schedule(
        self,
        date: str,
        title: str,
        time: str = "",
        note: str = "",
        by: str = "",
    ) -> Dict[str, Any]:
        """写入/更新一条日程（同 date+title 覆盖），存 site_kv['schedule'].items。"""
        date = (date or "").strip()
        title = (title or "").strip()
        if not date or not title:
            raise ValueError("date 与 title 均不能为空")
        now_ts = now_ts_val()
        now_iso = iso_from_ts(now_ts)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT value_json FROM site_kv WHERE key='schedule'").fetchone()
                data = json.loads(row["value_json"]) if row else {}
                items = [i for i in (data.get("items") or [])
                         if not (str(i.get("date")) == date and str(i.get("title")) == title)]
                items.append({"date": date, "title": title, "time": time or "", "note": note or ""})
                items.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("time") or "")))
                data["items"] = items
                data["updated_at"] = date
                conn.execute(
                    "INSERT INTO site_kv (key, value_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    ("schedule", json.dumps(data, ensure_ascii=False), now_iso),
                )
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) "
                    "VALUES (?, 'schedule', ?, ?, '', ?, ?)",
                    ("", by or "agent", "%s %s" % (date, title), now_iso, now_ts),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        return {"ok": True, "date": date, "title": title, "count": len(items)}

    def upsert_project_detail(
        self,
        slug: str,
        blocks: Optional[Dict[str, Any]] = None,
        issues: Optional[List[Dict[str, Any]]] = None,
        resources: Optional[List[Dict[str, Any]]] = None,
        next_step: Optional[str] = None,
        by: str = "",
    ) -> Dict[str, Any]:
        """合并写入项目详情块（按块名覆盖，其余保留），可同时更新 next。"""
        now_ts = now_ts_val()
        now_iso = iso_from_ts(now_ts)
        with self._connect() as conn:
            resolved = self.resolve_project_slug(conn, slug or "")
            if not resolved:
                return {"ok": False, "reason": "project_not_found", "slug": slug}
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT blocks_json, issues_json, resources_json FROM projects WHERE slug=?",
                    (resolved,),
                ).fetchone()

                def _load(raw):
                    try:
                        return json.loads(raw) if raw else None
                    except Exception:
                        return None

                cur_blocks = _load(row["blocks_json"] if row else None) or {}
                cur_issues = _load(row["issues_json"] if row else None) or []
                cur_res = _load(row["resources_json"] if row else None) or []

                if isinstance(blocks, dict):
                    for k, v in blocks.items():
                        cur_blocks[str(k)] = v
                if isinstance(issues, list):
                    cur_issues = issues + [i for i in cur_issues if i not in issues]
                if isinstance(resources, list):
                    cur_res = resources + [i for i in cur_res if i not in resources]

                sets = ["blocks_json=?", "issues_json=?", "resources_json=?", "updated_at=?", "revision=revision+1"]
                vals = [json.dumps(cur_blocks, ensure_ascii=False),
                        json.dumps(cur_issues, ensure_ascii=False),
                        json.dumps(cur_res, ensure_ascii=False), now_iso]
                if next_step is not None:
                    sets.insert(0, "next=?")
                    vals.insert(0, str(next_step))
                conn.execute("UPDATE projects SET %s WHERE slug=?" % ", ".join(sets), vals + [resolved])

                changed = ", ".join(list(blocks.keys()) if isinstance(blocks, dict) else []) or "detail"
                conn.execute(
                    "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) "
                    "VALUES (?, 'progress', ?, ?, '', ?, ?)",
                    (resolved, by or "agent", "详情更新：%s" % changed, now_iso, now_ts),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        return {"ok": True, "slug": resolved,
                "blocks": len(cur_blocks), "issues": len(cur_issues), "resources": len(cur_res)}

    def render_llms_txt(self, locale: Optional[str] = None) -> str:
        from loomind_bench.i18n import LocaleContext
        from loomind_bench.i18n.messages import present_result
        ctx = LocaleContext(locale or self.config.agent_locale, self.config.display_time_zone)
        t = ctx.t
        st = present_result(self.get_status(), ctx)
        lines = ["# " + self.config.site_title + " · " + t("Workspace export"), "",
                 t("Generated: %(time)s", time=st["generated_at"]),
                 "/now · /now.json · /mcp", "", "## " + t("Collaboration")]
        if st["focus"]:
            f = st["focus"]
            lines.append(t("Focus: %(name)s", name=f["name"]))
            lines.append(t("Next: %(text)s", text=f["next"]))
            lines.append(t("Status: %(status)s · Deadline: %(deadline)s · Days remaining: %(days)s",
                           status=ctx.project_label(f["status"]), deadline=f.get("deadline") or "—", days=f.get("days_left") if f.get("days_left") is not None else "—"))
        for c in st["claimed"]:
            lines.append(t("Claim: %(slug)s · %(actor)s · %(minutes)s min remaining · %(action)s", slug=c["slug"], actor=c["by"], minutes=c["expires_in_min"], action=c.get("note") or c["action"]))
        for a in st["available"]:
            lines.append(t("Available: %(slug)s · %(action)s", slug=a["slug"], action=a["action"]))
        for r in st["recent"]:
            lines.append("- %s [%s] %s" % (r["date"], r["actor"], r["what"]))
        lines.extend(["", "## " + t("Projects")])
        for p in self.list_projects():
            internal = p.get("visibility") == "internal"
            clean = lambda value: redact_text(value or "", self.config) if internal else value or ""
            lines.append("### %s (`%s`, %s)" % (clean(p["name"]), p["slug"], ctx.project_label(p["status"])))
            for label, field in ((N_("Purpose"), "what"), (N_("Current status"), "doing"), (N_("Next step"), "next"), (N_("Deadline"), "deadline")):
                if p.get(field):
                    lines.append("- %s: %s" % (t(label), clean(p[field])))
            if not internal and p.get("path"):
                lines.append("- %s: %s" % (t("Path"), redact_text(p["path"], self.config)))
        lines.extend(["", "## " + t("Open decisions")])
        for d in self.list_decisions(status="open"):
            lines.append("- [%s] %s (`%s`%s)" % (d["id"], redact_text(d["question"], self.config), d["project_slug"] or d["project_label"], " · " + t("Blocking") if d["blocking"] else ""))
            lines.extend("  - " + redact_text(option, self.config) for option in d["options"])
        lines.extend(["", "## " + t("Ideas")])
        for idea in self.list_ideas()[:80]:
            lines.append("- %s (%s / %s): %s" % (idea["title"], idea["type"] or t("Uncategorized"), ctx.stage_label(idea["stage"]), idea["summary"]))
        lines.extend(["", "## " + t("Actions")])
        lines.extend("- %s (%s)" % (redact_text(action["title"], self.config), action["project_slug"] or action["project_label"]) for action in self.list_actions()[:80])
        lines.extend(["", "## " + t("Connections")])
        connections = self.get_connections(locale=ctx.locale)
        for plugin in connections["plugins"]:
            lines.append("- `%s`: %s — %s · %s" % (plugin["plugin_id"], plugin["health"], plugin["reason"], t("Last report: %(time)s", time=plugin["last_report_at"] or t("Unknown"))))
        for source in connections["sources"]:
            lines.append("- `%s`: %s (%s)" % (source["id"], source["health"], source.get("plugin_id") or t("Unbound")))
        return "\n".join(lines) + "\n"
