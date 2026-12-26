"""R6 core store: task-level claims/runs, timing, workflow versions, preflight & atomic locking."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from loomind_bench.core.db import iso_from_ts
from loomind_bench.core.r6_workflow import (
    MAX_INPUT_BYTES,
    WorkflowError,
    apply_patch_changes,
    detect_merge_risk,
    diff_graphs,
    downstream_tasks,
    export_mermaid_flowchart,
    merge_mermaid_with_fields,
    normalize_scope,
    parse_mermaid_flowchart,
    scope_conflict_reason,
    validate_task_id,
    validate_workflow_graph,
    validate_workflow_id,
)

DEFAULT_LEASE_MIN = 30
HEARTBEAT_INTERVAL_SEC = 300  # 5 min
HEARTBEAT_MISS_THRESHOLD = 2  # 2 consecutive misses => liveness="unknown"
HEARTBEAT_TIMEOUT_SEC = HEARTBEAT_INTERVAL_SEC * HEARTBEAT_MISS_THRESHOLD
ADHOC_WORKFLOW_ID = "adhoc"

BUDGET_INDEX_BYTES = 4096
BUDGET_START_PACK_BYTES = 6144
BUDGET_UNCHANGED_BYTES = 512
BUDGET_CHANGES_BYTES = 2048

ACTIVE_RUN_STATES = ("claimed", "working", "waiting_human", "waiting_dependency", "paused", "offline")
MUTEX_HOLDING_STATES = ("claimed", "working", "waiting_human", "waiting_dependency", "paused", "offline")
WAIT_STATES = ("waiting_human", "waiting_dependency", "paused", "offline")


class R6Error(Exception):
    """Structured error raised by R6Store and returned by HTTP/MCP adapters."""

    def __init__(self, reason: str, status: int = 422, message: str = "", **details: Any) -> None:
        self.reason = reason
        self.status = status
        self.message = message or reason
        self.details = details
        super().__init__(self.message)

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "ok": False,
            "reason": self.reason,
            "code": self.reason,
            "status": self.status,
            "message": self.message,
        }
        payload.update(self.details)
        return payload


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _json_load(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    try:
        parsed = json.loads(raw or "null")
        return fallback if parsed is None else parsed
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def measure_utf8_bytes(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _format_duration_zh(seconds: int) -> str:
    sec = max(0, int(seconds))
    if sec < 60:
        return "刚刚开始"
    mins = sec // 60
    if mins < 60:
        return f"{mins} 分"
    hours, rem = divmod(mins, 60)
    return f"{hours} 时 {rem} 分" if rem else f"{hours} 时"


def has_active_task_runs(conn: sqlite3.Connection, project_slug: str, now_ts: float) -> Optional[sqlite3.Row]:
    """Helper used by legacy project-level claim code for bidirectional mutual exclusion."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_runs'"
    ).fetchone()
    if not exists:
        return None
    row = conn.execute(
        "SELECT run_id, task_id, workflow_id, actor_label, instance_id, expires_at "
        "FROM r6_runs WHERE project_slug=? AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
        "AND expires_at>? ORDER BY started_ts DESC LIMIT 1",
        (project_slug, now_ts),
    ).fetchone()
    return row


class R6Store:
    """Persistent R6 multi-agent collaboration engine sharing the workspace SQLite DB."""

    def __init__(self, db: Any, instance_dir: Path | str, r5_store: Any = None) -> None:
        self.db = db
        self.instance_dir = Path(instance_dir)
        self.artifacts_dir = self.instance_dir / "r6" / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.r5 = r5_store
        self.init_schema()

    def init_schema(self) -> None:
        with self.db._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS r6_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS r7_reviews (
                    project_slug TEXT, workflow_id TEXT, task_id TEXT, change_seq INTEGER NOT NULL,
                    PRIMARY KEY(project_slug, workflow_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS r7_delegations (
                    project_slug TEXT, agent TEXT, granted_by TEXT NOT NULL,
                    PRIMARY KEY(project_slug, agent)
                );
                CREATE TABLE IF NOT EXISTS r7_registrations (
                    id TEXT PRIMARY KEY, principal TEXT NOT NULL, project_slug TEXT NOT NULL,
                    request_id TEXT, digest TEXT NOT NULL, payload TEXT NOT NULL, receipt TEXT NOT NULL,
                    expires REAL NOT NULL, UNIQUE(principal,request_id)
                );
                CREATE TABLE IF NOT EXISTS r7_bindings (
                    app_id TEXT, id TEXT, project_slug TEXT NOT NULL, workflow_id TEXT NOT NULL,
                    config TEXT NOT NULL, registration_id TEXT NOT NULL, PRIMARY KEY(app_id,id)
                );
                CREATE TABLE IF NOT EXISTS r6_receipts (
                    principal_id TEXT NOT NULL,
                    instance_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (principal_id, instance_id, request_id)
                );

                CREATE TABLE IF NOT EXISTS r6_workflows (
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                    direction TEXT NOT NULL DEFAULT 'LR',
                    current_revision INTEGER NOT NULL DEFAULT 0,
                    source_ref_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_slug, workflow_id)
                );

                CREATE TABLE IF NOT EXISTS r6_workflow_versions (
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    graph_json TEXT NOT NULL,
                    mermaid TEXT NOT NULL DEFAULT '',
                    source_ref_json TEXT NOT NULL DEFAULT '{}',
                    draft_id TEXT NOT NULL DEFAULT '',
                    diff_json TEXT NOT NULL DEFAULT '{}',
                    created_by TEXT NOT NULL DEFAULT '',
                    approved_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_slug, workflow_id, revision)
                );

                CREATE TABLE IF NOT EXISTS r6_workflow_drafts (
                    draft_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    base_revision INTEGER NOT NULL DEFAULT 0,
                    input_format TEXT NOT NULL DEFAULT 'graph',
                    raw_diagram TEXT NOT NULL DEFAULT '',
                    graph_json TEXT NOT NULL,
                    incomplete_json TEXT NOT NULL DEFAULT '{}',
                    conflicts_json TEXT NOT NULL DEFAULT '[]',
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    diff_json TEXT NOT NULL DEFAULT '{}',
                    source_ref_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    proposed_by TEXT NOT NULL DEFAULT '',
                    proposed_instance TEXT NOT NULL DEFAULT '',
                    reviewed_by TEXT NOT NULL DEFAULT '',
                    review_note TEXT NOT NULL DEFAULT '',
                    request_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_drafts_project
                    ON r6_workflow_drafts(project_slug, workflow_id, status);

                CREATE TABLE IF NOT EXISTS r6_tasks (
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    writes_json TEXT NOT NULL DEFAULT '[]',
                    reads_json TEXT NOT NULL DEFAULT '[]',
                    read_only INTEGER NOT NULL DEFAULT 0,
                    scope_status TEXT NOT NULL DEFAULT 'unknown',
                    due TEXT NOT NULL DEFAULT '',
                    original_due TEXT NOT NULL DEFAULT '',
                    outputs_json TEXT NOT NULL DEFAULT '[]',
                    acceptance TEXT NOT NULL DEFAULT '',
                    source_ref_json TEXT NOT NULL DEFAULT '{}',
                    inputs_json TEXT NOT NULL DEFAULT '[]',
                    recommended_by TEXT NOT NULL DEFAULT '',
                    workflow_revision INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'open',
                    needs_recheck INTEGER NOT NULL DEFAULT 0,
                    recheck_reason TEXT NOT NULL DEFAULT '',
                    last_submission_id TEXT NOT NULL DEFAULT '',
                    last_epoch INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_slug, workflow_id, task_id)
                );

                CREATE TABLE IF NOT EXISTS r6_edges (
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    from_task TEXT NOT NULL,
                    to_task TEXT NOT NULL,
                    requires TEXT NOT NULL DEFAULT 'verified',
                    outputs_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (project_slug, workflow_id, from_task, to_task)
                );

                CREATE TABLE IF NOT EXISTS r6_runs (
                    run_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    workflow_revision INTEGER NOT NULL DEFAULT 1,
                    principal_id TEXT NOT NULL,
                    instance_id TEXT NOT NULL,
                    actor_label TEXT NOT NULL DEFAULT '',
                    lease_epoch INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'working',
                    liveness TEXT NOT NULL DEFAULT 'live',
                    goal TEXT NOT NULL DEFAULT '',
                    current_action TEXT NOT NULL DEFAULT '',
                    next_step TEXT NOT NULL DEFAULT '',
                    basis_ref_json TEXT NOT NULL DEFAULT '{}',
                    eta TEXT NOT NULL DEFAULT '',
                    writes_json TEXT NOT NULL DEFAULT '[]',
                    reads_json TEXT NOT NULL DEFAULT '[]',
                    read_only INTEGER NOT NULL DEFAULT 0,
                    instruction_id TEXT NOT NULL DEFAULT '',
                    rework_of_run_id TEXT NOT NULL DEFAULT '',
                    heartbeat_enabled INTEGER NOT NULL DEFAULT 0,
                    last_heartbeat_ts REAL NOT NULL DEFAULT 0,
                    last_report_ts REAL NOT NULL DEFAULT 0,
                    last_report_at TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    started_ts REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    ended_at TEXT NOT NULL DEFAULT '',
                    ended_ts REAL NOT NULL DEFAULT 0,
                    input_changed INTEGER NOT NULL DEFAULT 0,
                    input_changed_reason TEXT NOT NULL DEFAULT '',
                    recovery_note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_runs_task
                    ON r6_runs(project_slug, workflow_id, task_id, lease_epoch DESC);
                CREATE INDEX IF NOT EXISTS idx_r6_runs_active
                    ON r6_runs(project_slug, status, expires_at);

                CREATE TABLE IF NOT EXISTS r6_run_intervals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    start_ts REAL NOT NULL,
                    end_ts REAL,
                    note TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_r6_intervals_run
                    ON r6_run_intervals(run_id, id);

                CREATE TABLE IF NOT EXISTS r6_task_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    run_id TEXT NOT NULL DEFAULT '',
                    lease_epoch INTEGER NOT NULL DEFAULT 0,
                    kind TEXT NOT NULL,
                    actor_principal TEXT NOT NULL DEFAULT '',
                    actor_instance TEXT NOT NULL DEFAULT '',
                    actor_label TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_events_project_seq
                    ON r6_task_events(project_slug, seq);
                CREATE INDEX IF NOT EXISTS idx_r6_events_task_seq
                    ON r6_task_events(project_slug, workflow_id, task_id, seq);

                CREATE TABLE IF NOT EXISTS r6_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL DEFAULT '',
                    task_id TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL,
                    version TEXT NOT NULL DEFAULT '1',
                    ref_uri TEXT NOT NULL DEFAULT '',
                    storage_name TEXT NOT NULL DEFAULT '',
                    mime TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT NOT NULL DEFAULT '',
                    git_repo TEXT NOT NULL DEFAULT '',
                    git_commit TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'verified',
                    note TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_r6_artifacts_project
                    ON r6_artifacts(project_slug, task_id, version);

                CREATE TABLE IF NOT EXISTS r6_submissions (
                    submission_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    lease_epoch INTEGER NOT NULL,
                    workflow_revision INTEGER NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    changes_summary TEXT NOT NULL DEFAULT '',
                    outputs_json TEXT NOT NULL DEFAULT '{}',
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    verification_status TEXT NOT NULL DEFAULT 'submitted',
                    verification_evidence TEXT NOT NULL DEFAULT '',
                    verified_by TEXT NOT NULL DEFAULT '',
                    verified_at TEXT NOT NULL DEFAULT '',
                    accepted_status TEXT NOT NULL DEFAULT 'pending',
                    accepted_by TEXT NOT NULL DEFAULT '',
                    accepted_at TEXT NOT NULL DEFAULT '',
                    acceptance_note TEXT NOT NULL DEFAULT '',
                    untested_json TEXT NOT NULL DEFAULT '[]',
                    risks_json TEXT NOT NULL DEFAULT '[]',
                    next_action TEXT NOT NULL DEFAULT '',
                    target_tasks_json TEXT NOT NULL DEFAULT '[]',
                    submitted_by TEXT NOT NULL DEFAULT '',
                    submitted_instance TEXT NOT NULL DEFAULT '',
                    superseded_by TEXT NOT NULL DEFAULT '',
                    request_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_submissions_task
                    ON r6_submissions(project_slug, workflow_id, task_id, created_ts DESC);

                CREATE TABLE IF NOT EXISTS r6_messages (
                    message_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    from_task TEXT NOT NULL DEFAULT '',
                    to_task TEXT NOT NULL,
                    to_project TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'info',
                    dependency_ref TEXT NOT NULL DEFAULT '',
                    basis_version TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL,
                    expected_action TEXT NOT NULL DEFAULT '',
                    refs_json TEXT NOT NULL DEFAULT '[]',
                    sender_principal TEXT NOT NULL DEFAULT '',
                    sender_instance TEXT NOT NULL DEFAULT '',
                    sender_label TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'unread',
                    reply_to TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_messages_to
                    ON r6_messages(project_slug, workflow_id, to_task, created_ts);

                CREATE TABLE IF NOT EXISTS r6_handoffs (
                    handoff_id TEXT PRIMARY KEY,
                    dedup_key TEXT NOT NULL UNIQUE,
                    source_project TEXT NOT NULL,
                    source_workflow TEXT NOT NULL,
                    source_task TEXT NOT NULL,
                    source_submission_id TEXT NOT NULL,
                    source_version TEXT NOT NULL DEFAULT '',
                    target_project TEXT NOT NULL,
                    target_workflow TEXT NOT NULL,
                    target_task TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    inputs_json TEXT NOT NULL DEFAULT '[]',
                    limitations TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'available',
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_handoffs_target
                    ON r6_handoffs(target_project, target_workflow, target_task);

                CREATE TABLE IF NOT EXISTS r6_handoff_acks (
                    handoff_id TEXT NOT NULL,
                    target_project TEXT NOT NULL,
                    target_workflow TEXT NOT NULL,
                    target_task TEXT NOT NULL,
                    run_id TEXT NOT NULL DEFAULT '',
                    acked_by TEXT NOT NULL,
                    acked_instance TEXT NOT NULL DEFAULT '',
                    pinned_inputs_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    acked_at TEXT NOT NULL,
                    PRIMARY KEY (handoff_id, target_project, target_workflow, target_task)
                );

                CREATE TABLE IF NOT EXISTS r6_capabilities (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    name TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    source_ref_json TEXT NOT NULL DEFAULT '{}',
                    artifact_id TEXT NOT NULL DEFAULT '',
                    artifact_version TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT '',
                    limitations TEXT NOT NULL DEFAULT '',
                    verification TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_capabilities_project
                    ON r6_capabilities(project_slug, status);

                CREATE TABLE IF NOT EXISTS r6_reuse_links (
                    relation_id TEXT PRIMARY KEY,
                    source_project TEXT NOT NULL,
                    source_artifact_id TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    target_project TEXT NOT NULL,
                    target_workflow TEXT NOT NULL DEFAULT '',
                    target_task TEXT NOT NULL DEFAULT '',
                    rationale TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT '',
                    limitations TEXT NOT NULL DEFAULT '',
                    verification TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'candidate',
                    proposed_by TEXT NOT NULL DEFAULT '',
                    reviewed_by TEXT NOT NULL DEFAULT '',
                    review_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r6_reuse_target
                    ON r6_reuse_links(target_project, status);
                CREATE INDEX IF NOT EXISTS idx_r6_reuse_source
                    ON r6_reuse_links(source_project, source_artifact_id);
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO r6_meta(key, value) VALUES('auth_version', '1')"
            )

            conn.execute("INSERT OR IGNORE INTO r6_meta(key,value) VALUES('server_id',?)", (uuid.uuid4().hex,))

    # ── Authorization helpers ───────────────────────────────────────────

    def auth_version(self) -> str:
        with self.db._connect() as conn:
            row = conn.execute("SELECT value FROM r6_meta WHERE key='auth_version'").fetchone()
            base = str(row["value"]) if row else "1"
            # Incorporate live R5 membership state so revocations immediately invalidate old cursors
            has_r5 = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='r5_members'"
            ).fetchone()
            if not has_r5:
                return base
            members = conn.execute(
                "SELECT project_slug, principal_id, role FROM r5_members ORDER BY project_slug, principal_id"
            ).fetchall()
            digest = hashlib.sha1(
                _canonical_json([(m["project_slug"], m["principal_id"], m["role"]) for m in members]).encode("utf-8")
            ).hexdigest()[:8]
            return f"{base}-{digest}"

    def bump_auth_version(self) -> str:
        with self.db._connect() as conn:
            row = conn.execute("SELECT value FROM r6_meta WHERE key='auth_version'").fetchone()
            base_raw = str(row["value"]).split("-", 1)[0] if row else "1"
            try:
                new_base = int(base_raw) + 1
            except ValueError:
                new_base = 2
            conn.execute(
                "INSERT INTO r6_meta(key, value) VALUES('auth_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(new_base),),
            )
        return self.auth_version()

    def can(self, principal: Any, project_slug: str, action: str,
            project: Optional[Dict[str, Any]] = None) -> bool:
        """Delegate permission checks to R5Store when available, else Principal grants."""
        if self.r5 is not None:
            return bool(self.r5.can(principal, project_slug, action, project))
        if principal is None:
            return True
        kind = getattr(principal, "kind", "")
        perms = getattr(principal, "permissions", frozenset())
        grants = getattr(principal, "resource_grants", frozenset())
        if kind in {"human", "service"} and "admin" in perms and "*" in grants:
            return True
        if kind == "service":
            return True
        allowed = (f"project:{project_slug}" in grants) or ("*" in grants)
        if not allowed:
            return False
        if action in {"read", "comment"}:
            return "read" in perms or "write" in perms
        if action in {"edit", "claim", "work"}:
            return "write" in perms
        if action in {"review", "accept", "approve_workflow", "manage", "override_release"}:
            return kind in {"human", "service"} and "admin" in perms
        return False

    def is_human_approver(self, principal: Any, project_slug: str, action: str = "accept") -> bool:
        """Human verification/acceptance/workflow approval gate — restricted agents CANNOT self-approve."""
        if principal is None:
            return True
        kind = getattr(principal, "kind", "")
        if kind == "agent":
            return False
        if self.r5 is not None:
            if action not in {"accept", "approve_workflow", "review", "manage"}:
                return False
            return bool(self.r5.can(principal, project_slug, action))
        perms = getattr(principal, "permissions", frozenset())
        return kind in {"human", "service"} and ("admin" in perms or "write" in perms)

    def _require_project(self, conn: sqlite3.Connection, slug: str, principal: Any, action: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
        if row is None:
            raise R6Error("record_not_found", 404, "项目不存在")
        proj = dict(row)
        if not self.can(principal, slug, "read", proj):
            # Never leak existence details of unauthorized private projects
            raise R6Error("forbidden", 403, "没有访问该项目的权限")
        if action != "read" and not self.can(principal, slug, "edit" if action in {"claim", "work"} else action, proj):
            raise R6Error("forbidden", 403, "当前身份没有执行该操作的权限")
        return row

    def _instance_id(self, principal: Any, instance_id: str = "") -> str:
        raw = (instance_id or "").strip()
        if raw:
            return raw[:120]
        pid = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        label = getattr(principal, "actor_label", "") if principal is not None else "local"
        return f"{pid}:{label}"[:120]

    def _actor_label(self, principal: Any, by: str = "") -> str:
        raw = (by or "").strip()
        if raw:
            return raw[:120]
        if principal is None:
            return "本地用户"
        return (getattr(principal, "actor_label", "") or getattr(principal, "principal_id", "") or "agent")[:120]

    def _principal_id(self, principal: Any) -> str:
        if principal is None:
            return "service:open"
        return getattr(principal, "principal_id", "service:open")

    def _check_receipt(self, conn: sqlite3.Connection, principal_id: str, instance_id: str,
                       request_id: str, req_hash: str) -> Optional[Dict[str, Any]]:
        if not request_id:
            return None
        row = conn.execute(
            "SELECT request_hash, result_json FROM r6_receipts WHERE principal_id=? AND instance_id=? AND request_id=?",
            (principal_id, instance_id, request_id),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != req_hash:
            raise R6Error("request_id_conflict", 409, "同一 request_id 不能用于不同参数内容")
        result = _json_load(row["result_json"], {})
        result["duplicate"] = True
        return result

    def _store_receipt(self, conn: sqlite3.Connection, principal_id: str, instance_id: str,
                       request_id: str, req_hash: str, result: Dict[str, Any], now_iso: str) -> None:
        if not request_id:
            return
        conn.execute(
            "INSERT OR REPLACE INTO r6_receipts(principal_id, instance_id, request_id, request_hash, result_json, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (principal_id, instance_id, request_id, req_hash, _canonical_json(result), now_iso),
        )

    def _append_event(
        self, conn: sqlite3.Connection, project_slug: str, workflow_id: str, task_id: str,
        kind: str, summary: str, *, run_id: str = "", lease_epoch: int = 0,
        actor_principal: str = "", actor_instance: str = "", actor_label: str = "",
        detail: Optional[Dict[str, Any]] = None, now_ts: float = 0.0, now_iso: str = "",
        mirror_workspace: bool = False,
    ) -> int:
        ts = now_ts or time.time()
        iso = now_iso or iso_from_ts(ts)
        cur = conn.execute(
            "INSERT INTO r6_task_events(project_slug, workflow_id, task_id, run_id, lease_epoch, kind, "
            "actor_principal, actor_instance, actor_label, summary, detail_json, created_at, created_ts) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (project_slug, workflow_id, task_id, run_id, int(lease_epoch), kind,
             actor_principal, actor_instance, actor_label, summary[:300],
             _canonical_json(detail or {}), iso, ts),
        )
        seq = int(cur.lastrowid)
        if mirror_workspace:
            ws_summary = f"[{task_id}] {summary}" if task_id else summary
            conn.execute(
                "INSERT INTO events(slug, kind, actor, summary, detail, created_at, created_ts, source, actor_label) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (project_slug, kind if kind in {"claim", "release", "progress"} else f"task_{kind}",
                 actor_principal or actor_label, ws_summary[:200],
                 _canonical_json({"workflow_id": workflow_id, "task_id": task_id, "run_id": run_id,
                                  "epoch": lease_epoch, **(detail or {})})[:500],
                 iso, ts, "r6", actor_label),
            )
        return seq

    def _expire_runs(self, conn: sqlite3.Connection, now_ts: float, now_iso: str) -> List[str]:
        """Mark expired runs as expired without unlocking downstream tasks."""
        expired_rows = conn.execute(
            "SELECT run_id, project_slug, workflow_id, task_id, lease_epoch, actor_label, instance_id, expires_at, "
            "status, heartbeat_enabled, last_heartbeat_ts FROM r6_runs WHERE status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
            "AND expires_at <= ?",
            (now_ts,),
        ).fetchall()
        ids: List[str] = []
        for row in expired_rows:
            self._close_interval(conn, row, row["expires_at"])
            conn.execute(
                "UPDATE r6_runs SET status='expired', liveness='expired', ended_at=?, ended_ts=?, updated_at=? "
                "WHERE run_id=?",
                (iso_from_ts(row["expires_at"]), row["expires_at"], now_iso, row["run_id"]),
            )
            conn.execute(
                "UPDATE r6_tasks SET status='open', updated_at=? WHERE project_slug=? AND workflow_id=? "
                "AND task_id=? AND last_epoch=? AND status='active'",
                (now_iso, row["project_slug"], row["workflow_id"], row["task_id"], row["lease_epoch"]),
            )
            self._append_event(
                conn, row["project_slug"], row["workflow_id"], row["task_id"],
                "lease_expired", "租期已过期，未触发下游解锁",
                run_id=row["run_id"], lease_epoch=row["lease_epoch"],
                actor_instance=row["instance_id"], actor_label=row["actor_label"],
                now_ts=now_ts, now_iso=now_iso,
            )
            ids.append(row["run_id"])
        return ids

    # ── R6.1 Timing & liveness computation ──────────────────────────────

    @staticmethod
    def _work_until(run: sqlite3.Row, end: float) -> float:
        """Use the same heartbeat cutoff for live reads and persisted intervals."""
        if run["status"] == "working" and run["heartbeat_enabled"]:
            return min(end, float(run["last_heartbeat_ts"]) + HEARTBEAT_TIMEOUT_SEC)
        return end

    def _close_interval(self, conn, run, now_ts: float) -> None:
        end = self._work_until(run, now_ts)
        conn.execute("UPDATE r6_run_intervals SET end_ts=MAX(start_ts,?) WHERE run_id=? AND end_ts IS NULL",
                     (end, run["run_id"]))
        if end < now_ts:
            conn.execute("INSERT INTO r6_run_intervals(run_id,kind,start_ts,end_ts,note) "
                         "VALUES(?, 'offline', ?, ?, 'stale_heartbeat')", (run["run_id"], end, now_ts))

    def _resume_heartbeat(self, conn, run, now_ts: float) -> None:
        """Do not turn an earlier unmonitored or stale period into active time."""
        enabling = not run["heartbeat_enabled"]
        if enabling:
            conn.execute("UPDATE r6_run_intervals SET kind='unmonitored' WHERE run_id=? AND kind='working'",
                         (run["run_id"],))
        if run["status"] == "working" and (enabling or self._work_until(run, now_ts) < now_ts):
            self._close_interval(conn, run, now_ts)
            conn.execute("INSERT INTO r6_run_intervals(run_id,kind,start_ts,note) VALUES(?, 'working', ?, 'heartbeat')",
                         (run["run_id"], now_ts))

    def _compute_run_timing(self, conn: sqlite3.Connection, run_row: sqlite3.Row, now_ts: float) -> Dict[str, Any]:
        run_id = run_row["run_id"]
        status = run_row["status"]
        expires_at = float(run_row["expires_at"])
        effective_end = min(now_ts, float(run_row["ended_ts"]) if run_row["ended_ts"] else expires_at)

        intervals = conn.execute(
            "SELECT kind, start_ts, end_ts FROM r6_run_intervals WHERE run_id=? ORDER BY id",
            (run_id,),
        ).fetchall()

        active_sec = 0.0
        wait_human_sec = 0.0
        wait_dep_sec = 0.0
        paused_sec = 0.0
        offline_sec = 0.0

        for iv in intervals:
            s = float(iv["start_ts"])
            e = float(iv["end_ts"]) if iv["end_ts"] is not None else effective_end
            if e < s:
                continue
            dur = e - s
            kind = iv["kind"]
            if kind == "working":
                if iv["end_ts"] is None:
                    cutoff = max(s, self._work_until(run_row, e))
                    offline_sec += e - cutoff
                    dur = cutoff - s
                active_sec += dur
            elif kind == "waiting_human":
                wait_human_sec += dur
            elif kind == "waiting_dependency":
                wait_dep_sec += dur
            elif kind == "paused":
                paused_sec += dur
            elif kind == "offline":
                offline_sec += dur

        started_ts = float(run_row["started_ts"])
        claimed_elapsed_sec = max(0, int((float(run_row["ended_ts"]) if run_row["ended_ts"] else now_ts) - started_ts))
        hb_enabled = bool(run_row["heartbeat_enabled"])
        last_hb = float(run_row["last_heartbeat_ts"] or 0.0)
        last_report_ts = float(run_row["last_report_ts"] or started_ts)
        last_report_ago = max(0, int(now_ts - last_report_ts))
        liveness = run_row["liveness"]
        stale_threshold = HEARTBEAT_TIMEOUT_SEC
        state_reason = ""
        display_state = "open"

        if status in WAIT_STATES:
            state_reason = status

        if status in ACTIVE_RUN_STATES and expires_at > now_ts:
            if status == "offline":
                liveness = "unknown"
                display_state = "unknown"
                state_reason = "offline"
            elif status == "claimed":
                liveness = "claimed"
                display_state = "claimed"
                state_reason = state_reason or "awaiting_start"
            elif status == "working" and hb_enabled and now_ts - last_hb >= stale_threshold:
                liveness = "unknown"
                display_state = "unknown"
                state_reason = "stale_heartbeat"
            elif not hb_enabled and status == "working":
                liveness = "unmonitored"
                display_state = "unknown"
                state_reason = "unmonitored_idle" if last_report_ago >= stale_threshold else "unmonitored"
            elif status == "working":
                liveness = "live"
                display_state = "working"
            else:
                liveness = status
                display_state = "unknown"
        elif expires_at <= now_ts and status in ACTIVE_RUN_STATES:
            liveness = "expired"
            display_state = "unknown"
            state_reason = "lease_expired"
        elif status == "expired":
            display_state = "unknown"
            state_reason = "lease_expired"
        else:
            display_state = "open"

        if status == "claimed":
            active_display = "尚未开工"
        elif hb_enabled:
            active_display = _format_duration_zh(int(round(active_sec))) if active_sec > 0 else "0 分"
        else:
            active_display = "未启用心跳"

        return {
            "claimed_elapsed_seconds": claimed_elapsed_sec,
            "claimed_display": f"已领取 {claimed_elapsed_sec // 60} 分" if claimed_elapsed_sec >= 60 else f"已领取 {claimed_elapsed_sec} 秒",
            "active_seconds": int(round(active_sec)) if hb_enabled else 0,
            "active_display": active_display,
            "waiting_human_seconds": int(round(wait_human_sec)),
            "waiting_dependency_seconds": int(round(wait_dep_sec)),
            "paused_seconds": int(round(paused_sec)),
            "offline_seconds": int(round(offline_sec)),
            "liveness": liveness,
            "display_state": display_state,
            "state_reason": state_reason,
            "heartbeat_enabled": hb_enabled,
            "last_heartbeat_at": iso_from_ts(last_hb) if hb_enabled and last_hb else "",
            "last_report_at": run_row["last_report_at"],
            "last_report_ago_seconds": last_report_ago,
            "lease_remaining_seconds": max(0, int(expires_at - now_ts)) if status in ACTIVE_RUN_STATES else 0,
        }

    def _serialize_run(self, conn: sqlite3.Connection, row: sqlite3.Row, now_ts: float) -> Dict[str, Any]:
        timing = self._compute_run_timing(conn, row, now_ts)
        return {
            "run_id": row["run_id"],
            "project_slug": row["project_slug"],
            "workflow_id": row["workflow_id"],
            "task_id": row["task_id"],
            "workflow_revision": int(row["workflow_revision"]),
            "principal_id": row["principal_id"],
            "instance_id": row["instance_id"],
            "actor_label": row["actor_label"],
            "lease_epoch": int(row["lease_epoch"]),
            "status": row["status"],
            "liveness": timing["liveness"],
            "display_state": timing["display_state"],
            "state_reason": timing["state_reason"],
            "goal": row["goal"],
            "current_action": row["current_action"],
            "next_step": row["next_step"],
            "basis_ref": _json_load(row["basis_ref_json"], {}),
            "eta": row["eta"],
            "writes": _json_load(row["writes_json"], []),
            "reads": _json_load(row["reads_json"], []),
            "read_only": bool(row["read_only"]),
            "instruction_id": row["instruction_id"],
            "rework_of_run_id": row["rework_of_run_id"],
            "started_at": row["started_at"],
            "expires_at": row["expires_at"],
            "ended_at": row["ended_at"],
            "input_changed": bool(row["input_changed"]),
            "input_changed_reason": row["input_changed_reason"],
            "recovery_note": row["recovery_note"],
            "timing": timing,
        }

    # ── Task locator (supports legacy `task` without workflow_id) ───────

    def _locate_task(self, conn: sqlite3.Connection, project_slug: str, task_id: str,
                     workflow_id: str = "", *, create_adhoc: bool = False,
                     now_iso: str = "") -> Tuple[str, Optional[sqlite3.Row]]:
        tid = str(task_id or "").strip()
        if not tid:
            raise R6Error("validation_failed", 422, "task_id 必填")
        if workflow_id:
            wf_id = validate_workflow_id(workflow_id)
            row = conn.execute(
                "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=? AND status!='removed'",
                (project_slug, wf_id, tid),
            ).fetchone()
            if row is None:
                raise R6Error("task_not_found", 404, f"工作流 {wf_id} 下未找到任务 {tid}")
            return wf_id, row

        matches = conn.execute(
            "SELECT * FROM r6_tasks WHERE project_slug=? AND task_id=? AND status!='removed' ORDER BY updated_at DESC",
            (project_slug, tid),
        ).fetchall()
        if len(matches) == 1:
            return matches[0]["workflow_id"], matches[0]
        if len(matches) > 1:
            candidates = [{"workflow_id": m["workflow_id"], "title": m["title"], "status": m["status"]} for m in matches]
            raise R6Error(
                "ambiguous_task", 409,
                f"任务 {tid} 在多个工作流中存在，请显式指定 workflow_id",
                candidates=candidates,
            )
        if create_adhoc:
            valid_tid = validate_task_id(tid)
            iso = now_iso or iso_from_ts()
            conn.execute(
                "INSERT OR IGNORE INTO r6_workflows(project_slug, workflow_id, title, current_revision, created_at, updated_at) "
                "VALUES(?,?,?,1,?,?)",
                (project_slug, ADHOC_WORKFLOW_ID, "临时任务", iso, iso),
            )
            conn.execute(
                "INSERT OR IGNORE INTO r6_tasks(project_slug, workflow_id, task_id, title, writes_json, reads_json, "
                "scope_status, workflow_revision, status, created_at, updated_at) "
                "VALUES(?,?,?,?, '[]', '[]', 'unknown', (SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?), 'open', ?, ?)",
                (project_slug, ADHOC_WORKFLOW_ID, valid_tid, valid_tid, project_slug, ADHOC_WORKFLOW_ID, iso, iso),
            )
            row = conn.execute(
                "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
                (project_slug, ADHOC_WORKFLOW_ID, valid_tid),
            ).fetchone()
            if row["status"] == "removed":
                raise R6Error("task_removed", 409, "该临时任务已移除，请使用新的任务 ID")
            return ADHOC_WORKFLOW_ID, row
        raise R6Error("task_not_found", 404, f"项目 {project_slug} 下未找到任务 {tid}")

    # ── R6.2 Workflow operations ────────────────────────────────────────

    def _parse_workflow_input(
        self, input_format: str, diagram: Optional[str], graph: Optional[Dict[str, Any]],
        task_fields: Optional[Dict[str, Dict[str, Any]]], edge_fields: Optional[Dict[str, Dict[str, Any]]],
        title: str, timezone_name: str, source_ref: Optional[Dict[str, Any]],
        *, allow_incomplete: bool,
    ) -> Tuple[Dict[str, Any], str]:
        if diagram and graph:
            raise R6Error("ambiguous_topology", 422, "不能同时提交 diagram 和 graph，请选择一个结构来源")
        fmt = (input_format or ("mermaid" if diagram is not None else "graph")).strip().lower()
        raw_diagram = ""
        if fmt == "mermaid":
            if not diagram:
                raise R6Error("validation_failed", 422, "format=mermaid 时必须提供 diagram")
            raw_diagram = diagram
            parsed = parse_mermaid_flowchart(diagram)
            combined = merge_mermaid_with_fields(
                parsed, task_fields, edge_fields,
                title=title, timezone=timezone_name, source_ref=source_ref,
            )
        elif fmt == "graph":
            if not isinstance(graph, dict):
                raise R6Error("validation_failed", 422, "format=graph 时必须提供 graph 对象")
            encoded_len = len(_canonical_json(graph).encode("utf-8"))
            if encoded_len > MAX_INPUT_BYTES:
                raise R6Error("input_too_large", 422, f"输入大小 {encoded_len} 字节超过上限 {MAX_INPUT_BYTES}",
                              actual_bytes=encoded_len, max_bytes=MAX_INPUT_BYTES)
            combined = dict(graph)
            if title and not combined.get("title"):
                combined["title"] = title
            if timezone_name and not combined.get("timezone"):
                combined["timezone"] = timezone_name
        else:
            raise R6Error("invalid_format", 422, f"不支持的格式: {fmt!r}（仅支持 mermaid / graph）")

        validated = validate_workflow_graph(
            combined, default_source_ref=source_ref, allow_incomplete=allow_incomplete
        )
        return validated, raw_diagram

    def _validate_cross_project_refs(self, conn: sqlite3.Connection, graph: Dict[str, Any], principal: Any) -> None:
        """Check referenced external inputs exist, are authorized, and are not revoked."""
        for task in graph.get("tasks") or []:
            for inp in task.get("inputs") or []:
                ext_proj = str(inp.get("project") or "").strip()
                art_id = str(inp.get("artifact_id") or "").strip()
                if not ext_proj or not art_id:
                    continue
                proj_row = conn.execute("SELECT * FROM projects WHERE slug=?", (ext_proj,)).fetchone()
                # Unified error avoids leaking existence of unauthorized projects/artifacts
                if proj_row is None or not self.can(principal, ext_proj, "read", dict(proj_row)):
                    raise R6Error("unavailable_reference", 403, f"引用的外部输入不可用: {art_id}")
                art = conn.execute(
                    "SELECT * FROM r6_artifacts WHERE artifact_id=? AND project_slug=? AND revoked=0",
                    (art_id, ext_proj),
                ).fetchone()
                if art is None:
                    raise R6Error("unavailable_reference", 404, f"引用的外部输入不可用: {art_id}")
                if inp.get("version") and art["version"] != str(inp["version"]):
                    # Allow referencing a confirmed reuse link pinned to an older version
                    rel_id = str(inp.get("relation_id") or "").strip()
                    rel_ok = False
                    if rel_id:
                        rel = conn.execute(
                            "SELECT * FROM r6_reuse_links WHERE relation_id=? AND source_artifact_id=? AND source_version=? AND status='confirmed'",
                            (rel_id, art_id, str(inp["version"])),
                        ).fetchone()
                        rel_ok = rel is not None
                    if not rel_ok:
                        raise R6Error("unavailable_reference", 409, f"引用的外部输入版本不可用: {art_id}@{inp['version']}")

    def _current_graph_dict(self, conn: sqlite3.Connection, project_slug: str, workflow_id: str) -> Optional[Dict[str, Any]]:
        wf = conn.execute(
            "SELECT * FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
            (project_slug, workflow_id),
        ).fetchone()
        if wf is None or int(wf["current_revision"]) <= 0:
            return None
        ver = conn.execute(
            "SELECT graph_json FROM r6_workflow_versions WHERE project_slug=? AND workflow_id=? AND revision=?",
            (project_slug, workflow_id, int(wf["current_revision"])),
        ).fetchone()
        # Temporary claims can add rows after the last published cleanup.
        # The latest graph must include those rows without resurrecting old ones.
        if ver is not None and workflow_id != ADHOC_WORKFLOW_ID:
            return _json_load(ver["graph_json"], None)
        # Synthesize from r6_tasks / r6_edges (e.g. adhoc)
        tasks = [
            {
                "id": t["task_id"], "title": t["title"], "description": t["description"],
                "writes": _json_load(t["writes_json"], []), "reads": _json_load(t["reads_json"], []),
                "read_only": bool(t["read_only"]), "scope_status": t["scope_status"],
                "due": t["due"], "outputs": _json_load(t["outputs_json"], []),
                "acceptance": t["acceptance"], "source_ref": _json_load(t["source_ref_json"], {}),
                "inputs": _json_load(t["inputs_json"], []), "recommended_by": t["recommended_by"],
            }
            for t in conn.execute(
                "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND status!='removed' ORDER BY task_id",
                (project_slug, workflow_id),
            )
        ]
        edges = [
            {"from": e["from_task"], "to": e["to_task"], "requires": e["requires"],
             "outputs": _json_load(e["outputs_json"], [])}
            for e in conn.execute(
                "SELECT * FROM r6_edges WHERE project_slug=? AND workflow_id=? ORDER BY from_task, to_task",
                (project_slug, workflow_id),
            )
        ]
        ids = {task["id"] for task in tasks}
        edges = [e for e in edges if e["from"] in ids and e["to"] in ids]
        return {
            **(_json_load(ver["graph_json"], {}) if ver else {}),
            "schema_version": 1, "title": wf["title"], "timezone": wf["timezone"],
            "direction": wf["direction"], "tasks": tasks, "edges": edges,
        }

    def describe_workflow_tool(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "schema_version": 1,
            "formats": ["graph", "mermaid"],
            "mermaid_header": ["flowchart LR", "flowchart TD"],
            "limits": {"max_nodes": 100, "max_edges": 300, "max_input_bytes": MAX_INPUT_BYTES},
            "actions": ["describe", "validate", "preview", "propose", "get", "architecture", "patch", "export", "approve", "reject"],
            "rendering": "No layout fields needed. preview(graph) or preview(workflow_id, expected_revision, changes) is read-only. Optional graph.activity [{task,state:'running',by,action,minutes}] simulates execution only. For real activity use loomind_work; poll changes(cursor) instead of resending a graph.",
            "requires_values": ["submitted", "verified", "accepted"],
            "patch_ops": ["add_task", "update_task", "remove_task", "add_edge", "update_edge", "remove_edge", "set_architecture",
                          *[f"{op}_{kind}" for kind in ("component","feature","requirement","link")
                            for op in ("add","update","remove")]],
            "partial_change": {"op":"update_requirement","feature_id":"version","id":"R1","set":{"text":"显示发布日期"}},
            "registration": "propose graph for a new workflow, patch add_task/add_edge/set_architecture with expected_revision for changes. Human approval publishes the draft.",
            "graph_example": {
                "tasks": [{"id": "A", "title": "接口", "writes": ["repo:app/api"], "outputs": ["spec"], "acceptance": "返回版本号"},
                          {"id": "B", "title": "客户端", "writes": ["repo:app/ui"], "acceptance": "显示版本号"}],
                "edges": [{"from": "A", "to": "B", "requires": "verified", "outputs": ["spec"]}],
                "architecture": {
                    "components": [{"id": "UI", "title": "客户端", "layer": "应用", "description": "呈现版本", "tasks": ["B"]},
                                   {"id": "API", "title": "接口", "layer": "服务", "description": "查询版本", "tasks": ["A"]}],
                    "links": [{"from": "UI", "to": "API", "label": "GET /version"}],
                    "features": [{"id": "version", "title": "查看版本", "requirements": [
                        {"id": "R1", "text": "显示服务器返回的准确版本", "tasks": ["A", "B"]}]}],
                },
            },
            "semantics": "Only edges enforce order. Links describe runtime relationships and may cycle. Empty requirement tasks = unassigned. Declare all reads/writes.",
            "work": "loomind_work plan(project_slug, workflow_id?, feature_id? or task_id?) → resume_pack → preflight → claim → progress/renew → submit. Never write before claim_granted=true.",
        }

    def preview_workflow(
        self, project_slug: str, principal: Any, *, graph: Optional[dict] = None,
        workflow_id: str = "", expected_revision: int = 0, changes: Optional[list] = None,
        compact: bool = False,
    ) -> dict:
        """Rehearse input using the same graph and patch validators as publication."""
        from .workflow_preview import simulate

        try:
            with self.db._connect() as conn:
                self._require_project(conn, project_slug, principal, "read")
                if graph is None:
                    graph = self._current_graph_dict(conn, project_slug, workflow_id)
                    row = conn.execute("SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                                       (project_slug, workflow_id)).fetchone()
                    if not graph or not row:
                        raise R6Error("workflow_not_found", 404, "工作流不存在")
                    if expected_revision != row["current_revision"]:
                        raise R6Error("revision_conflict", 409, "工作流版本已变化，请重新读取")
                if not isinstance(graph, dict) or (changes is not None and not isinstance(changes, list)):
                    raise WorkflowError("invalid_graph", "graph 需要对象，changes 需要数组")
                if measure_utf8_bytes([graph, changes]) > MAX_INPUT_BYTES:
                    raise WorkflowError("input_too_large", "预览输入超过 256 KiB")
                base = validate_workflow_graph(graph, allow_incomplete=True)
                ops, updates = [], []
                for ch in changes or []:
                    if isinstance(ch, dict) and ch.get("op") == "activity":
                        updates.append({k: v for k, v in ch.items() if k != "op"})
                    else:
                        ops.append(ch)
                if ops:
                    patched, diff = apply_patch_changes(base["graph"], ops)
                    base = validate_workflow_graph(patched, allow_incomplete=True)
                normalized = base["graph"]
                self._validate_cross_project_refs(conn, normalized, principal)
                activity = graph.get("activity", [])
                if ops and isinstance(activity, list):
                    activity = [a for a in activity if not isinstance(a, dict) or a.get("task") not in diff["removed_tasks"]]
                records, gates = simulate(normalized, activity, updates)
                result = {"ok": True, "preview_only": True, "summary": base["summary"],
                          "incomplete_fields": base["incomplete_fields"],
                          "unmet_edges": sum(not g["met"] for g in gates)}
                if not compact:
                    result.update(graph={**normalized, "activity": records}, gates=gates,
                                  mermaid=export_mermaid_flowchart(normalized, normalized["direction"]))
                return result
        except (WorkflowError, R6Error) as exc:
            return exc.as_dict()
        except (TypeError, ValueError, KeyError):
            return WorkflowError("invalid_graph", "请检查任务、依赖与变更的字段类型").as_dict()

    def validate_workflow(
        self, project_slug: str, principal: Any, *,
        input_format: str = "", diagram: Optional[str] = None, graph: Optional[Dict[str, Any]] = None,
        task_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        edge_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        title: str = "", timezone_name: str = "Asia/Shanghai",
        source_ref: Optional[Dict[str, Any]] = None, allow_incomplete: bool = True,
    ) -> Dict[str, Any]:
        """Side-effect-free validation of a Mermaid or JSON workflow graph."""
        try:
            with self.db._connect() as conn:
                self._require_project(conn, project_slug, principal, "read")
                validated, _ = self._parse_workflow_input(
                    input_format, diagram, graph, task_fields, edge_fields,
                    title, timezone_name, source_ref, allow_incomplete=allow_incomplete,
                )
                self._validate_cross_project_refs(conn, validated["graph"], principal)
        except WorkflowError as exc:
            return exc.as_dict()
        except R6Error as exc:
            return exc.as_dict()

        incomplete = bool(validated["incomplete_fields"])
        return {
            "ok": not incomplete,
            "status_code": "draft_incomplete" if incomplete else "valid",
            "incomplete_fields": validated["incomplete_fields"],
            "potential_conflicts": validated["potential_conflicts"],
            "warnings": validated["warnings"],
            "summary": validated["summary"],
            "graph": validated["graph"],
            "mermaid": export_mermaid_flowchart(validated["graph"], validated["graph"].get("direction", "LR")),
        }

    def propose_workflow(
        self, project_slug: str, workflow_id: str, principal: Any, *,
        expected_revision: int = 0, request_id: str = "", instance_id: str = "",
        input_format: str = "", diagram: Optional[str] = None, graph: Optional[Dict[str, Any]] = None,
        task_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        edge_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        title: str = "", timezone_name: str = "Asia/Shanghai",
        source_ref: Optional[Dict[str, Any]] = None, by: str = "",
    ) -> Dict[str, Any]:
        """Atomically validate and persist a full workflow draft (idempotent by request_id)."""
        try:
            wf_id = validate_workflow_id(workflow_id)
        except WorkflowError as exc:
            return exc.as_dict()
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        req_hash = _sha256({
            "op": "wf_propose", "project": project_slug, "wf": wf_id,
            "expected_revision": expected_revision, "format": input_format,
            "diagram": diagram, "graph": graph, "task_fields": task_fields,
            "edge_fields": edge_fields, "title": title, "source_ref": source_ref,
        })
        now_ts = time.time()
        now_iso = iso_from_ts(now_ts)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "edit")
                prior = self._check_receipt(conn, pid, inst, request_id, req_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                wf = conn.execute(
                    "SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                    (project_slug, wf_id),
                ).fetchone()
                cur_rev = int(wf["current_revision"]) if wf else 0
                if expected_revision != cur_rev:
                    raise R6Error("revision_conflict", 409, f"工作流版本冲突：期望 {expected_revision}，当前 {cur_rev}",
                                  current_revision=cur_rev)

                validated, raw_diagram = self._parse_workflow_input(
                    input_format, diagram, graph, task_fields, edge_fields,
                    title, timezone_name, source_ref, allow_incomplete=True,
                )
                self._validate_cross_project_refs(conn, validated["graph"], principal)

                old_graph = self._current_graph_dict(conn, project_slug, wf_id)
                active_ids = [
                    r["task_id"] for r in conn.execute(
                        "SELECT DISTINCT task_id FROM r6_runs WHERE project_slug=? AND workflow_id=? "
                        "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') AND expires_at>?",
                        (project_slug, wf_id, now_ts),
                    )
                ]
                diff = diff_graphs(old_graph, validated["graph"], active_ids)
                draft_id = f"draft-{uuid.uuid4().hex[:10]}"
                draft_status = "incomplete" if validated["incomplete_fields"] else "pending"
                fmt = (input_format or ("mermaid" if diagram is not None else "graph")).strip().lower()

                conn.execute(
                    "INSERT INTO r6_workflow_drafts(draft_id, project_slug, workflow_id, base_revision, input_format, "
                    "raw_diagram, graph_json, incomplete_json, conflicts_json, warnings_json, diff_json, source_ref_json, "
                    "status, proposed_by, proposed_instance, request_id, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (draft_id, project_slug, wf_id, cur_rev, fmt, raw_diagram,
                     _canonical_json(validated["graph"]), _canonical_json(validated["incomplete_fields"]),
                     _canonical_json(validated["potential_conflicts"]), _canonical_json(validated["warnings"]),
                     _canonical_json(diff), _canonical_json(source_ref or {}),
                     draft_status, pid, inst, request_id, now_iso, now_iso),
                )
                seq = self._append_event(
                    conn, project_slug, wf_id, "", "workflow_draft",
                    f"提交工作流草案 {draft_id}",
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"draft_id": draft_id, "status": draft_status, "summary": validated["summary"]},
                    now_ts=now_ts, now_iso=now_iso,
                )
                result = {
                    "ok": True,
                    "draft_id": draft_id,
                    "project_slug": project_slug,
                    "workflow_id": wf_id,
                    "base_revision": cur_rev,
                    "status": draft_status,
                    "summary": validated["summary"],
                    "incomplete_fields": validated["incomplete_fields"],
                    "potential_conflicts": validated["potential_conflicts"],
                    "conflicts": validated["potential_conflicts"],
                    "warnings": validated["warnings"],
                    "diff": diff,
                    "cursor": f"c{seq}",
                    "duplicate": False,
                }
                self._store_receipt(conn, pid, inst, request_id, req_hash, result, now_iso)
                conn.execute("COMMIT")
            except WorkflowError as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_workflow", {"project_slug": project_slug, "workflow_id": wf_id, "draft_id": draft_id})
        return result

    def patch_workflow(
        self, project_slug: str, workflow_id: str, changes: Sequence[Dict[str, Any]], principal: Any, *,
        expected_revision: int, request_id: str = "", instance_id: str = "", by: str = "",
        auto_approve: bool = False, review_note: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Patch an existing workflow graph by stable task IDs into a draft (or approve atomically if human approver)."""
        try:
            wf_id = validate_workflow_id(workflow_id)
        except WorkflowError as exc:
            return exc.as_dict()
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        req_hash = _sha256({
            "op": "wf_patch", "project": project_slug, "wf": wf_id,
            "expected_revision": expected_revision, "changes": list(changes or []),
            "auto_approve": bool(auto_approve),
        })
        now_ts = now_ts if now_ts is not None else time.time()
        now_iso = iso_from_ts(now_ts)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "edit")
                prior = self._check_receipt(conn, pid, inst, request_id, req_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                wf = conn.execute(
                    "SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                    (project_slug, wf_id),
                ).fetchone()
                if wf is None or int(wf["current_revision"]) <= 0:
                    raise R6Error("workflow_not_found", 404, f"工作流 {wf_id} 不存在或尚未发布")
                cur_rev = int(wf["current_revision"])
                if expected_revision != cur_rev:
                    raise R6Error("revision_conflict", 409, f"工作流版本冲突：期望 {expected_revision}，当前 {cur_rev}",
                                  current_revision=cur_rev)
                old_graph = self._current_graph_dict(conn, project_slug, wf_id) or {"tasks": [], "edges": []}
                patched_raw, _ = apply_patch_changes(old_graph, changes)
                # An owner may remove a temporary task or change its deadline
                # without filling unrelated legacy task definitions.
                date_only = wf_id == ADHOC_WORKFLOW_ID and auto_approve and changes and all(
                    op.get("op") == "update_task" and set(op["set"]) == {"due"} for op in changes
                )
                cleanup = wf_id == ADHOC_WORKFLOW_ID and auto_approve and changes and all(
                    op.get("op") == "remove_task" and "expected_status" in op for op in changes
                )
                if cleanup:
                    for op in changes:
                        tid = op["id"]
                        current = conn.execute(
                            "SELECT status FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
                            (project_slug, wf_id, tid),
                        ).fetchone()
                        if (not current or current["status"] != op["expected_status"]
                                or current["status"] not in ("open", "accepted", "verified")):
                            raise R6Error("task_changed", 409, "任务状态已变化或仍在执行，请刷新后重试")
                        if any(tid in (e["from"], e["to"]) for e in old_graph["edges"]):
                            raise R6Error("task_linked", 409, "仍有依赖关联，请先在工作流中处理")
                if measure_utf8_bytes(patched_raw) > MAX_INPUT_BYTES:
                    raise R6Error("input_too_large", 422, "修改后工作流超出大小限制")
                validated = validate_workflow_graph(patched_raw, allow_incomplete=True)
                if cleanup or date_only:
                    # Use validated dates while preserving even the original scope status.
                    due_dates = {item["id"]: item["due"] for item in validated["graph"]["tasks"]}
                    validated["graph"]["tasks"] = [
                        dict(item, due=due_dates[item["id"]]) for item in old_graph["tasks"] if item["id"] in due_dates
                    ]
                    validated["incomplete_fields"] = {}
                self._validate_cross_project_refs(conn, validated["graph"], principal)

                active_ids = [
                    r["task_id"] for r in conn.execute(
                        "SELECT DISTINCT task_id FROM r6_runs WHERE project_slug=? AND workflow_id=? "
                        "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') AND expires_at>?",
                        (project_slug, wf_id, now_ts),
                    )
                ]
                diff = diff_graphs(old_graph, validated["graph"], active_ids)
                draft_id = f"draft-{uuid.uuid4().hex[:10]}"
                draft_status = "incomplete" if validated["incomplete_fields"] else "pending"

                conn.execute(
                    "INSERT INTO r6_workflow_drafts(draft_id, project_slug, workflow_id, base_revision, input_format, "
                    "raw_diagram, graph_json, incomplete_json, conflicts_json, warnings_json, diff_json, source_ref_json, "
                    "status, proposed_by, proposed_instance, request_id, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (draft_id, project_slug, wf_id, cur_rev, "patch", "",
                     _canonical_json(validated["graph"]), _canonical_json(validated["incomplete_fields"]),
                     _canonical_json(validated["potential_conflicts"]), _canonical_json(validated["warnings"]),
                     _canonical_json(diff), _canonical_json({}),
                     draft_status, pid, inst, request_id, now_iso, now_iso),
                )
                result: Dict[str, Any] = {
                    "ok": True,
                    "draft_id": draft_id,
                    "project_slug": project_slug,
                    "workflow_id": wf_id,
                    "base_revision": cur_rev,
                    "status": draft_status,
                    "diff": diff,
                    "incomplete_fields": validated["incomplete_fields"],
                    "potential_conflicts": validated["potential_conflicts"],
                    "conflicts": validated["potential_conflicts"],
                    "warnings": validated["warnings"],
                    "duplicate": False,
                }
                if auto_approve:
                    if not self.is_human_approver(principal, project_slug, "approve_workflow"):
                        raise R6Error("human_approval_required", 403, "受限 Agent 不能直接批准并发布工作流变更")
                    if validated["incomplete_fields"]:
                        raise R6Error("draft_incomplete", 422, "草案仍有缺项，无法直接发布",
                                      incomplete_fields=validated["incomplete_fields"])
                    pub = self._publish_draft_locked(conn, draft_id, pid, actor, review_note, now_ts, now_iso)
                    result.update(pub)
                cur_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS c FROM r6_task_events WHERE project_slug=?", (project_slug,)).fetchone()
                result["cursor"] = f"c{int(cur_row['c'])}"

                self._store_receipt(conn, pid, inst, request_id, req_hash, result, now_iso)
                conn.execute("COMMIT")
            except WorkflowError as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_workflow", {"project_slug": project_slug, "workflow_id": wf_id, "draft_id": draft_id})
        return result

    def _require_recheck(self, conn, project, workflow, task, reason, iso):
        key = (project, workflow, task)
        seq = self._append_event(conn, *key, "basis_changed", reason, now_iso=iso)
        conn.execute("INSERT OR REPLACE INTO r7_reviews VALUES(?,?,?,?)", (*key, seq))
        conn.execute("UPDATE r6_tasks SET needs_recheck=1,recheck_reason=?,updated_at=? "
                     "WHERE project_slug=? AND workflow_id=? AND task_id=?", (reason[:300], iso, *key))
        conn.execute("UPDATE r6_runs SET input_changed=1,input_changed_reason=?,updated_at=? "
                     "WHERE project_slug=? AND workflow_id=? AND task_id=? AND ended_at=''", (reason[:300], iso, *key))

    def _publish_draft_locked(
        self, conn: sqlite3.Connection, draft_id: str, approver_pid: str, approver_label: str,
        note: str, now_ts: float, now_iso: str,
    ) -> Dict[str, Any]:
        draft = conn.execute("SELECT * FROM r6_workflow_drafts WHERE draft_id=?", (draft_id,)).fetchone()
        if draft is None:
            raise R6Error("draft_not_found", 404, "草案不存在")
        if draft["status"] == "approved":
            return {"revision": int(draft["base_revision"]) + 1, "status": "approved", "already_approved": True}
        if draft["status"] == "rejected":
            raise R6Error("draft_rejected", 409, "已驳回的草案不能发布")
        incomplete = _json_load(draft["incomplete_json"], {})
        if incomplete:
            raise R6Error("draft_incomplete", 422, "草案仍有缺项，补齐后才可发布", incomplete_fields=incomplete)

        project_slug = draft["project_slug"]
        wf_id = draft["workflow_id"]
        wf = conn.execute(
            "SELECT * FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
            (project_slug, wf_id),
        ).fetchone()
        cur_rev = int(wf["current_revision"]) if wf else 0
        if int(draft["base_revision"]) != cur_rev:
            raise R6Error("revision_conflict", 409, f"工作流已变更（当前版本 {cur_rev}），请基于新版重新预览",
                          current_revision=cur_rev)

        graph = _json_load(draft["graph_json"], {})
        old_graph = self._current_graph_dict(conn, project_slug, wf_id)
        active_rows = conn.execute(
            "SELECT run_id, task_id FROM r6_runs WHERE project_slug=? AND workflow_id=? "
            "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') AND expires_at>?",
            (project_slug, wf_id, now_ts),
        ).fetchall()
        active_task_ids = {r["task_id"] for r in active_rows}
        diff = diff_graphs(old_graph, graph, active_task_ids)
        if wf_id == ADHOC_WORKFLOW_ID and active_task_ids.intersection(diff["removed_tasks"]):
            raise R6Error("task_active", 409, "临时任务仍在执行，请先归还或完成任务")
        next_rev = cur_rev + 1
        mermaid_text = export_mermaid_flowchart(graph, graph.get("direction", "LR"))

        if wf is None:
            conn.execute(
                "INSERT INTO r6_workflows(project_slug, workflow_id, title, timezone, direction, current_revision, "
                "source_ref_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (project_slug, wf_id, graph.get("title", ""), graph.get("timezone", "Asia/Shanghai"),
                 graph.get("direction", "LR"), next_rev, draft["source_ref_json"], now_iso, now_iso),
            )
        else:
            conn.execute(
                "UPDATE r6_workflows SET title=?, timezone=?, direction=?, current_revision=?, updated_at=? "
                "WHERE project_slug=? AND workflow_id=?",
                (graph.get("title", ""), graph.get("timezone", "Asia/Shanghai"),
                 graph.get("direction", "LR"), next_rev, now_iso, project_slug, wf_id),
            )

        conn.execute(
            "INSERT INTO r6_workflow_versions(project_slug, workflow_id, revision, graph_json, mermaid, "
            "source_ref_json, draft_id, diff_json, created_by, approved_by, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (project_slug, wf_id, next_rev, _canonical_json(graph), mermaid_text,
             draft["source_ref_json"], draft_id, _canonical_json(diff),
             draft["proposed_by"], approver_pid, now_iso),
        )

        # Upsert tasks by stable ID without wiping run history or original_due
        existing_tasks = {
            r["task_id"]: r for r in conn.execute(
                "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=?",
                (project_slug, wf_id),
            )
        }
        new_ids = set()
        for t in graph.get("tasks") or []:
            tid = t["id"]
            new_ids.add(tid)
            old_t = existing_tasks.get(tid)
            if old_t is None:
                conn.execute(
                    "INSERT INTO r6_tasks(project_slug, workflow_id, task_id, title, description, writes_json, reads_json, "
                    "read_only, scope_status, due, original_due, outputs_json, acceptance, source_ref_json, inputs_json, "
                    "recommended_by, workflow_revision, status, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'open', ?, ?)",
                    (project_slug, wf_id, tid, t["title"], t.get("description", ""),
                     _canonical_json(t.get("writes") or []), _canonical_json(t.get("reads") or []),
                     int(bool(t.get("read_only"))), t.get("scope_status", "unknown"),
                     t.get("due", ""), t.get("due", ""),
                     _canonical_json(t.get("outputs") or []), t.get("acceptance", ""),
                     _canonical_json(t.get("source_ref") or {}), _canonical_json(t.get("inputs") or []),
                     t.get("recommended_by", ""), next_rev, now_iso, now_iso),
                )
            else:
                # Preserve original_due for schedule slippage tracking!
                orig_due = old_t["original_due"] or t.get("due", "")
                conn.execute(
                    "UPDATE r6_tasks SET title=?, description=?, writes_json=?, reads_json=?, read_only=?, scope_status=?, "
                    "due=?, original_due=?, outputs_json=?, acceptance=?, source_ref_json=?, inputs_json=?, recommended_by=?, "
                    "workflow_revision=?, updated_at=? WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (t["title"], t.get("description", ""),
                     _canonical_json(t.get("writes") or []), _canonical_json(t.get("reads") or []),
                     int(bool(t.get("read_only"))), t.get("scope_status", "unknown"),
                     t.get("due", ""), orig_due,
                     _canonical_json(t.get("outputs") or []), t.get("acceptance", ""),
                     _canonical_json(t.get("source_ref") or {}), _canonical_json(t.get("inputs") or []),
                     t.get("recommended_by", ""), next_rev, now_iso, project_slug, wf_id, tid),
                )

        # Mark removed tasks archived rather than deleting history
        for old_tid in set(existing_tasks) - new_ids:
            conn.execute(
                "UPDATE r6_tasks SET status='removed', workflow_revision=?, updated_at=? "
                "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                (next_rev, now_iso, project_slug, wf_id, old_tid),
            )

        # Replace edges atomically for this published revision
        conn.execute("DELETE FROM r6_edges WHERE project_slug=? AND workflow_id=?", (project_slug, wf_id))
        for e in graph.get("edges") or []:
            conn.execute(
                "INSERT INTO r6_edges(project_slug, workflow_id, from_task, to_task, requires, outputs_json) "
                "VALUES(?,?,?,?,?,?)",
                (project_slug, wf_id, e["from"], e["to"], e.get("requires", "verified"),
                 _canonical_json(e.get("outputs") or [])),
            )

        # Flag impacted active runs for pause/re-check while preserving unaffected runs
        impacted_set = set(diff["impacted_runs"])
        for row in active_rows:
            if row["task_id"] in impacted_set:
                self._require_recheck(conn, project_slug, wf_id, row["task_id"],
                                      f"工作流已发布至版本 {next_rev}，本任务定义或前置条件已变动", now_iso)

        conn.execute(
            "UPDATE r6_workflow_drafts SET status='approved', reviewed_by=?, review_note=?, updated_at=? WHERE draft_id=?",
            (approver_pid, note, now_iso, draft_id),
        )
        self._append_event(
            conn, project_slug, wf_id, "", "workflow_published",
            f"发布工作流版本 v{next_rev}",
            actor_principal=approver_pid, actor_label=approver_label,
            detail={"draft_id": draft_id, "revision": next_rev, "diff": diff},
            now_ts=now_ts, now_iso=now_iso, mirror_workspace=True,
        )
        return {
            "revision": next_rev,
            "status": "approved",
            "changed": sorted(set(diff["added_tasks"]) | set(diff["changed_tasks"]) | set(diff["removed_tasks"])),
            "added_edges": diff["added_edges"],
            "removed_edges": diff["removed_edges"],
            "impacted_runs": diff["impacted_runs"],
            "preserved_runs": diff["preserved_runs"],
            "diff": diff,
        }

    def approve_draft(self, draft_id: str, principal: Any, *, note: str = "", by: str = "") -> Dict[str, Any]:
        pid = self._principal_id(principal)
        actor = self._actor_label(principal, by)
        now_ts = time.time()
        now_iso = iso_from_ts(now_ts)
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                draft = conn.execute("SELECT project_slug, workflow_id FROM r6_workflow_drafts WHERE draft_id=?", (draft_id,)).fetchone()
                if draft is None:
                    raise R6Error("draft_not_found", 404, "草案不存在")
                self._require_project(conn, draft["project_slug"], principal, "read")
                if not self.is_human_approver(principal, draft["project_slug"], "approve_workflow"):
                    raise R6Error("human_approval_required", 403, "需要有权人工确认后才能发布工作流")
                doc = conn.execute("SELECT graph_json FROM r6_workflow_drafts WHERE draft_id=?", (draft_id,)).fetchone()
                self._validate_cross_project_refs(conn, _json_load(doc[0], {}), principal)
                pub = self._publish_draft_locked(conn, draft_id, pid, actor, note, now_ts, now_iso)
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_workflow", {"project_slug": draft["project_slug"], "workflow_id": draft["workflow_id"]})
        return {"ok": True, "draft_id": draft_id, "project_slug": draft["project_slug"],
                "workflow_id": draft["workflow_id"], **pub}

    def reject_draft(self, draft_id: str, principal: Any, *, note: str = "", by: str = "") -> Dict[str, Any]:
        pid = self._principal_id(principal)
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                draft = conn.execute("SELECT * FROM r6_workflow_drafts WHERE draft_id=?", (draft_id,)).fetchone()
                if draft is None:
                    raise R6Error("draft_not_found", 404, "草案不存在")
                self._require_project(conn, draft["project_slug"], principal, "read")
                if not self.is_human_approver(principal, draft["project_slug"], "approve_workflow"):
                    raise R6Error("human_approval_required", 403, "需要有权人工确认")
                conn.execute(
                    "UPDATE r6_workflow_drafts SET status='rejected', reviewed_by=?, review_note=?, updated_at=? WHERE draft_id=?",
                    (pid, note, now_iso, draft_id),
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": draft["project_slug"], "draft_id": draft_id, "kind": "draft_rejected"})
        return {"ok": True, "draft_id": draft_id, "status": "rejected", "review_note": note}

    def get_workflow(self, project_slug: str, workflow_id: str, principal: Any, *,
                     revision: Optional[int] = None, fmt: str = "graph") -> Dict[str, Any]:
        with self.db._connect() as conn:
            try:
                self._require_project(conn, project_slug, principal, "read")
            except R6Error as exc:
                return exc.as_dict()
            wf = conn.execute(
                "SELECT * FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                (project_slug, workflow_id),
            ).fetchone()
            if wf is None:
                return R6Error("workflow_not_found", 404, f"工作流 {workflow_id} 不存在").as_dict()
            target_rev = revision if revision is not None else int(wf["current_revision"])
            ver = conn.execute(
                "SELECT * FROM r6_workflow_versions WHERE project_slug=? AND workflow_id=? AND revision=?",
                (project_slug, workflow_id, target_rev),
            ).fetchone()
            if ver is not None and (revision is not None or workflow_id != ADHOC_WORKFLOW_ID):
                graph = _json_load(ver["graph_json"], {})
                mermaid_text = ver["mermaid"] or export_mermaid_flowchart(graph, graph.get("direction", "LR"))
            elif target_rev != int(wf["current_revision"]):
                return R6Error("revision_not_found", 404, "没有这个历史版本").as_dict()
            else:
                graph = self._current_graph_dict(conn, project_slug, workflow_id) or {"tasks": [], "edges": []}
                mermaid_text = export_mermaid_flowchart(graph, graph.get("direction", "LR"))
            drafts = [
                {
                    "draft_id": d["draft_id"], "base_revision": int(d["base_revision"]),
                    "status": d["status"], "incomplete_fields": _json_load(d["incomplete_json"], {}),
                    "diff": _json_load(d["diff_json"], {}), "created_at": d["created_at"],
                }
                for d in conn.execute(
                    "SELECT * FROM r6_workflow_drafts WHERE project_slug=? AND workflow_id=? AND status IN ('pending','incomplete') "
                    "ORDER BY created_at DESC LIMIT 10",
                    (project_slug, workflow_id),
                )
            ]
        payload: Dict[str, Any] = {
            "ok": True,
            "project_slug": project_slug,
            "workflow_id": workflow_id,
            "revision": target_rev,
            "current_revision": int(wf["current_revision"]),
            "title": wf["title"],
            "timezone": wf["timezone"],
            "drafts": drafts,
        }
        if fmt == "mermaid":
            payload["mermaid"] = mermaid_text
        else:
            payload["graph"] = graph
            payload["mermaid"] = mermaid_text
        return payload

    # ── R6.2 Preflight & Atomic Task Claim ──────────────────────────────

    def _edge_satisfaction(self, conn: sqlite3.Connection, project_slug: str, workflow_id: str,
                           edge: sqlite3.Row) -> Tuple[bool, List[str], List[Dict[str, Any]]]:
        """Return (satisfied, missing_outputs, available_inputs) for a single incoming edge."""
        from_task = edge["from_task"]
        requires = edge["requires"]
        req_outputs = _json_load(edge["outputs_json"], [])

        sub = conn.execute(
            "SELECT * FROM r6_submissions WHERE project_slug=? AND workflow_id=? AND task_id=? "
            "AND superseded_by='' ORDER BY created_ts DESC LIMIT 1",
            (project_slug, workflow_id, from_task),
        ).fetchone()
        if sub is None:
            return False, list(req_outputs) or [f"{from_task}:submission"], []

        # Check required gate status strictly — plain release or lease expiry NEVER satisfies!
        if requires == "verified" and sub["verification_status"] != "verified":
            return False, list(req_outputs) or [f"{from_task}:verification"], []
        if requires == "accepted" and sub["accepted_status"] != "accepted":
            return False, list(req_outputs) or [f"{from_task}:acceptance"], []
        if sub["accepted_status"] == "returned":
            return False, list(req_outputs) or [f"{from_task}:rework"], []

        outputs_map = _json_load(sub["outputs_json"], {})
        missing: List[str] = []
        avail: List[Dict[str, Any]] = []
        for out_key in req_outputs:
            val = outputs_map.get(out_key)
            if not val:
                missing.append(out_key)
                continue
            # If artifact ID is referenced, ensure it is not revoked or needs_upload
            if isinstance(val, dict) and val.get("artifact_id"):
                art = conn.execute(
                    "SELECT status, revoked, version FROM r6_artifacts WHERE artifact_id=?",
                    (val["artifact_id"],),
                ).fetchone()
                if art is None or art["revoked"] or art["status"] in {"needs_upload", "missing"}:
                    missing.append(f"{out_key}({art['status'] if art else 'missing'})")
                    continue
                avail.append({"key": out_key, "artifact_id": val["artifact_id"], "version": art["version"]})
            else:
                avail.append({"key": out_key, "ref": val})
        return (len(missing) == 0), missing, avail

    def _task_gates(self, conn: sqlite3.Connection, project_slug: str, workflow_id: str, task_id: str,
                    available_inputs: Optional[List[dict]] = None) -> List[dict]:
        gates = []
        for edge in conn.execute(
            "SELECT * FROM r6_edges WHERE project_slug=? AND workflow_id=? AND to_task=? ORDER BY from_task",
            (project_slug, workflow_id, task_id),
        ):
            met, missing, available = self._edge_satisfaction(conn, project_slug, workflow_id, edge)
            if met and available_inputs is not None:
                available_inputs.extend(available)
            gates.append({"from": edge["from_task"], "requires": edge["requires"],
                          "outputs": _json_load(edge["outputs_json"], []), "met": met, "missing": missing})
        return gates

    def _preflight_with_gates(self, conn: sqlite3.Connection, project_slug: str, workflow_id: str,
                              task_id: str, principal: Any, instance_id: str, now_ts: float) -> Dict[str, Any]:
        # Report every gate even if a decision or external input blocks the task first.
        inputs: List[dict] = []
        gates = self._task_gates(conn, project_slug, workflow_id, task_id, inputs)
        result = self._preflight_locked(conn, project_slug, workflow_id, task_id, principal, instance_id,
                                        now_ts, checked_dependencies=(gates, inputs))
        result["prerequisites"] = gates
        return result

    def _preflight_locked(
        self, conn: sqlite3.Connection, project_slug: str, workflow_id: str, task_id: str,
        principal: Any, instance_id: str, now_ts: float, *,
        req_writes: Optional[Sequence[str]] = None,
        req_reads: Optional[Sequence[str]] = None,
        req_read_only: Optional[bool] = None,
        checked_dependencies: Optional[Tuple[List[dict], List[dict]]] = None,
    ) -> Dict[str, Any]:
        task = conn.execute(
            "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
            (project_slug, workflow_id, task_id),
        ).fetchone()
        if task is None or task["status"] == "removed":
            raise R6Error("task_not_found", 404, f"任务 {task_id} 不存在")

        # Check project-level exclusive claim (bidirectional mutex!)
        proj_claim = conn.execute("SELECT * FROM claims WHERE slug=? AND expires_at>?",
                                  (project_slug, now_ts)).fetchone()
        if proj_claim is not None:
            return {
                "state": "conflict",
                "reason": "project_claimed",
                "project_slug": project_slug,
                "workflow_id": workflow_id,
                "task_id": task_id,
                "held_by": proj_claim["claimed_by"],
                "scope": f"project:{project_slug}",
                "claim_granted": False,
                "message": "该项目当前存在项目级独占认领，请先归还后再领取子任务",
            }

        # Check open blocking decisions on this project
        blk = conn.execute(
            "SELECT id, question FROM decisions WHERE project_slug=? AND status='open' AND blocking=1 LIMIT 1",
            (project_slug,),
        ).fetchone()
        if blk is not None:
            return {
                "state": "blocked_decision",
                "project_slug": project_slug,
                "workflow_id": workflow_id,
                "task_id": task_id,
                "decision_id": blk["id"],
                "question": blk["question"],
                "claim_granted": False,
            }

        # Check external pinned inputs (cross-project reuse revocation/availability)
        for inp in _json_load(task["inputs_json"], []):
            ext_proj = str(inp.get("project") or "").strip()
            art_id = str(inp.get("artifact_id") or "").strip()
            if not ext_proj or not art_id:
                continue
            ext_row = conn.execute("SELECT * FROM projects WHERE slug=?", (ext_proj,)).fetchone()
            if ext_row is None or not self.can(principal, ext_proj, "read", dict(ext_row)):
                return {
                    "state": "waiting_dependency",
                    "reason": "input_unavailable",
                    "project_slug": project_slug,
                    "workflow_id": workflow_id,
                    "task_id": task_id,
                    "missing": [f"{art_id}(unavailable)"],
                    "claim_granted": False,
                }
            art = conn.execute(
                "SELECT * FROM r6_artifacts WHERE artifact_id=? AND project_slug=?",
                (art_id, ext_proj),
            ).fetchone()
            if art is None or art["revoked"]:
                return {
                    "state": "waiting_dependency",
                    "reason": "input_revoked",
                    "project_slug": project_slug,
                    "workflow_id": workflow_id,
                    "task_id": task_id,
                    "missing": [f"{art_id}(revoked)"],
                    "claim_granted": False,
                }

        # Check incoming DAG dependencies
        if checked_dependencies is None:
            available_inputs: List[dict] = []
            incoming = self._task_gates(conn, project_slug, workflow_id, task_id, available_inputs)
        else:
            incoming, available_inputs = checked_dependencies
        missing_all: List[str] = []
        waiting_from: List[str] = []
        for edge in incoming:
            if not edge["met"]:
                waiting_from.append(edge["from"])
                missing_all.extend(edge["missing"])
        if waiting_from:
            return {
                "state": "waiting_dependency",
                "project_slug": project_slug,
                "workflow_id": workflow_id,
                "task_id": task_id,
                "from": waiting_from[0] if len(waiting_from) == 1 else waiting_from,
                "missing": missing_all,
                "claim_granted": False,
            }

        pending = conn.execute("SELECT change_seq FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?",
                               (project_slug, workflow_id, task_id)).fetchone()
        if pending:
            return {"state": "review", "reason": "review_required", "change_seq": pending[0],
                    "claim_granted": False, "message": task["recheck_reason"]}

        # Check scope declaration completeness
        writes = [normalize_scope(s) for s in (req_writes if req_writes is not None else _json_load(task["writes_json"], [])) if normalize_scope(s)]
        reads = [normalize_scope(s) for s in (req_reads if req_reads is not None else _json_load(task["reads_json"], [])) if normalize_scope(s)]
        read_only = bool(req_read_only) if req_read_only is not None else bool(task["read_only"])
        if not writes and not reads and not read_only and workflow_id != ADHOC_WORKFLOW_ID and task["scope_status"] == "unknown":
            return {
                "state": "needs_scope",
                "project_slug": project_slug,
                "workflow_id": workflow_id,
                "task_id": task_id,
                "claim_granted": False,
                "message": "任务尚未声明读写范围，请补齐后再领取",
            }

        # A claim may not silently drop or replace the reviewed resource boundaries.
        if workflow_id != ADHOC_WORKFLOW_ID and task["scope_status"] == "declared" and (
            set(writes) != set(_json_load(task["writes_json"], []))
            or set(reads) != set(_json_load(task["reads_json"], []))
            or read_only != bool(task["read_only"])
        ):
            return {"state": "needs_scope", "reason": "scope_mismatch", "claim_granted": False,
                    "message": "读写范围与已发布任务不符，请按原范围领取或先提交修改草案"}

        # Check active runs for same task OR overlapping resource scope (even across projects!)
        active_runs = conn.execute(
            "SELECT * FROM r6_runs WHERE status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
            "AND expires_at > ?",
            (now_ts,),
        ).fetchall()
        pid = self._principal_id(principal)
        merge_risks: List[Dict[str, str]] = []
        for held in active_runs:
            same_task = (
                held["project_slug"] == project_slug
                and held["workflow_id"] == workflow_id
                and held["task_id"] == task_id
            )
            if same_task:
                if held["principal_id"] == pid and held["instance_id"] == instance_id:
                    continue  # idempotent renew by same instance
                return {
                    "state": "conflict",
                    "reason": "already_claimed",
                    "project_slug": project_slug,
                    "workflow_id": workflow_id,
                    "task_id": task_id,
                    "held_by_task": held["task_id"],
                    "held_by": held["actor_label"],
                    "held_run_id": held["run_id"],
                    "scope": f"task:{project_slug}/{workflow_id}/{task_id}",
                    "claim_granted": False,
                }
            # Cross-project resource conflict check (only expose details if caller can read holder project)
            held_writes = _json_load(held["writes_json"], [])
            held_reads = _json_load(held["reads_json"], [])
            overlap = scope_conflict_reason(
                writes, reads, held_writes, held_reads,
                req_read_only=read_only, held_read_only=bool(held["read_only"]),
            )
            if overlap is not None:
                can_see_holder = self.can(principal, held["project_slug"], "read")
                return {
                    "state": "conflict",
                    "reason": "scope_conflict",
                    "kind": overlap["kind"],
                    "project_slug": project_slug,
                    "workflow_id": workflow_id,
                    "task_id": task_id,
                    "scope": overlap["scope"],
                    "held_by_task": held["task_id"] if can_see_holder else "other_project_task",
                    "held_by": held["actor_label"] if can_see_holder else "other_agent",
                    "held_project": held["project_slug"] if can_see_holder else "",
                    "held_workflow": held["workflow_id"] if can_see_holder else "",
                    "claim_granted": False,
                }
            for w_req in writes:
                for w_held in held_writes:
                    mr = detect_merge_risk(w_req, w_held)
                    if mr is not None:
                        can_see_holder = self.can(principal, held["project_slug"], "read")
                        merge_risks.append({
                            **mr,
                            "held_by_task": held["task_id"] if can_see_holder else "other_project_task",
                        })

        ready_res: Dict[str, Any] = {
            "state": "ready",
            "project_slug": project_slug,
            "workflow_id": workflow_id,
            "task_id": task_id,
            "workflow_revision": int(task["workflow_revision"]),
            "source_ref": _json_load(task["source_ref_json"], {}),
            "inputs": available_inputs,
            "writes": writes,
            "reads": reads,
            "read_only": read_only,
            "acceptance": task["acceptance"],
            "claim_granted": False,
        }
        if merge_risks:
            ready_res["warnings"] = merge_risks
        return ready_res

    def preflight(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", instance_id: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Side-effect-free readiness check (never reserves resources)."""
        ts = now_ts if now_ts is not None else time.time()
        inst = self._instance_id(principal, instance_id)
        with self.db._connect() as conn:
            try:
                self._require_project(conn, project_slug, principal, "read")
                wf_id, _ = self._locate_task(conn, project_slug, task_id, workflow_id)
                res = self._preflight_with_gates(conn, project_slug, wf_id, task_id, principal, inst, ts)
                cursor_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS c FROM r6_task_events WHERE project_slug=?", (project_slug,)).fetchone()
                res["cursor"] = f"c{int(cursor_row['c'])}"
                res["ok"] = True
                return res
            except R6Error as exc:
                return exc.as_dict()

    # ── R6.1 Task claim / renew / progress / pause / resume / release ──

    def claim_task(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", instance_id: str = "", by: str = "",
        note: str = "", goal: str = "", eta: str = "", ttl_min: int = DEFAULT_LEASE_MIN,
        writes: Optional[Sequence[str]] = None, reads: Optional[Sequence[str]] = None,
        read_only: Optional[bool] = None, instruction_id: str = "",
        rework_of_run_id: str = "", heartbeat_enabled: bool = False, expected_revision: Optional[int] = None,
        request_id: str = "", now_ts: Optional[float] = None, takeover_run: str = "",
    ) -> Dict[str, Any]:
        """Atomically re-verify prerequisites & scopes and claim a task (creating a new run/epoch)."""
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        ttl = max(1, min(240, int(ttl_min or DEFAULT_LEASE_MIN)))
        req_hash = _sha256({
            "op": "claim", **({"takeover": takeover_run} if takeover_run else {}), "project": project_slug, "wf": workflow_id, "task": task_id,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
            "note": note, "goal": goal, "ttl": ttl, "writes": list(writes or []),
            "reads": list(reads or []), "read_only": read_only,
        })

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "claim")
                prior = self._check_receipt(conn, pid, inst, request_id, req_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                self._expire_runs(conn, ts, iso)
                wf_id, task = self._locate_task(conn, project_slug, task_id, workflow_id, create_adhoc=True, now_iso=iso)
                if expected_revision is not None and task["workflow_revision"] != expected_revision:
                    raise R6Error("revision_conflict", 409, "工作流已更新，请重新读取计划与交接包",
                                  current_revision=task["workflow_revision"], claim_granted=False)
                if takeover_run:
                    if not self.is_human_approver(principal, project_slug, "approve_workflow") or not note.strip():
                        raise R6Error("forbidden", 403, "需要有权用户填写接手原因")
                    old = conn.execute("SELECT * FROM r6_runs WHERE run_id=? AND project_slug=? AND workflow_id=? AND task_id=?",
                                       (takeover_run, project_slug, wf_id, task_id)).fetchone()
                    if not old or old["status"] not in ACTIVE_RUN_STATES or old["expires_at"] <= ts:
                        raise R6Error("run_closed", 409, "原执行已结束，请刷新")
                    self._close_interval(conn, old, ts)
                    conn.execute("UPDATE r6_runs SET status='override_released',liveness='ended',ended_at=?,ended_ts=?,"
                                 "updated_at=?,recovery_note=? WHERE run_id=?", (iso, ts, iso, note[:500], takeover_run))
                    self._append_event(conn, project_slug, wf_id, task_id, "takeover", note,
                                       run_id=takeover_run, actor_principal=pid, actor_label=self._actor_label(principal),
                                       detail={"previous": old["principal_id"]})
                check = self._preflight_locked(
                    conn, project_slug, wf_id, task["task_id"], principal, inst, ts,
                    req_writes=writes, req_reads=reads, req_read_only=read_only,
                )
                if check["state"] != "ready":
                    conn.execute("ROLLBACK" if takeover_run else "COMMIT")
                    return {"ok": False, "status": 409, **check}

                # Check if same (principal_id, instance_id) already holds this task => renew
                existing = conn.execute(
                    "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
                    "AND expires_at > ? AND principal_id=? AND instance_id=? LIMIT 1",
                    (project_slug, wf_id, task["task_id"], ts, pid, inst),
                ).fetchone()
                expires_at = ts + ttl * 60
                if existing is not None:
                    if heartbeat_enabled:
                        self._resume_heartbeat(conn, existing, ts)
                    conn.execute(
                        "UPDATE r6_runs SET expires_at=?, last_report_ts=?, last_report_at=?, heartbeat_enabled=?, "
                        "last_heartbeat_ts=?, liveness=?, updated_at=?, actor_label=? WHERE run_id=?",
                        (expires_at, ts, iso, int(heartbeat_enabled or existing["heartbeat_enabled"]),
                         ts if heartbeat_enabled else existing["last_heartbeat_ts"],
                         "claimed" if existing["status"] == "claimed" else ("live" if heartbeat_enabled else existing["liveness"]),
                         iso, actor, existing["run_id"]),
                    )
                    refreshed = conn.execute("SELECT * FROM r6_runs WHERE run_id=?", (existing["run_id"],)).fetchone()
                    result = {
                        "ok": True, "renewed": True, "claim_granted": True,
                        "run": self._serialize_run(conn, refreshed, ts),
                        "duplicate": False,
                    }
                    self._store_receipt(conn, pid, inst, request_id, req_hash, result, iso)
                    conn.execute("COMMIT")
                    return result

                next_epoch = int(task["last_epoch"] or 0) + 1
                run_id = f"run-{uuid.uuid4().hex[:10]}"
                final_goal = (goal or note or task["title"]).strip()[:500]
                basis_ref = _json_load(task["source_ref_json"], {})
                if instruction_id and "instruction_id" not in basis_ref:
                    basis_ref["instruction_id"] = instruction_id

                eff_rework = rework_of_run_id
                if not eff_rework and task["status"] == "returned":
                    prev_run = conn.execute(
                        "SELECT run_id FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                        "ORDER BY lease_epoch DESC LIMIT 1",
                        (project_slug, wf_id, task["task_id"]),
                    ).fetchone()
                    if prev_run is not None:
                        eff_rework = str(prev_run["run_id"])

                conn.execute(
                    "UPDATE r6_tasks SET last_epoch=?, status='active', needs_recheck=0, recheck_reason='', updated_at=? "
                    "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (next_epoch, iso, project_slug, wf_id, task["task_id"]),
                )
                # Strict separation: claiming a task MUST NOT be equated with actively working.
                conn.execute(
                    "INSERT INTO r6_runs(run_id, project_slug, workflow_id, task_id, workflow_revision, principal_id, "
                    "instance_id, actor_label, lease_epoch, status, liveness, goal, current_action, next_step, "
                    "basis_ref_json, eta, writes_json, reads_json, read_only, instruction_id, rework_of_run_id, "
                    "heartbeat_enabled, last_heartbeat_ts, last_report_ts, last_report_at, started_at, started_ts, "
                    "expires_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?, 'claimed', 'claimed', ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, project_slug, wf_id, task["task_id"], int(task["workflow_revision"]),
                     pid, inst, actor, next_epoch,
                     final_goal, (note or "已领取，尚未上报开始执行").strip()[:300], "",
                     _canonical_json(basis_ref), eta,
                     _canonical_json(check["writes"]), _canonical_json(check["reads"]),
                     int(bool(check["read_only"])), instruction_id, eff_rework,
                     int(bool(heartbeat_enabled)), 0.0,
                     ts, iso, iso, ts, expires_at, iso),
                )
                conn.execute(
                    "INSERT INTO r6_run_intervals(run_id, kind, start_ts, note) VALUES(?, 'claimed', ?, 'claim')",
                    (run_id, ts),
                )
                seq = self._append_event(
                    conn, project_slug, wf_id, task["task_id"], "claim",
                    f"{actor} 领取 {task['task_id']}" + (f"：{note[:80]}" if note else ""),
                    run_id=run_id, lease_epoch=next_epoch,
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"goal": final_goal, "writes": check["writes"], "reads": check["reads"],
                            "read_only": check["read_only"], "rework_of": rework_of_run_id},
                    now_ts=ts, now_iso=iso, mirror_workspace=True,
                )
                created = conn.execute("SELECT * FROM r6_runs WHERE run_id=?", (run_id,)).fetchone()
                result = {
                    "ok": True,
                    "renewed": False,
                    "claim_granted": True,
                    "run_id": run_id,
                    "lease_epoch": next_epoch,
                    "cursor": f"c{seq}",
                    "run": self._serialize_run(conn, created, ts),
                    "duplicate": False,
                }
                self._store_receipt(conn, pid, inst, request_id, req_hash, result, iso)
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_run", {"project_slug": project_slug, "workflow_id": wf_id, "task_id": task_id, "run_id": run_id})
        return result

    def _require_owned_run(
        self, conn: sqlite3.Connection, project_slug: str, task_id: str, principal: Any,
        instance_id: str, *, workflow_id: str = "", run_id: str = "", lease_epoch: Optional[int] = None,
        now_ts: float = 0.0, allow_expired: bool = False,
    ) -> sqlite3.Row:
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        if run_id:
            row = conn.execute("SELECT * FROM r6_runs WHERE run_id=? AND project_slug=?", (run_id, project_slug)).fetchone()
        else:
            wf_id, task = self._locate_task(conn, project_slug, task_id, workflow_id)
            row = conn.execute(
                "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
                "ORDER BY lease_epoch DESC LIMIT 1",
                (project_slug, wf_id, task["task_id"]),
            ).fetchone()
        if row is None:
            raise R6Error("not_claimed", 409, "当前任务没有活动执行")
        if (task_id and row["task_id"] != task_id) or (workflow_id and row["workflow_id"] != workflow_id):
            raise R6Error("run_mismatch", 409, "执行与任务不匹配")
        if not allow_expired and float(row["expires_at"]) <= now_ts:
            raise R6Error("lease_expired", 409, "执行租期已过期，请重新领取")
        if row["status"] not in ACTIVE_RUN_STATES:
            raise R6Error("run_closed", 409, f"执行已结束（状态: {row['status']}）")
        if lease_epoch is not None and int(row["lease_epoch"]) != int(lease_epoch):
            raise R6Error("stale_epoch", 409, f"执行代次已过期（请求 {lease_epoch}，当前 {row['lease_epoch']}）")
        if row["principal_id"] != pid or row["instance_id"] != inst:
            raise R6Error("held_by_other_instance", 409, "当前任务由另一会话持有，不能冒用或越权操作",
                          held_by=row["actor_label"])
        return row

    def renew_task(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", run_id: str = "", instance_id: str = "", lease_epoch: Optional[int] = None,
        ttl_min: int = DEFAULT_LEASE_MIN, heartbeat: bool = True, now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        ttl = max(1, min(240, int(ttl_min or DEFAULT_LEASE_MIN)))
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "work")
                self._expire_runs(conn, ts, iso)
                run = self._require_owned_run(conn, project_slug, task_id, principal, instance_id,
                                              workflow_id=workflow_id, run_id=run_id, lease_epoch=lease_epoch, now_ts=ts)
                expires_at = ts + ttl * 60
                if heartbeat:
                    self._resume_heartbeat(conn, run, ts)
                conn.execute(
                    "UPDATE r6_runs SET expires_at=?, heartbeat_enabled=?, last_heartbeat_ts=?, liveness='live', updated_at=? "
                    "WHERE run_id=?",
                    (expires_at, 1 if heartbeat else int(run["heartbeat_enabled"]),
                     ts if heartbeat else run["last_heartbeat_ts"], iso, run["run_id"]),
                )
                refreshed = conn.execute("SELECT * FROM r6_runs WHERE run_id=?", (run["run_id"],)).fetchone()
                res = {"ok": True, "run": self._serialize_run(conn, refreshed, ts)}
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": project_slug, "task_id": run["task_id"], "kind": "renew"})
        return res

    def progress_task(
        self, project_slug: str, task_id: str, text: str, principal: Any, *,
        workflow_id: str = "", run_id: str = "", instance_id: str = "", lease_epoch: Optional[int] = None,
        next_step: Optional[str] = None, eta: Optional[str] = None, by: str = "",
        state: Optional[str] = None, request_id: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record task-level progress ONLY on this run — NEVER overwrites project brief/doing/next."""
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        clean_text = (text or "").strip()[:500]
        if not clean_text:
            return R6Error("validation_failed", 422, "进展说明不能为空").as_dict()
        if state is not None and state not in ACTIVE_RUN_STATES:
            return R6Error("invalid_state", 422, f"不支持的执行状态: {state!r}").as_dict()
        req_hash = _sha256({
            "op": "progress", "project": project_slug, "wf": workflow_id, "task": task_id,
            "run_id": run_id, "epoch": lease_epoch, "text": clean_text, "next": next_step, "state": state,
        })

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "work")
                prior = self._check_receipt(conn, pid, inst, request_id, req_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                self._expire_runs(conn, ts, iso)
                run = self._require_owned_run(conn, project_slug, task_id, principal, inst,
                                              workflow_id=workflow_id, run_id=run_id, lease_epoch=lease_epoch, now_ts=ts)
                old_state = run["status"]
                new_state = state if state is not None else ("working" if old_state == "claimed" else old_state)
                if new_state != old_state:
                    self._close_interval(conn, run, ts)
                    conn.execute("INSERT INTO r6_run_intervals(run_id, kind, start_ts, note) VALUES(?,?,?,?)",
                                 (run["run_id"], new_state, ts, clean_text[:120]))

                elif new_state == "working" and run["heartbeat_enabled"]:
                    self._resume_heartbeat(conn, run, ts)

                next_liveness = (
                    "live" if new_state == "working"
                    else ("claimed" if new_state == "claimed"
                          else ("unknown" if new_state == "offline" else run["liveness"]))
                )
                conn.execute(
                    "UPDATE r6_runs SET status=?, current_action=?, next_step=?, eta=?, last_report_ts=?, "
                    "last_report_at=?, last_heartbeat_ts=?, liveness=?, updated_at=? WHERE run_id=?",
                    (new_state, clean_text,
                     (next_step.strip()[:300] if isinstance(next_step, str) else run["next_step"]),
                     (eta.strip()[:80] if isinstance(eta, str) else run["eta"]),
                     ts, iso, ts if new_state == "working" and run["heartbeat_enabled"] else run["last_heartbeat_ts"],
                     next_liveness,
                     iso, run["run_id"]),
                )
                seq = self._append_event(
                    conn, project_slug, run["workflow_id"], run["task_id"],
                    "state_change" if new_state != old_state else "progress",
                    clean_text, run_id=run["run_id"], lease_epoch=run["lease_epoch"],
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"from_state": old_state, "to_state": new_state, "next_step": next_step or ""},
                    now_ts=ts, now_iso=iso, mirror_workspace=False,
                )
                refreshed = conn.execute("SELECT * FROM r6_runs WHERE run_id=?", (run["run_id"],)).fetchone()
                result = {
                    "ok": True,
                    "cursor": f"c{seq}",
                    "run": self._serialize_run(conn, refreshed, ts),
                    "duplicate": False,
                }
                self._store_receipt(conn, pid, inst, request_id, req_hash, result, iso)
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_run", {"project_slug": project_slug, "task_id": run["task_id"], "run_id": run["run_id"]})
        return result

    def release_task(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", run_id: str = "", instance_id: str = "", lease_epoch: Optional[int] = None,
        force: bool = False, reason: str = "", recovery_note: str = "", by: str = "",
        cancel: bool = False, now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Release or cancel a task run. NEVER triggers downstream unlock."""
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if force:
                    if not self.is_human_approver(principal, project_slug, "manage"):
                        raise R6Error("forbidden", 403, "强制释放需要管理员权限")
                    if not (reason or "").strip():
                        raise R6Error("validation_failed", 422, "强制释放必须填写原因")
                    self._require_project(conn, project_slug, principal, "read")
                    if run_id:
                        run = conn.execute("SELECT * FROM r6_runs WHERE run_id=? AND project_slug=?", (run_id, project_slug)).fetchone()
                    else:
                        wf_id, task = self._locate_task(conn, project_slug, task_id, workflow_id)
                        run = conn.execute(
                            "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                            "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
                            "ORDER BY lease_epoch DESC LIMIT 1",
                            (project_slug, wf_id, task["task_id"]),
                        ).fetchone()
                    if run is None:
                        raise R6Error("not_claimed", 409, "当前任务没有活动执行")
                else:
                    self._require_project(conn, project_slug, principal, "work")
                    run = self._require_owned_run(conn, project_slug, task_id, principal, inst,
                                                  workflow_id=workflow_id, run_id=run_id, lease_epoch=lease_epoch,
                                                  now_ts=ts, allow_expired=True)

                end_status = "cancelled" if cancel else ("override_released" if force else "released")
                self._close_interval(conn, run, ts)
                conn.execute(
                    "UPDATE r6_runs SET status=?, liveness='ended', ended_at=?, ended_ts=?, recovery_note=?, updated_at=? "
                    "WHERE run_id=?",
                    (end_status, iso, ts, (recovery_note or reason).strip()[:1000], iso, run["run_id"]),
                )
                conn.execute(
                    "UPDATE r6_tasks SET status=CASE WHEN status='active' THEN 'open' ELSE status END, updated_at=? "
                    "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (iso, project_slug, run["workflow_id"], run["task_id"]),
                )
                summary = (
                    f"管理员强制释放 {run['task_id']}：{reason.strip()[:100]}" if force
                    else (f"取消执行 {run['task_id']}" if cancel else f"归还任务 {run['task_id']}（未触发下游解锁）")
                )
                seq = self._append_event(
                    conn, project_slug, run["workflow_id"], run["task_id"],
                    "override_release" if force else ("cancel" if cancel else "release"),
                    summary, run_id=run["run_id"], lease_epoch=run["lease_epoch"],
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"reason": reason, "recovery_note": recovery_note, "unlocked": []},
                    now_ts=ts, now_iso=iso, mirror_workspace=True,
                )
                refreshed = conn.execute("SELECT * FROM r6_runs WHERE run_id=?", (run["run_id"],)).fetchone()
                result = {
                    "ok": True,
                    "released": True,
                    "status": end_status,
                    "unlocked": [],
                    "cursor": f"c{seq}",
                    "run": self._serialize_run(conn, refreshed, ts),
                }
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_run", {"project_slug": project_slug, "task_id": run["task_id"], "run_id": run["run_id"]})
        return result
