"""R5 project storytelling, evidence versions, documents and review store."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover - Python < 3.9 fallback
    ZoneInfo = None  # type: ignore


DOC_KINDS = {"proposal", "report", "weekly", "overview", "brief"}
EVIDENCE_KINDS = {"design", "target", "actual"}
INTENTS = {"comment", "question", "idea", "request_change"}
REVIEW_ACTIONS = {"approve", "return", "reopen"}
MEDIA_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
ROLE_RANK = {"viewer": 1, "commenter": 2, "editor": 3, "reviewer": 4, "acceptor": 5, "owner": 6}
MEMBER_ROLES = tuple(ROLE_RANK.keys())
UPLOAD_MIMES = {
    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg",
}
MAX_UPLOAD_BYTES = 2_000_000
TEMPLATES_FILE = Path(__file__).resolve().parent.parent / "page_system" / "r5-templates.json"


def _templates() -> Dict[str, Any]:
    try:
        raw = json.loads(TEMPLATES_FILE.read_text(encoding="utf-8"))
        templates = raw.get("templates") or []
        return {"default": raw.get("default") or (templates[0]["id"] if templates else "team"),
                "by_id": {str(item["id"]): item for item in templates if isinstance(item, dict) and item.get("id")}}
    except Exception:
        fallback = {"id": "team", "label": "团队", "home_title": "今日总览", "home_brief_label": "当前简报",
                    "project_label": "项目", "deliverable_label": "交付项",
                    "nav_labels": {"overview": "项目概述", "weekly": "项目周讯", "evidence": "成果",
                                   "documents": "方案与决定", "materials": "全部资料"},
                    "sections": {"stage": "当前阶段", "review": "审阅结论", "annotations": "批注",
                                 "versions": "历史版本", "responses": "上一版意见"},
                    "doc_label": "方案审阅", "review_enabled": True, "approve_label": "同意方向",
                    "return_label": "退回修订", "empty_weekly": "本期尚未整理。", "generate_label": "生成面板",
                    "project_command_placeholder": "把目标图和样机差异整理成验收清单"}
        return {"default": "team", "by_id": {"team": fallback}}

CONTENT_FIELDS = {
    "owner", "tagline", "overview_md", "overview_updated_at",
    "brief_md", "brief_as_of", "brief_updated_at",
    "weekly_title", "weekly_md", "weekly_period_start", "weekly_period_end",
    "weekly_as_of", "weekly_status", "weekly_updated_at", "weekly_history",
    "stage_title", "stage_detail", "timezone", "milestones",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _zone(tz_name: str):
    if ZoneInfo is None:
        return timezone(timedelta(hours=8))
    try:
        return ZoneInfo(tz_name or "Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))


def _today_str(tz_name: str = "Asia/Shanghai") -> str:
    return datetime.now(_zone(tz_name)).date().isoformat()


def _date_part(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return value[:10]
    return ""


def _add_days(value: str, days: int) -> str:
    try:
        return (date.fromisoformat(value) + timedelta(days=days)).isoformat()
    except ValueError:
        return value


def _plain_first_paragraph(markdown: str) -> str:
    for block in re.split(r"\n\s*\n", (markdown or "").strip()):
        line = " ".join(part.strip() for part in block.strip().splitlines() if part.strip())
        if not line:
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^[-*+]\s+|^\d+[.)]\s+", "", line)
        line = re.sub(r"[`*_>]", "", line).strip()
        if line:
            return line
    return ""


def _utf16_slice(text: str, start: int, end: int) -> str:
    """Slice using UTF-16 code unit offsets (the units the browser sends)."""
    raw = text.encode("utf-16-le")
    total = len(raw) // 2
    start = max(0, min(start, total))
    end = max(start, min(end, total))
    return raw[start * 2:end * 2].decode("utf-16-le", errors="ignore")


def _utf16_find(text: str, needle: str) -> Optional[tuple[int, int]]:
    if not needle:
        return None
    if text.count(needle) != 1:
        return None
    idx = text.index(needle)
    start = len(text[:idx].encode("utf-16-le")) // 2
    end = start + len(needle.encode("utf-16-le")) // 2
    return start, end


def _json_load(value: Any, fallback: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    try:
        parsed = json.loads(value or "null")
        return fallback if parsed is None else parsed
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _project_blocks(raw):
    """Normalize both legacy title-keyed sections and structured module lists."""
    blocks = []
    rows = raw.items() if isinstance(raw, dict) else enumerate(raw or [], 1) if isinstance(raw, list) else []
    for name, value in rows:
        data = value if isinstance(value, dict) else {}
        text = data.get("markdown") or data.get("body") or data.get("text") or (value if isinstance(value, str) else "")
        block = {"title": str(data.get("title") or name), "kind": str(data.get("kind") or ""),
                 "markdown": text if isinstance(text, str) else "", "items": []}
        items = value if isinstance(value, list) else data.get("items", [])
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict):
                label = next((item.get(k) for k in ("label", "text", "title", "name", "detail", "body") if item.get(k)), "")
                block["items"].append(dict(label=str(label), status=str(item.get("status") or ""), done=item.get("done") is True))
            elif isinstance(item, (str, int, float)):
                block["items"].append({"label": str(item)})
        blocks.append(block)
    return blocks


class R5Store:
    """Versioned R5 content kept beside the existing workspace database."""

    def __init__(self, db, instance_dir: Path | str) -> None:
        self.db = db
        self.instance_dir = Path(instance_dir)
        self.db.instance_dir = self.instance_dir
        self.media_dir = self.instance_dir / "r5" / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self._templates = _templates()
        self.init_schema()

    def init_schema(self) -> None:
        with self.db._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS r5_projects (
                    project_slug TEXT PRIMARY KEY,
                    owner TEXT NOT NULL DEFAULT '',
                    tagline TEXT NOT NULL DEFAULT '',
                    overview_md TEXT NOT NULL DEFAULT '',
                    overview_updated_at TEXT NOT NULL DEFAULT '',
                    overview_revision INTEGER NOT NULL DEFAULT 0,
                    brief_md TEXT NOT NULL DEFAULT '',
                    brief_as_of TEXT NOT NULL DEFAULT '',
                    brief_updated_at TEXT NOT NULL DEFAULT '',
                    brief_revision INTEGER NOT NULL DEFAULT 0,
                    weekly_title TEXT NOT NULL DEFAULT '',
                    weekly_md TEXT NOT NULL DEFAULT '',
                    weekly_period_start TEXT NOT NULL DEFAULT '',
                    weekly_period_end TEXT NOT NULL DEFAULT '',
                    weekly_as_of TEXT NOT NULL DEFAULT '',
                    weekly_status TEXT NOT NULL DEFAULT '',
                    weekly_updated_at TEXT NOT NULL DEFAULT '',
                    weekly_history_json TEXT NOT NULL DEFAULT '[]',
                    stage_title TEXT NOT NULL DEFAULT '',
                    stage_detail TEXT NOT NULL DEFAULT '',
                    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                    milestones_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS r5_deliverables (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    title TEXT NOT NULL,
                    owner TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    due_review TEXT NOT NULL DEFAULT '',
                    due_delivery TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '',
                    current_step TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_r5_deliverables_project
                    ON r5_deliverables(project_slug, sort_order, id);
                CREATE TABLE IF NOT EXISTS r5_evidence (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    deliverable_id TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'actual',
                    version TEXT NOT NULL DEFAULT '',
                    image_path TEXT NOT NULL DEFAULT '',
                    caption TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    date TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    acceptance TEXT NOT NULL DEFAULT '',
                    acceptance_note TEXT NOT NULL DEFAULT '',
                    accepted_at TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_r5_evidence_project
                    ON r5_evidence(project_slug, sort_order, id);
                CREATE TABLE IF NOT EXISTS r5_documents (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'proposal',
                    summary TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'in_review',
                    current_version INTEGER NOT NULL DEFAULT 1,
                    review_due TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_r5_documents_project
                    ON r5_documents(project_slug, updated_at DESC);
                CREATE TABLE IF NOT EXISTS r5_document_versions (
                    doc_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    blocks_json TEXT NOT NULL DEFAULT '[]',
                    author TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    return_reason TEXT NOT NULL DEFAULT '',
                    responses_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (doc_id, version)
                );
                CREATE TABLE IF NOT EXISTS r5_reviews (
                    doc_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'pending',
                    note TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS r5_doc_annotations (
                    id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    paragraph_id TEXT NOT NULL,
                    quote TEXT NOT NULL,
                    start_offset INTEGER NOT NULL DEFAULT 0,
                    end_offset INTEGER NOT NULL DEFAULT 0,
                    comment TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT 'comment',
                    author_id TEXT NOT NULL DEFAULT '',
                    author_label TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_r5_annotations_doc
                    ON r5_doc_annotations(doc_id, version, created_at);
                CREATE TABLE IF NOT EXISTS r5_requests (
                    id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'create_panel',
                    message TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    author TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS r5_receipts (
                    principal_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (principal_id, request_id)
                );
                CREATE TABLE IF NOT EXISTS r5_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS r5_members (
                    project_slug TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'viewer',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (project_slug, principal_id)
                );
                CREATE TABLE IF NOT EXISTS r5_proposals (
                    id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL,
                    project_slug TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    fields_json TEXT NOT NULL DEFAULT '{}',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    missing_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_by TEXT NOT NULL DEFAULT '',
                    created_by_label TEXT NOT NULL DEFAULT '',
                    template TEXT NOT NULL DEFAULT 'team',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    confirm_request_id TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_r5_proposals_request ON r5_proposals(request_id);
                CREATE TABLE IF NOT EXISTS r5_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    entity TEXT NOT NULL,
                    entity_id TEXT NOT NULL DEFAULT '',
                    field TEXT NOT NULL,
                    old_value TEXT NOT NULL DEFAULT '',
                    new_value TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    actor TEXT NOT NULL DEFAULT '',
                    request_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r5_changes_project ON r5_changes(project_slug, id DESC);
                """
            )
            # Additive migrations for workspaces created by the previous R5 slice.
            migrations = {
                "r5_evidence": {
                    "file_hash": "TEXT NOT NULL DEFAULT ''",
                    "mime": "TEXT NOT NULL DEFAULT ''",
                    "size_bytes": "INTEGER NOT NULL DEFAULT 0",
                    "uploaded_by": "TEXT NOT NULL DEFAULT ''",
                },
                "r5_doc_annotations": {
                    "visibility": "TEXT NOT NULL DEFAULT 'project'",
                },
                "r5_requests": {
                    "claimed_by": "TEXT NOT NULL DEFAULT ''",
                    "claimed_at": "TEXT NOT NULL DEFAULT ''",
                    "proposal_id": "TEXT NOT NULL DEFAULT ''",
                    "result_json": "TEXT NOT NULL DEFAULT ''",
                    "author_id": "TEXT NOT NULL DEFAULT ''",
                },
            }
            for table, columns in migrations.items():
                existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                for name, ddl in columns.items():
                    if name not in existing:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    # ── identities, membership, scene templates ──────────────────────────

    def _actor_name(self, principal) -> str:
        if principal is None:
            return "本地用户"
        if getattr(principal, "kind", "") == "service":
            return "本地用户"
        return getattr(principal, "actor_label", "") or getattr(principal, "principal_id", "")

    def _visibility(self, slug: str) -> str:
        project = self.db.get_project(slug) or {}
        value = str(project.get("visibility") or "public").lower()
        return value if value in {"public", "private", "internal"} else "public"

    @staticmethod
    def project_role(principal, slug: str, project=None, member_role=None) -> Optional[str]:
        """Share role resolution with bulk projections that already loaded project and member rows."""
        if principal is None:
            return "owner"
        permissions = getattr(principal, "permissions", frozenset())
        grants = getattr(principal, "resource_grants", frozenset())
        kind = getattr(principal, "kind", "")
        if kind in {"human", "service"} and "admin" in permissions and "*" in grants:
            return "owner"
        if kind == "service":
            return "owner"
        if kind == "agent":
            if "write" in permissions and (f"project:{slug}" in grants or "*" in grants):
                return "editor"
            if "read" in permissions and (f"project:{slug}" in grants or "*" in grants):
                return "viewer"
            return None
        if member_role in ROLE_RANK:
            return member_role
        if project and str(project.get("visibility") or "public").lower() not in {"private", "internal"}:
            if "read" in permissions:
                return "viewer"
        return None

    def role_for(self, principal, slug: str, project: Optional[Dict[str, Any]] = None) -> Optional[str]:
        role = self.project_role(principal, slug)
        if role or getattr(principal, "kind", "") == "agent":
            return role
        with self.db._connect() as conn:
            row = conn.execute(
                "SELECT role FROM r5_members WHERE project_slug=? AND principal_id=?",
                (slug, getattr(principal, "principal_id", "")),
            ).fetchone()
        if row and row["role"] in ROLE_RANK:
            return row["role"]
        return self.project_role(principal, slug, project if project is not None else self.db.get_project(slug))

    def can(self, principal, slug: str, action: str, project: Optional[Dict[str, Any]] = None) -> bool:
        kind = getattr(principal, "kind", "service") if principal is not None else "service"
        permissions = getattr(principal, "permissions", frozenset()) if principal is not None else frozenset({"read", "write", "admin"})
        grants = getattr(principal, "resource_grants", frozenset()) if principal is not None else frozenset({"*"})
        if action == "create_project":
            if principal is None or kind == "service":
                return True
            return kind == "human" and "write" in permissions and ("admin" in permissions or principal.allows("write", "projects"))
        role = self.role_for(principal, slug, project)
        if role is None:
            return False
        rank = ROLE_RANK.get(role, 0)
        if action == "read":
            return True
        if action == "comment":
            return rank >= ROLE_RANK["commenter"]
        if action == "edit":
            return rank >= ROLE_RANK["editor"]
        if action == "approve_workflow":
            # Personal owners can publish a task plan with document reviews disabled.
            return kind in {"human", "service"} and (role == "owner" or self.can(principal, slug, "review", project))
        if action == "review":
            return (rank >= ROLE_RANK["reviewer"] and kind in {"human", "service"}
                    and bool(self.get_scene().get("review_enabled", True)))
        if action == "accept":
            return rank >= ROLE_RANK["acceptor"] and kind in {"human", "service"}
        if action == "manage":
            if kind not in {"human", "service"}:
                return False
            return role == "owner" or ("admin" in permissions and "*" in grants)
        return False

    def get_scene_id(self) -> str:
        with self.db._connect() as conn:
            row = conn.execute("SELECT value FROM r5_settings WHERE key='scene'").fetchone()
        sid = (row["value"] if row else "") or self._templates["default"]
        return sid if sid in self._templates["by_id"] else self._templates["default"]

    def get_scene(self) -> Dict[str, Any]:
        sid = self.get_scene_id()
        template = dict(self._templates["by_id"][sid])
        template["id"] = sid
        return template

    def set_scene(self, scene_id: str) -> Dict[str, Any]:
        if scene_id not in self._templates["by_id"]:
            raise ValueError("未知的场景模板")
        with self.db._connect() as conn:
            conn.execute(
                "INSERT INTO r5_settings (key, value) VALUES ('scene', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (scene_id,),
            )
        return self.get_scene()

    def members(self, slug: str) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM r5_members WHERE project_slug=? ORDER BY role, principal_id", (slug,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_member(self, slug: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        principal_id = str(payload.get("principal_id") or "").strip()
        role = str(payload.get("role") or "viewer")
        if not principal_id or len(principal_id) > 120:
            raise ValueError("成员身份标识无效")
        if role not in ROLE_RANK:
            raise ValueError("成员角色无效")
        display = str(payload.get("display_name") or "")[:120]
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT * FROM r5_members WHERE project_slug=? AND principal_id=?", (slug, principal_id),
                ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE r5_members SET display_name=?, role=?, updated_at=?, revision=? "
                        "WHERE project_slug=? AND principal_id=?",
                        (display or existing["display_name"], role, now, int(existing["revision"]) + 1, slug, principal_id),
                    )
                else:
                    conn.execute(
                        "INSERT INTO r5_members (project_slug, principal_id, display_name, role, created_at, updated_at, revision) "
                        "VALUES (?,?,?,?,?,?,1)",
                        (slug, principal_id, display, role, now, now),
                    )
                fresh = conn.execute(
                    "SELECT * FROM r5_members WHERE project_slug=? AND principal_id=?", (slug, principal_id),
                ).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return dict(fresh)

    def remove_member(self, slug: str, principal_id: str) -> bool:
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM r5_members WHERE project_slug=? AND principal_id=?", (slug, principal_id),
                ).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    return False
                if row["role"] == "owner":
                    owners = conn.execute(
                        "SELECT COUNT(*) AS n FROM r5_members WHERE project_slug=? AND role='owner'", (slug,),
                    ).fetchone()["n"]
                    if int(owners) <= 1:
                        conn.execute("ROLLBACK")
                        raise ValueError("至少保留一名项目所有者")
                conn.execute(
                    "DELETE FROM r5_members WHERE project_slug=? AND principal_id=?", (slug, principal_id),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return True

    # ── change history and stale checks ──────────────────────────────────

    @staticmethod
    def _iso_after(a: str, b: str) -> bool:
        if not a or not b:
            return False
        try:
            return datetime.fromisoformat(a) > datetime.fromisoformat(b)
        except (TypeError, ValueError):
            return a > b

    def _log_change(self, conn, slug: str, entity: str, entity_id: str, field: str,
                    old: Any, new: Any, source: str, actor: str, request_id: str = "") -> None:
        if str(old) == str(new):
            return
        conn.execute(
            "INSERT INTO r5_changes (project_slug, entity, entity_id, field, old_value, new_value, source, actor, request_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (slug, entity, entity_id, field, str(old or "")[:4000], str(new or "")[:4000],
             source[:500], actor[:120], request_id[:120], _now_iso()),
        )

    def changes(self, slug: str, limit: int = 30) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM r5_changes WHERE project_slug=? ORDER BY id DESC LIMIT ?", (slug, max(1, min(limit, 100))),
            ).fetchall()
        return [dict(row) for row in rows]

    def _brief_needs_review(self, conn, slug: str, brief_as_of: str) -> bool:
        row = conn.execute(
            "SELECT created_at FROM r5_changes WHERE project_slug=? AND field IN ('due_review','due_delivery') "
            "ORDER BY id DESC LIMIT 1",
            (slug,),
        ).fetchone()
        if not row or not brief_as_of:
            return False
        return self._iso_after(row["created_at"], brief_as_of)

    # ── project members, proposals and rescheduling ──────────────────────

    @staticmethod
    def _valid_due(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if not re.match(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?(\+\d{2}:\d{2}|Z)?)?$", text):
            raise ValueError("日期时间格式无效")
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("日期无效") from exc
        return text[:40]

    @staticmethod
    def _slug_for(name: str) -> str:
        cleaned = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fa5]+", "-", (name or "").strip()).strip("-")
        if cleaned:
            return cleaned[:48].lower()
        return "project-" + hashlib.sha1((name or str(time.time())).encode("utf-8")).hexdigest()[:8]

    def project_proposals(self, principal=None, project_slug: Optional[str] = None,
                          status: Optional[str] = "draft") -> List[Dict[str, Any]]:
        query = "SELECT * FROM r5_proposals"
        clauses: List[str] = []
        params: List[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if project_slug is not None:
            clauses.append("project_slug=?")
            params.append(project_slug)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC, id DESC"
        with self.db._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        out = []
        for row in rows:
            item = self._proposal_row(row)
            slug = item.get("project_slug") or ""
            if principal is not None and slug:
                if not self.can(principal, slug, "read"):
                    continue
            elif principal is not None and not slug:
                kind = getattr(principal, "kind", "")
                if kind not in {"human", "service", "agent"}:
                    continue
                if kind == "agent" and "write" not in getattr(principal, "permissions", frozenset()):
                    continue
            out.append(item)
        return out

    def _proposal_row(self, row) -> Dict[str, Any]:
        item = dict(row)
        item["fields"] = _json_load(item.pop("fields_json", "{}"), {})
        item["sources"] = _json_load(item.pop("sources_json", "[]"), [])
        item["missing"] = _json_load(item.pop("missing_json", "[]"), [])
        item["result"] = _json_load(item.pop("result_json", "{}"), {})
        return item

    def get_proposal(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
        return self._proposal_row(row) if row else None

    def can_handle_request(self, principal, row) -> bool:
        if "write" not in principal.permissions:
            return False
        if row["project_slug"]:
            return self.can(principal, row["project_slug"], "edit")
        return principal.kind in {"human", "service"} or (
            principal.kind == "agent" and bool({"*", "projects", "r5:requests"} & principal.resource_grants)
        )

    def create_proposal(self, payload: Dict[str, Any], principal, *, source: str = "panel") -> Dict[str, Any]:
        kind = str(payload.get("kind") or "create_project")
        if kind not in {"create_project", "update_project", "reschedule"}:
            raise ValueError("未知的提案类型")
        fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
        from .r8_covers import validate_proposal_cover
        validate_proposal_cover(kind, fields)
        sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
        missing = payload.get("missing") if isinstance(payload.get("missing"), list) else []
        request_id = str(payload.get("request_id") or "")
        project_slug = str(payload.get("project_slug") or "").strip()
        actor = self._actor_name(principal)
        actor_id = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        now = _now_iso()
        proposal_id = "prop-" + uuid.uuid4().hex[:10]
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if request_id:
                    req = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
                    if not req:
                        raise KeyError(request_id)
                    if not self.can_handle_request(principal, req):
                        raise PermissionError("当前身份不能处理该指令")
                    if req["project_slug"] and (project_slug != req["project_slug"] or kind == "create_project"):
                        raise ValueError("项目指令的提案必须指向原项目")
                    if req["status"] in {"withdrawn", "cancelled"}:
                        raise RuntimeError("request_closed")
                    if req["status"] == "processed":
                        raise RuntimeError("conflict")
                    if req["proposal_id"]:
                        existing = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (req["proposal_id"],)).fetchone()
                        if existing and existing["status"] == "draft":
                            conn.execute("ROLLBACK")
                            return self._proposal_row(existing)
                    if req["claimed_by"] and req["claimed_by"] != actor_id:
                        kind_pr = getattr(principal, "kind", "")
                        if kind_pr == "agent":
                            raise RuntimeError("conflict")
                if project_slug and kind != "create_project":
                    project = self.db.get_project(project_slug)
                    if not project:
                        raise KeyError(project_slug)
                    if not self.can(principal, project_slug, "edit", project):
                        raise PermissionError("没有编辑该项目的权限")
                title = str(payload.get("title") or fields.get("name") or (self.db.get_project(project_slug).get("name") if project_slug and self.db.get_project(project_slug) else kind))
                conn.execute(
                    "INSERT INTO r5_proposals (id, request_id, kind, project_slug, title, fields_json, sources_json, missing_json, "
                    " status, created_by, created_by_label, template, created_at, updated_at, revision) "
                    "VALUES (?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,1)",
                    (proposal_id, request_id, kind, project_slug, title[:240],
                     json.dumps(fields, ensure_ascii=False), json.dumps(sources, ensure_ascii=False),
                     json.dumps([str(m) for m in missing], ensure_ascii=False),
                     actor_id, actor, str(payload.get("template") or self.get_scene_id()), now, now),
                )
                if request_id:
                    conn.execute(
                        "UPDATE r5_requests SET status='proposed', proposal_id=?, updated_at=?, revision=revision+1 WHERE id=?",
                        (proposal_id, now, request_id),
                    )
                fresh = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self._proposal_row(fresh)

    def update_proposal(self, proposal_id: str, fields: Dict[str, Any], expected_revision: Optional[int], principal) -> Dict[str, Any]:
        if not isinstance(fields, dict):
            raise ValueError("提案字段无效")
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                if not row:
                    raise KeyError(proposal_id)
                if row["status"] != "draft":
                    raise RuntimeError("conflict")
                if expected_revision is not None and int(expected_revision) != int(row["revision"]):
                    raise RuntimeError("conflict")
                slug = row["project_slug"]
                if slug and not self.can(principal, slug, "edit"):
                    raise PermissionError("没有编辑该项目的权限")
                current = _json_load(row["fields_json"], {})
                current.update(fields)
                from .r8_covers import validate_proposal_cover
                validate_proposal_cover(row["kind"], current)
                missing = [m for m in _json_load(row["missing_json"], []) if isinstance(m, str)]
                conn.execute(
                    "UPDATE r5_proposals SET fields_json=?, missing_json=?, title=?, updated_at=?, revision=? WHERE id=?",
                    (json.dumps(current, ensure_ascii=False), json.dumps(missing, ensure_ascii=False),
                     str(current.get("name") or row["title"])[:240], _now_iso(), int(row["revision"]) + 1, proposal_id),
                )
                fresh = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self._proposal_row(fresh)

    def cancel_proposal(self, proposal_id: str, principal) -> Dict[str, Any]:
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                if not row:
                    raise KeyError(proposal_id)
                if row["status"] != "draft":
                    raise RuntimeError("conflict")
                if row["project_slug"] and not self.can(principal, row["project_slug"], "edit"):
                    raise PermissionError("没有编辑该项目的权限")
                now = _now_iso()
                conn.execute("UPDATE r5_proposals SET status='cancelled', updated_at=?, revision=? WHERE id=?",
                             (now, int(row["revision"]) + 1, proposal_id))
                if row["request_id"]:
                    req = conn.execute("SELECT * FROM r5_requests WHERE id=?", (row["request_id"],)).fetchone()
                    if req and req["status"] != "withdrawn":
                        conn.execute(
                            "UPDATE r5_requests SET status='pending', proposal_id='', claimed_by='', claimed_at='', updated_at=?, revision=revision+1 WHERE id=?",
                            (now, row["request_id"]),
                        )
                fresh = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self._proposal_row(fresh)

    def _apply_update_fields(self, conn, slug: str, fields: Dict[str, Any], actor: str,
                             source: str, request_id: str) -> Dict[str, Any]:
        project = conn.execute("SELECT * FROM projects WHERE slug=?", (slug,)).fetchone()
        if not project:
            raise KeyError(slug)
        content = conn.execute("SELECT * FROM r5_projects WHERE project_slug=?", (slug,)).fetchone()
        now = _now_iso()
        if content is None:
            conn.execute(
                "INSERT INTO r5_projects (project_slug, updated_at, revision) VALUES (?,?,1)", (slug, now),
            )
            content = conn.execute("SELECT * FROM r5_projects WHERE project_slug=?", (slug,)).fetchone()
        deliverable = None
        deliverable_id = str(fields.get("deliverable_id") or "")
        if deliverable_id:
            deliverable = conn.execute("SELECT * FROM r5_deliverables WHERE id=? AND project_slug=?", (deliverable_id, slug)).fetchone()
            # project_payload synthesizes this ID only while the project has no deliveries.
            # Never redirect a stale or unrelated ID to an existing delivery.
            if deliverable is None and (
                deliverable_id != f"deadline-{slug}"
                or conn.execute("SELECT 1 FROM r5_deliverables WHERE project_slug=? LIMIT 1", (slug,)).fetchone()
            ):
                raise KeyError(deliverable_id)
        else:
            deliverable = conn.execute(
                "SELECT * FROM r5_deliverables WHERE project_slug=? ORDER BY sort_order, id LIMIT 1", (slug,),
            ).fetchone()
        changed: Dict[str, Any] = {}
        project_updates: Dict[str, Any] = {}
        content_updates: Dict[str, Any] = {}
        if "name" in fields and str(fields["name"]).strip():
            new_name = str(fields["name"]).strip()[:200]
            if new_name != project["name"]:
                project_updates["name"] = new_name
                self._log_change(conn, slug, "project", slug, "name", project["name"], new_name, source, actor, request_id)
                changed["name"] = new_name
        if "owner" in fields:
            new_owner = str(fields["owner"] or "").strip()[:120]
            if new_owner != (content["owner"] or ""):
                content_updates["owner"] = new_owner
                self._log_change(conn, slug, "content", slug, "owner", content["owner"], new_owner, source, actor, request_id)
                changed["owner"] = new_owner
        if "tagline" in fields:
            new_tag = str(fields["tagline"] or "").strip()[:200]
            if new_tag != (content["tagline"] or ""):
                content_updates["tagline"] = new_tag
                changed["tagline"] = new_tag
        if "overview_md" in fields:
            new_overview = str(fields["overview_md"] or "")[:20000]
            if new_overview != (content["overview_md"] or ""):
                content_updates["overview_md"] = new_overview
                content_updates["overview_updated_at"] = now
                content_updates["overview_revision"] = int(content["overview_revision"] or 0) + 1
                self._log_change(conn, slug, "content", slug, "overview_md", content["overview_md"], new_overview, source, actor, request_id)
                changed["overview_md"] = True
        if "brief_md" in fields:
            new_brief = str(fields["brief_md"] or "")[:20000]
            if new_brief != (content["brief_md"] or ""):
                content_updates["brief_md"] = new_brief
                content_updates["brief_updated_at"] = now
                content_updates["brief_revision"] = int(content["brief_revision"] or 0) + 1
                content_updates["brief_as_of"] = now
                self._log_change(conn, slug, "content", slug, "brief_md", content["brief_md"], new_brief, source, actor, request_id)
                changed["brief_md"] = True
        if "stage_title" in fields:
            new_stage = str(fields["stage_title"] or "").strip()[:200]
            if new_stage != (content["stage_title"] or ""):
                content_updates["stage_title"] = new_stage
                changed["stage_title"] = new_stage
        if "stage_detail" in fields:
            new_detail = str(fields["stage_detail"] or "").strip()[:1000]
            if new_detail != (content["stage_detail"] or ""):
                content_updates["stage_detail"] = new_detail
                changed["stage_detail"] = new_detail
        if any(key in fields for key in ("due_review", "due_delivery")):
            previous = deliverable if deliverable is not None else {
                "due_review": "", "due_delivery": project["deadline"] or "",
            }
            item_id = deliverable["id"] if deliverable is not None else f"{slug}-d1"
            updates: Dict[str, Any] = {}
            for key in ("due_review", "due_delivery"):
                if key not in fields:
                    continue
                value = self._valid_due(fields[key])
                if value != (previous[key] or ""):
                    updates[key] = value
                    self._log_change(conn, slug, "deliverable", item_id, key, previous[key], value, source, actor, request_id)
                    changed[key] = value or None
            if deliverable is None:
                conn.execute(
                    "INSERT INTO r5_deliverables (id, project_slug, title, owner, summary, due_review, due_delivery, status, current_step, sort_order, created_at, updated_at, revision) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
                    (item_id, slug, str(fields.get("deliverable_title") or project["name"]), content["owner"], "",
                     updates.get("due_review", ""), updates.get("due_delivery", previous["due_delivery"]),
                     project["status"] or "进行", "推进中", 0, now, now),
                )
            elif updates:
                assignments = ",".join(k + "=?" for k in updates) + ", updated_at=?, revision=?"
                conn.execute(f"UPDATE r5_deliverables SET {assignments} WHERE id=?",
                             [*updates.values(), now, int(deliverable["revision"]) + 1, item_id])
            if "due_delivery" in updates:
                project_updates["deadline"] = _date_part(updates["due_delivery"])
        if project_updates:
            assignments = ",".join(k + "=?" for k in project_updates) + ", updated_at=?, revision=revision+1"
            conn.execute(f"UPDATE projects SET {assignments} WHERE slug=?", [*project_updates.values(), now, slug])
        if content_updates:
            content_updates["updated_at"] = now
            assignments = ",".join(k + "=?" for k in content_updates) + ", revision=revision+1"
            conn.execute(f"UPDATE r5_projects SET {assignments} WHERE project_slug=?", [*content_updates.values(), slug])
        return {"project_slug": slug, "changed": changed}

    def _apply_create_project(self, conn, fields: Dict[str, Any], actor: str, source: str,
                              request_id: str, template: str) -> Dict[str, Any]:
        name = str(fields.get("name") or "").strip()[:200]
        if not name:
            raise ValueError("请填写项目名称")
        duplicate = conn.execute("SELECT slug, name FROM projects WHERE lower(name)=lower(?)", (name,)).fetchone()
        if duplicate:
            raise RuntimeError("name_conflict:" + duplicate["slug"])
        base_slug = self._slug_for(name)
        slug = base_slug
        suffix = 2
        while conn.execute("SELECT 1 FROM projects WHERE slug=?", (slug,)).fetchone():
            slug = f"{base_slug}-{suffix}"
            suffix += 1
        owner = str(fields.get("owner") or "").strip()[:120]
        deliverable_title = str(fields.get("deliverable_title") or "").strip()[:200] or f"{name}首个交付"
        due_review = self._valid_due(fields.get("due_review"))
        due_delivery = self._valid_due(fields.get("due_delivery"))
        overview_md = str(fields.get("overview_md") or "")[:20000]
        brief_md = str(fields.get("brief_md") or "")[:20000]
        stage_title = str(fields.get("stage_title") or "待推进").strip()[:200]
        stage_detail = str(fields.get("stage_detail") or "").strip()[:1000]
        now = _now_iso()
        conn.execute(
            "INSERT INTO projects (slug, name, kind, path, status, domain, visibility, deadline, what, doing, next, note, "
            " parent, is_main, agent_claimable, detail_type, goal, brief, focus_json, blocks_json, issues_json, "
            " resources_json, progress_json, extra_json, updated_at, revision) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (slug, name, "code", "", "进行", str(fields.get("domain") or ""), "public",
             _date_part(due_delivery), deliverable_title, "", "", "", "", 0, 1, "delivery",
             overview_md, brief_md, "{}", "{}", "[]", "[]", "[]", "{}", now),
        )
        overview_updated = now if overview_md else ""
        brief_updated = now if brief_md else ""
        conn.execute(
            "INSERT INTO r5_projects (project_slug, owner, tagline, overview_md, overview_updated_at, overview_revision, "
            " brief_md, brief_as_of, brief_updated_at, brief_revision, stage_title, stage_detail, timezone, updated_at, revision) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (slug, owner, str(template or ""), overview_md, overview_updated, 1 if overview_md else 0,
             brief_md, now if brief_md else "", brief_updated, 1 if brief_md else 0,
             stage_title, stage_detail, "Asia/Shanghai", now),
        )
        deliverable_id = f"{slug}-d1"
        conn.execute(
            "INSERT INTO r5_deliverables (id, project_slug, title, owner, summary, due_review, due_delivery, status, current_step, sort_order, created_at, updated_at, revision) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (deliverable_id, slug, deliverable_title, owner, "", due_review, due_delivery, "进行", deliverable_title, 0, now, now),
        )
        self._log_change(conn, slug, "project", slug, "created", "", name, source, actor, request_id)
        for field, old, new in (("owner", "", owner), ("due_review", "", due_review),
                                ("due_delivery", "", due_delivery), ("overview_md", "", "已填写" if overview_md else ""),
                                ("brief_md", "", "已填写" if brief_md else "")):
            if new:
                self._log_change(conn, slug, "project", slug, field, old, new, source, actor, request_id)
        return {"project_slug": slug, "project_name": name, "deliverable_id": deliverable_id,
                "overview_revision": 1 if overview_md else 0, "brief_revision": 1 if brief_md else 0,
                "due_review": due_review, "due_delivery": due_delivery, "owner": owner}

    def confirm_proposal(self, proposal_id: str, principal, *, fields: Optional[Dict[str, Any]] = None,
                         expected_revision: Optional[int] = None, request_id: str = "") -> Dict[str, Any]:
        actor = self._actor_name(principal)
        actor_id = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if request_id:
                    receipt = self._receipt(conn, request_id, actor_id)
                    if receipt is not None:
                        conn.execute("ROLLBACK")
                        return receipt
                row = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (proposal_id,)).fetchone()
                if not row:
                    raise KeyError(proposal_id)
                if row["status"] == "confirmed" and request_id and row["confirm_request_id"] == request_id:
                    result = self._proposal_row(row).get("result") or {}
                    conn.execute("ROLLBACK")
                    return {"ok": True, "proposal_id": proposal_id, "result": result}
                if row["status"] != "draft":
                    raise RuntimeError("conflict")
                if expected_revision is not None and int(expected_revision) != int(row["revision"]):
                    raise RuntimeError("conflict")
                proposal = self._proposal_row(row)
                kind = proposal["kind"]
                slug = proposal.get("project_slug") or ""
                if principal is not None and principal.kind not in {"human", "service"}:
                    raise PermissionError("提案需要由人确认，Agent 不能代为确认")
                if kind == "create_project":
                    if not self.can(principal, "", "create_project"):
                        raise PermissionError("当前身份没有创建项目的权限")
                else:
                    if not slug:
                        raise ValueError("缺少目标项目")
                    if not self.can(principal, slug, "edit"):
                        raise PermissionError("没有编辑该项目的权限")
                merged = dict(proposal.get("fields") or {})
                if isinstance(fields, dict):
                    merged.update(fields)
                now = _now_iso()
                from .r8_covers import validate_proposal_cover, save_template
                cover = validate_proposal_cover(kind, merged)
                source = f"proposal:{proposal_id}"
                if kind == "create_project":
                    result = self._apply_create_project(conn, merged, actor, source, request_id, proposal.get("template") or "team")
                    if cover:
                        save_template(conn, result["project_slug"], cover)
                        result.update(cover=cover, revision=1)
                    if principal is not None and principal.kind == "human" and principal.principal_id != "human:workspace":
                        conn.execute(
                            "INSERT OR IGNORE INTO r5_members (project_slug, principal_id, display_name, role, created_at, updated_at, revision) "
                            "VALUES (?,?,?,?,?,?,1)",
                            (result["project_slug"], principal.principal_id, actor, "owner", now, now),
                        )
                else:
                    result = self._apply_update_fields(conn, slug, merged, actor, source, request_id)
                result["proposal_id"] = proposal_id
                conn.execute(
                    "UPDATE r5_proposals SET fields_json=?, status='confirmed', result_json=?, confirm_request_id=?, updated_at=?, revision=? WHERE id=?",
                    (json.dumps(merged, ensure_ascii=False), json.dumps(result, ensure_ascii=False), request_id or "",
                     now, int(row["revision"]) + 1, proposal_id),
                )
                if proposal.get("request_id"):
                    conn.execute(
                        "UPDATE r5_requests SET status='processed', result_json=?, updated_at=?, revision=revision+1 WHERE id=?",
                        (json.dumps(result, ensure_ascii=False), now, proposal["request_id"]),
                    )
                response = {"ok": True, "proposal_id": proposal_id, "result": result}
                if request_id:
                    self._store_receipt(conn, request_id, response, actor_id)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return response

    def apply_project_update(self, slug: str, fields: Dict[str, Any], principal, *,
                             request_id: str = "", source: str = "panel") -> Dict[str, Any]:
        actor = self._actor_name(principal)
        actor_id = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        allowed = {"due_review", "due_delivery", "owner", "name", "overview_md", "brief_md", "stage_title", "stage_detail", "deliverable_id"}
        clean = {k: v for k, v in (fields or {}).items() if k in allowed}
        if not clean:
            raise ValueError("没有可更新的字段")
        if not self.can(principal, slug, "edit"):
            raise PermissionError("没有编辑该项目的权限")
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if request_id:
                    receipt = self._receipt(conn, request_id, actor_id)
                    if receipt is not None:
                        conn.execute("ROLLBACK")
                        return receipt
                result = self._apply_update_fields(conn, slug, clean, actor, source, request_id)
                response = {"ok": True, "result": result}
                if request_id:
                    self._store_receipt(conn, request_id, response, actor_id)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return response

    def claim_request(self, request_id: str, principal) -> Dict[str, Any]:
        actor_id = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
                if not row:
                    raise KeyError(request_id)
                if not self.can_handle_request(principal, row):
                    raise PermissionError("当前身份不能领取该指令")
                if row["status"] == "claimed" and row["claimed_by"] == actor_id:
                    conn.execute("ROLLBACK")
                    return dict(row)
                if row["status"] != "pending":
                    raise RuntimeError("conflict")
                now = _now_iso()
                conn.execute(
                    "UPDATE r5_requests SET status='claimed', claimed_by=?, claimed_at=?, updated_at=?, revision=revision+1 WHERE id=?",
                    (actor_id, now, now, request_id),
                )
                fresh = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return dict(fresh)

    # ── evidence uploads ──────────────────────────────────────────────────

    @staticmethod
    def _validate_upload(mime: str, raw: bytes) -> None:
        if not raw:
            raise ValueError("上传文件为空")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("上传文件超过 2 MB 限制")
        if mime == "image/png":
            if not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) < 24:
                raise ValueError("PNG 文件内容无效")
            width = int.from_bytes(raw[16:20], "big")
            height = int.from_bytes(raw[20:24], "big")
            if not (32 <= width <= 4096 and 32 <= height <= 4096):
                raise ValueError("图片尺寸需在 32–4096 像素之间")
        elif mime == "image/jpeg":
            if not raw.startswith(b"\xff\xd8"):
                raise ValueError("JPEG 文件内容无效")
        elif mime == "image/webp":
            if not (raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"):
                raise ValueError("WebP 文件内容无效")
        elif mime == "image/svg+xml":
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("SVG 需为 UTF-8 文本") from exc
            lowered = text.lower()
            if "<svg" not in lowered:
                raise ValueError("SVG 内容无效")
            if re.search(r"<\s*script|\son[a-z]+\s*=|javascript:|<\s*foreignobject", lowered):
                raise ValueError("SVG 含不允许的脚本或嵌入内容")
            match = re.search(r"viewbox\s*=\s*[\"']\s*[-0-9.]+\s+[-0-9.]+\s+([0-9.]+)\s+([0-9.]+)", lowered)
            if not match:
                match_w = re.search(r"\swidth\s*=\s*[\"']\s*([0-9.]+)", lowered)
                match_h = re.search(r"\sheight\s*=\s*[\"']\s*([0-9.]+)", lowered)
                if match_w and match_h:
                    width, height = float(match_w.group(1)), float(match_h.group(1))
                else:
                    raise ValueError("SVG 需声明 viewBox 或宽高")
            else:
                width, height = float(match.group(1)), float(match.group(2))
            if not (32 <= width <= 4096 and 32 <= height <= 4096):
                raise ValueError("图片尺寸需在 32–4096 像素之间")
        else:
            raise ValueError("仅支持 PNG / JPEG / WebP / SVG 图片")

    def upload_evidence(self, slug: str, payload: Dict[str, Any], principal, *, request_id: str = "") -> Dict[str, Any]:
        if not self.can(principal, slug, "edit"):
            raise PermissionError("没有编辑该项目的权限")
        mime = str(payload.get("mime") or "").lower().split(";")[0]
        if mime not in UPLOAD_MIMES:
            raise ValueError("仅支持 PNG / JPEG / WebP / SVG 图片")
        encoded = str(payload.get("data_base64") or "")
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("上传文件编码无效") from exc
        self._validate_upload(mime, raw)
        label = str(payload.get("label") or "").strip()[:120]
        if not label:
            raise ValueError("请填写成果版本名称")
        kind = str(payload.get("kind") or "actual")
        if kind not in EVIDENCE_KINDS:
            raise ValueError("未知的成果版本类型")
        actor = self._actor_name(principal)
        actor_id = getattr(principal, "principal_id", "") if principal is not None else "service:open"
        evidence_id = "ev-" + uuid.uuid4().hex[:10]
        ext = UPLOAD_MIMES[mime]
        filename = f"{evidence_id}.{ext}"
        target = self.media_dir / filename
        digest = hashlib.sha256(raw).hexdigest()
        now = _now_iso()
        temp = target.with_suffix(target.suffix + ".tmp")
        try:
            temp.write_bytes(raw)
            temp.replace(target)
        except OSError as exc:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise ValueError("文件保存失败，旧成果版本保持不变") from exc
        try:
            with self.db._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if request_id:
                        receipt = self._receipt(conn, request_id, actor_id)
                        if receipt is not None:
                            conn.execute("ROLLBACK")
                            target.unlink(missing_ok=True)
                            return receipt
                    deliverable_id = str(payload.get("deliverable_id") or "")
                    if not deliverable_id:
                        row = conn.execute(
                            "SELECT id FROM r5_deliverables WHERE project_slug=? ORDER BY sort_order, id LIMIT 1", (slug,),
                        ).fetchone()
                        deliverable_id = row["id"] if row else ""
                    max_order = conn.execute(
                        "SELECT COALESCE(MAX(sort_order), -1) AS m FROM r5_evidence WHERE project_slug=?", (slug,),
                    ).fetchone()["m"]
                    date_value = str(payload.get("date") or _today_str())[:10]
                    status = str(payload.get("status") or ("待复核" if kind == "actual" else "已确认" if kind == "target" else "初稿"))
                    conn.execute(
                        "INSERT INTO r5_evidence (id, project_slug, deliverable_id, label, kind, version, image_path, "
                        " caption, note, date, status, acceptance, acceptance_note, accepted_at, sort_order, revision, "
                        " created_at, updated_at, file_hash, mime, size_bytes, uploaded_by) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?, '', '', '', ?,1,?,?,?,?,?,?)",
                        (evidence_id, slug, deliverable_id, label, kind, str(payload.get("version") or "")[:40],
                         filename, str(payload.get("caption") or "")[:240], str(payload.get("note") or "")[:4000],
                         date_value, status, int(max_order) + 1, now, now, digest, mime, len(raw), actor[:120]),
                    )
                    fresh = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (evidence_id,)).fetchone()
                    result = self._evidence_dict(fresh)
                    if request_id:
                        self._store_receipt(conn, request_id, result, actor_id)
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return result

    def media_owner(self, name: str) -> Optional[str]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT project_slug FROM r5_evidence WHERE image_path=? LIMIT 1", (name,)).fetchone()
        return row["project_slug"] if row else None

    # ── content and deliverables ──────────────────────────────────────────

    def content(self, slug: str) -> Optional[Dict[str, Any]]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_projects WHERE project_slug=?", (slug,)).fetchone()
        return self._content_row(row) if row else None

    def _content_row(self, row) -> Dict[str, Any]:
        item = dict(row)
        item["weekly_history"] = _json_load(item.pop("weekly_history_json", "[]"), [])
        item["milestones"] = _json_load(item.pop("milestones_json", "[]"), [])
        return item

    def save_content(self, slug: str, data: Dict[str, Any], *, expected_revision: Optional[int] = None,
                     request_id: str = "", actor: str = "", source: str = "panel") -> Dict[str, Any]:
        allowed = {key: value for key, value in (data or {}).items() if key in CONTENT_FIELDS}
        if not allowed:
            raise ValueError("没有可保存的内容字段")
        json_fields = {"weekly_history", "milestones"}
        for key in list(allowed):
            if key in json_fields:
                value = allowed.pop(key)
                allowed[key + "_json"] = json.dumps(value if isinstance(value, (list, dict)) else [], ensure_ascii=False)
            elif not isinstance(allowed[key], str):
                raise ValueError(f"字段 {key} 必须是字符串")
            else:
                allowed[key] = allowed[key][:20000]
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._receipt(conn, request_id)
                if receipt is not None:
                    conn.execute("ROLLBACK")
                    return receipt
                row = conn.execute("SELECT * FROM r5_projects WHERE project_slug=?", (slug,)).fetchone()
                current = int(row["revision"]) if row else 0
                if expected_revision is not None and expected_revision != current:
                    raise RuntimeError("conflict")
                if row is None:
                    cols = ["project_slug", *allowed.keys(), "updated_at", "revision"]
                    values = [slug, *allowed.values(), now, 1]
                    conn.execute(
                        "INSERT INTO r5_projects (" + ",".join(cols) + ") VALUES (" + ",".join("?" for _ in cols) + ")",
                        values,
                    )
                else:
                    updates = dict(allowed)
                    if {"overview_md", "overview_updated_at"} & set(updates):
                        updates.setdefault("overview_updated_at", now)
                        updates["overview_revision"] = int(row["overview_revision"]) + 1
                    if "brief_md" in updates:
                        updates.setdefault("brief_updated_at", now)
                        updates.setdefault("brief_as_of", now)
                        updates["brief_revision"] = int(row["brief_revision"]) + 1
                    cols = list(updates) + ["updated_at", "revision"]
                    vals = list(updates.values()) + [now, current + 1, slug, current]
                    conn.execute(
                        "UPDATE r5_projects SET " + ",".join(c + "=?" for c in cols) +
                        " WHERE project_slug=? AND revision=?",
                        vals,
                    )
                    for key in ("overview_md", "brief_md", "weekly_md", "owner", "stage_title", "stage_detail"):
                        if key in updates and str(row[key] or "") != str(updates[key] or ""):
                            self._log_change(conn, slug, "content", slug, key, row[key], updates[key], source, actor, request_id)
                fresh = conn.execute("SELECT * FROM r5_projects WHERE project_slug=?", (slug,)).fetchone()
                result = self._content_row(fresh)
                self._store_receipt(conn, request_id, result)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def deliverables(self, slug: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            if slug is None:
                rows = conn.execute("SELECT * FROM r5_deliverables ORDER BY project_slug, sort_order, id").fetchall()
            else:
                rows = conn.execute("SELECT * FROM r5_deliverables WHERE project_slug=? ORDER BY sort_order, id", (slug,)).fetchall()
        return [dict(row) for row in rows]

    def save_deliverable(self, data: Dict[str, Any], *, mode: str = "upsert") -> Dict[str, Any]:
        item_id = str(data.get("id") or "").strip()
        if not item_id:
            raise ValueError("缺少交付项 ID")
        slug = str(data.get("project_slug") or "").strip()
        if not slug:
            raise ValueError("缺少项目标识")
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_deliverables WHERE id=?", (item_id,)).fetchone()
                if row:
                    expected = data.get("expected_revision")
                    current = int(row["revision"])
                    if expected is not None and int(expected) != current:
                        raise RuntimeError("conflict")
                    allowed = {
                        k: data[k] for k in ("title", "owner", "summary", "due_review", "due_delivery",
                                             "status", "current_step", "sort_order", "project_slug")
                        if k in data and data[k] is not None
                    }
                    if "title" in allowed and not isinstance(allowed["title"], str):
                        raise ValueError("交付项标题无效")
                    for key in ("due_review", "due_delivery"):
                        if key in allowed and not isinstance(allowed[key], str):
                            raise ValueError("日期必须是字符串")
                    assignments = ",".join(f"{k}=?" for k in allowed)
                    extra_sql = "," if assignments else ""
                    conn.execute(
                        f"UPDATE r5_deliverables SET {assignments}{extra_sql}updated_at=?, revision=? WHERE id=?",
                        [*allowed.values(), now, current + 1, item_id],
                    )
                else:
                    conn.execute(
                        "INSERT INTO r5_deliverables (id, project_slug, title, owner, summary, due_review,"
                        " due_delivery, status, current_step, sort_order, created_at, updated_at, revision)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
                        (item_id, slug, str(data.get("title") or "未命名交付"), str(data.get("owner") or ""),
                         str(data.get("summary") or ""), str(data.get("due_review") or ""),
                         str(data.get("due_delivery") or ""), str(data.get("status") or ""),
                         str(data.get("current_step") or ""), int(data.get("sort_order") or 0), now, now),
                    )
                fresh = conn.execute("SELECT * FROM r5_deliverables WHERE id=?", (item_id,)).fetchone()
                result = dict(fresh)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    # ── evidence versions ────────────────────────────────────────────────

    def evidence(self, slug: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            if slug is None:
                rows = conn.execute("SELECT * FROM r5_evidence ORDER BY project_slug, sort_order, id").fetchall()
            else:
                rows = conn.execute("SELECT * FROM r5_evidence WHERE project_slug=? ORDER BY sort_order, id", (slug,)).fetchall()
        return [self._evidence_dict(row) for row in rows]

    def _evidence_dict(self, row) -> Dict[str, Any]:
        item = dict(row)
        path = item.get("image_path") or ""
        item["image_url"] = f"/api/v1/r5/media/{path}" if path else ""
        return item

    def save_evidence(self, data: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(data.get("id") or "").strip()
        if not item_id:
            raise ValueError("缺少成果版本 ID")
        slug = str(data.get("project_slug") or "").strip()
        if not slug:
            raise ValueError("缺少项目标识")
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                fields = ("project_slug", "deliverable_id", "label", "kind", "version", "image_path",
                          "caption", "note", "date", "status", "acceptance", "acceptance_note",
                          "accepted_at", "sort_order")
                if row:
                    expected = data.get("expected_revision")
                    current = int(row["revision"])
                    if expected is not None and int(expected) != current:
                        raise RuntimeError("conflict")
                    allowed = {k: data[k] for k in fields if k in data and data[k] is not None}
                    if "kind" in allowed and allowed["kind"] not in EVIDENCE_KINDS:
                        raise ValueError("未知的成果版本类型")
                    assignments = ",".join(f"{k}=?" for k in allowed)
                    extra_sql = "," if assignments else ""
                    conn.execute(
                        f"UPDATE r5_evidence SET {assignments}{extra_sql}updated_at=?, revision=? WHERE id=?",
                        [*allowed.values(), now, current + 1, item_id],
                    )
                else:
                    kind = str(data.get("kind") or "actual")
                    if kind not in EVIDENCE_KINDS:
                        raise ValueError("未知的成果版本类型")
                    conn.execute(
                        "INSERT INTO r5_evidence (id, project_slug, deliverable_id, label, kind, version,"
                        " image_path, caption, note, date, status, acceptance, acceptance_note, accepted_at,"
                        " sort_order, created_at, updated_at, revision) VALUES"
                        " (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                        (item_id, slug, str(data.get("deliverable_id") or ""), str(data.get("label") or item_id),
                         kind, str(data.get("version") or ""), str(data.get("image_path") or ""),
                         str(data.get("caption") or ""), str(data.get("note") or ""),
                         str(data.get("date") or ""), str(data.get("status") or "pending"),
                         str(data.get("acceptance") or ""), str(data.get("acceptance_note") or ""),
                         str(data.get("accepted_at") or ""), int(data.get("sort_order") or 0), now, now),
                    )
                fresh = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                result = self._evidence_dict(fresh)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def update_evidence(self, item_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        allowed_keys = {"note", "expected_revision"}
        if set(data) - allowed_keys:
            raise ValueError("仅可修改样机备注")
        if "note" in data and not isinstance(data["note"], str):
            raise ValueError("备注必须是文本")
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                if not row:
                    raise KeyError(item_id)
                expected = data.get("expected_revision")
                current = int(row["revision"])
                if expected is not None and int(expected) != current:
                    raise RuntimeError("conflict")
                conn.execute("UPDATE r5_evidence SET note=?, updated_at=?, revision=? WHERE id=?",
                             (str(data.get("note") or "")[:4000], _now_iso(), current + 1, item_id))
                fresh = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                result = self._evidence_dict(fresh)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def accept_evidence(self, item_id: str, decision: str, note: str, reviewer: str) -> Dict[str, Any]:
        if decision not in {"accepted", "revise"}:
            raise ValueError("验收结论必须是满意或继续调整")
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                if not row:
                    raise KeyError(item_id)
                now = _now_iso()
                current = int(row["revision"])
                conn.execute(
                    "UPDATE r5_evidence SET acceptance=?, acceptance_note=?, accepted_at=?,"
                    " status=?, updated_at=?, revision=? WHERE id=?",
                    (decision, (note or "")[:4000], now,
                     "已验收" if decision == "accepted" else "继续调整", now, current + 1, item_id),
                )
                fresh = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
                result = self._evidence_dict(fresh)
                result["reviewed_by"] = reviewer
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    # ── documents, versions, review, annotations ─────────────────────────

    def documents(self, slug: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            if slug is None:
                rows = conn.execute("SELECT * FROM r5_documents ORDER BY updated_at DESC, id").fetchall()
            else:
                rows = conn.execute("SELECT * FROM r5_documents WHERE project_slug=? ORDER BY updated_at DESC, id", (slug,)).fetchall()
        return [dict(row) for row in rows]

    def document_row(self, doc_id: str) -> Optional[Dict[str, Any]]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def versions(self, doc_id: str) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM r5_document_versions WHERE doc_id=? ORDER BY version", (doc_id,)
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["blocks"] = _json_load(item.pop("blocks_json", "[]"), [])
            item["responses"] = _json_load(item.pop("responses_json", "[]"), [])
            out.append(item)
        return out

    def review(self, doc_id: str) -> Dict[str, Any]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_reviews WHERE doc_id=?", (doc_id,)).fetchone()
        return dict(row) if row else {"doc_id": doc_id, "version": 1, "status": "pending", "note": "", "reviewer": "", "updated_at": "", "revision": 0}

    def annotations(self, doc_id: str, version: Optional[int] = None) -> List[Dict[str, Any]]:
        with self.db._connect() as conn:
            if version is None:
                rows = conn.execute(
                    "SELECT * FROM r5_doc_annotations WHERE doc_id=? AND status='active' ORDER BY version, created_at, id",
                    (doc_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM r5_doc_annotations WHERE doc_id=? AND version=? AND status='active' ORDER BY created_at, id",
                    (doc_id, version),
                ).fetchall()
        return [dict(row) for row in rows]

    def save_document(self, data: Dict[str, Any], *, blocks: Optional[List[Dict[str, Any]]] = None,
                      version_summary: str = "", author: str = "") -> Dict[str, Any]:
        doc_id = str(data.get("id") or "").strip()
        if not doc_id:
            raise ValueError("缺少文稿 ID")
        slug = str(data.get("project_slug") or "").strip()
        if not slug:
            raise ValueError("缺少项目标识")
        now = _now_iso()
        version_data = self._normalize_blocks(blocks) if blocks is not None else None
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
                if row:
                    expected = data.get("expected_revision")
                    current = int(row["revision"])
                    if expected is not None and int(expected) != current:
                        raise RuntimeError("conflict")
                    allowed = {k: data[k] for k in ("title", "kind", "summary", "status", "review_due", "project_slug")
                               if k in data and data[k] is not None}
                    assignments = ",".join(f"{k}=?" for k in allowed)
                    extra_sql = "," if assignments else ""
                    conn.execute(
                        f"UPDATE r5_documents SET {assignments}{extra_sql}updated_at=?, revision=? WHERE id=?",
                        [*allowed.values(), now, current + 1, doc_id],
                    )
                else:
                    kind = str(data.get("kind") or "proposal")
                    if kind not in DOC_KINDS:
                        kind = "proposal"
                    conn.execute(
                        "INSERT INTO r5_documents (id, project_slug, title, kind, summary, status,"
                        " current_version, review_due, created_at, updated_at, revision)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                        (doc_id, slug, str(data.get("title") or doc_id), kind,
                         str(data.get("summary") or ""), str(data.get("status") or "in_review"),
                         0, str(data.get("review_due") or ""), now, now),
                    )
                if version_data is not None:
                    conn.execute(
                        "INSERT INTO r5_document_versions (doc_id, version, summary, blocks_json, author, created_at, return_reason, responses_json)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (doc_id, 1, str(data.get("summary") or version_summary),
                         json.dumps(version_data, ensure_ascii=False), author, now, "", "[]"),
                    )
                    conn.execute("UPDATE r5_documents SET current_version=1, status=? WHERE id=?",
                                 (str(data.get("status") or "in_review"), doc_id))
                    conn.execute(
                        "INSERT OR REPLACE INTO r5_reviews (doc_id, version, status, note, reviewer, updated_at, revision)"
                        " VALUES (?,1,'pending','','',?,1)",
                        (doc_id, now),
                    )
                fresh = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
                result = dict(fresh)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def _normalize_blocks(self, blocks: Any) -> List[Dict[str, Any]]:
        if not isinstance(blocks, list):
            raise ValueError("正文段落格式无效")
        cleaned: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for idx, block in enumerate(blocks):
            if not isinstance(block, dict):
                raise ValueError("正文段落格式无效")
            text = block.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            block_id = str(block.get("id") or f"b{idx + 1}")
            if block_id in seen:
                block_id = f"{block_id}-{idx + 1}"
            seen.add(block_id)
            kind = str(block.get("kind") or "paragraph")
            if kind not in {"heading", "paragraph", "quote"}:
                kind = "paragraph"
            cleaned.append({"id": block_id, "kind": kind, "text": text[:20000]})
        if not cleaned:
            raise ValueError("正文至少保留一个段落")
        return cleaned

    def create_version(self, doc_id: str, *, base_version: int, blocks: List[Dict[str, Any]],
                       summary: str = "", responses: Optional[List[Any]] = None,
                       author: str = "", request_id: str = "", principal_id: str = "") -> Dict[str, Any]:
        cleaned = self._normalize_blocks(blocks)
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._receipt(conn, request_id, principal_id)
                if receipt is not None:
                    conn.execute("ROLLBACK")
                    return receipt
                row = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
                if not row:
                    raise KeyError(doc_id)
                current = int(row["current_version"])
                if int(base_version) != current:
                    raise RuntimeError("conflict")
                next_version = current + 1
                conn.execute(
                    "INSERT INTO r5_document_versions (doc_id, version, summary, blocks_json, author, created_at, return_reason, responses_json)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (doc_id, next_version, (summary or "")[:2000], json.dumps(cleaned, ensure_ascii=False),
                     author, now, "", json.dumps(responses or [], ensure_ascii=False)),
                )
                conn.execute(
                    "UPDATE r5_documents SET current_version=?, status='in_review', summary=?, updated_at=?, revision=? WHERE id=?",
                    (next_version, (summary or row["summary"] or "")[:4000], now, int(row["revision"]) + 1, doc_id),
                )
                conn.execute(
                    "INSERT INTO r5_reviews (doc_id, version, status, note, reviewer, updated_at, revision)"
                    " VALUES (?,?,'pending','','',?,1)"
                    " ON CONFLICT(doc_id) DO UPDATE SET version=excluded.version, status='pending', note='',"
                    " reviewer='', updated_at=excluded.updated_at, revision=r5_reviews.revision+1",
                    (doc_id, next_version, now),
                )
                result = {"doc_id": doc_id, "version": next_version}
                self._store_receipt(conn, request_id, result, principal_id)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def set_review(self, doc_id: str, action: str, note: str, reviewer: str,
                   request_id: str = "", principal_id: str = "",
                   expected_version: Optional[int] = None) -> Dict[str, Any]:
        if action not in REVIEW_ACTIONS:
            raise ValueError("未知的审阅动作")
        if not self.get_scene().get("review_enabled", True):
            raise ValueError("当前场景未启用送审")
        note = (note or "").strip()
        if action == "return" and not note:
            raise ValueError("退回修订时请写明原因")
        now = _now_iso()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._receipt(conn, request_id, principal_id)
                if receipt is not None:
                    conn.execute("ROLLBACK")
                    return receipt
                doc = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
                if not doc:
                    raise KeyError(doc_id)
                current = int(doc["current_version"])
                if expected_version is not None and int(expected_version) != current:
                    raise RuntimeError("conflict")
                status = "approved" if action == "approve" else "returned" if action == "return" else "pending"
                doc_status = {"approved": "approved", "returned": "returned", "pending": "in_review"}[status]
                review = conn.execute("SELECT * FROM r5_reviews WHERE doc_id=?", (doc_id,)).fetchone()
                review_revision = (int(review["revision"]) if review else 0) + 1
                conn.execute(
                    "INSERT INTO r5_reviews (doc_id, version, status, note, reviewer, updated_at, revision)"
                    " VALUES (?,?,?,?,?,?,?)"
                    " ON CONFLICT(doc_id) DO UPDATE SET version=excluded.version, status=excluded.status,"
                    " note=excluded.note, reviewer=excluded.reviewer, updated_at=excluded.updated_at,"
                    " revision=excluded.revision",
                    (doc_id, current, status, note[:4000], reviewer, now, review_revision),
                )
                conn.execute(
                    "UPDATE r5_documents SET status=?, updated_at=?, revision=? WHERE id=?",
                    (doc_status, now, int(doc["revision"]) + 1, doc_id),
                )
                if action == "return":
                    conn.execute(
                        "UPDATE r5_document_versions SET return_reason=? WHERE doc_id=? AND version=?",
                        (note[:4000], doc_id, current),
                    )
                result = {"ok": True, "action": action, "status": status, "version": current, "review_revision": review_revision}
                self._store_receipt(conn, request_id, result, principal_id)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def add_annotation(self, doc_id: str, payload: Dict[str, Any], *, author_id: str,
                       author_label: str, request_id: str = "") -> Dict[str, Any]:
        comment = str(payload.get("comment") or "").strip()
        if not comment:
            raise ValueError("请填写批注内容")
        if len(comment) > 4000:
            raise ValueError("批注内容过长")
        intent = str(payload.get("intent") or "comment")
        if intent not in INTENTS:
            raise ValueError("未知的批注意图")
        paragraph_id = str(payload.get("paragraph_id") or "")
        quote = str(payload.get("quote") or "")
        visibility = str(payload.get("visibility") or "project")
        if visibility not in {"project", "private"}:
            raise ValueError("未知的批注可见范围")
        if not paragraph_id or not quote.strip():
            raise ValueError("请先选中要批注的原句")
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._receipt(conn, request_id, author_id)
                if receipt is not None:
                    conn.execute("ROLLBACK")
                    return receipt
                doc = conn.execute("SELECT * FROM r5_documents WHERE id=?", (doc_id,)).fetchone()
                if not doc:
                    raise KeyError(doc_id)
                version = int(payload.get("version") or doc["current_version"])
                vrow = conn.execute(
                    "SELECT blocks_json FROM r5_document_versions WHERE doc_id=? AND version=?",
                    (doc_id, version),
                ).fetchone()
                if not vrow:
                    raise ValueError("文稿版本不存在")
                blocks = _json_load(vrow["blocks_json"], [])
                paragraphs = [b for b in blocks if b.get("kind", "paragraph") != "heading"]
                target = next((b for b in paragraphs if str(b.get("id")) == paragraph_id), None)
                if target is None:
                    raise ValueError("选中的段落已不存在，请重新选择")
                text = str(target.get("text") or "")
                if quote not in text:
                    raise ValueError("选中的原句与当前文稿不一致，请重新选择")
                if text.count(quote) != 1:
                    raise ValueError("原句在段落中不唯一，无法定位")
                found = _utf16_find(text, quote)
                assert found is not None
                start = payload.get("start_offset")
                end = payload.get("end_offset")
                if isinstance(start, int) and isinstance(end, int) and 0 <= start < end:
                    if _utf16_slice(text, start, end) != quote:
                        start, end = found
                else:
                    start, end = found
                now = _now_iso()
                ann_id = "ann-" + uuid.uuid4().hex[:10]
                conn.execute(
                    "INSERT INTO r5_doc_annotations (id, doc_id, version, paragraph_id, quote, start_offset,"
                    " end_offset, comment, intent, author_id, author_label, visibility, status, created_at, updated_at, revision)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,1)",
                    (ann_id, doc_id, version, paragraph_id, quote, start, end, comment, intent,
                     author_id, author_label, visibility, now, now),
                )
                fresh = conn.execute("SELECT * FROM r5_doc_annotations WHERE id=?", (ann_id,)).fetchone()
                result = dict(fresh)
                self._store_receipt(conn, request_id, result, author_id)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return result

    def delete_annotation(self, doc_id: str, ann_id: str) -> bool:
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM r5_doc_annotations WHERE id=? AND doc_id=? AND status='active'",
                    (ann_id, doc_id),
                ).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    "UPDATE r5_doc_annotations SET status='withdrawn', updated_at=?, revision=? WHERE id=?",
                    (_now_iso(), int(row["revision"]) + 1, ann_id),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return True

    # ── pending human requests (for the AI entry bar) ────────────────────

    def requests(self, slug: Optional[str] = None, include_done: bool = False,
                 principal=None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM r5_requests"
        clauses: List[str] = []
        params: List[Any] = []
        if not include_done:
            clauses.append("status IN ('pending','claimed','proposed')")
        if slug is not None:
            clauses.append("project_slug=?")
            params.append(slug)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC"
        with self.db._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["result"] = _json_load(item.get("result_json"), {})
            if principal is not None:
                pslug = item.get("project_slug") or ""
                if pslug:
                    proj = self.db.get_project(pslug)
                    if not proj or not self.can(principal, pslug, "read", proj):
                        continue
                else:
                    kind = getattr(principal, "kind", "")
                    if kind == "agent":
                        grants = getattr(principal, "resource_grants", frozenset())
                        if "write" not in getattr(principal, "permissions", frozenset()):
                            continue
                        if not ({"*", "projects", "r5:requests"} & set(grants)):
                            continue
                    elif kind == "human" and "read" not in getattr(principal, "permissions", frozenset()):
                        continue
            out.append(item)
        return out

    def create_request(self, payload: Dict[str, Any], *, author: str, author_id: str = "") -> Dict[str, Any]:
        message = str(payload.get("message") or "").strip()
        if not message:
            raise ValueError("请写下要交给助手处理的指令")
        if len(message) > 2000:
            raise ValueError("指令过长")
        kind = str(payload.get("kind") or "create_panel")
        if kind not in {"create_panel", "project_command"}:
            raise ValueError("未知的指令类型")
        slug = str(payload.get("project_slug") or "")
        now = _now_iso()
        item_id = "req-" + uuid.uuid4().hex[:10]
        with self.db._connect() as conn:
            conn.execute(
                "INSERT INTO r5_requests (id, project_slug, kind, message, status, author, author_id, created_at, updated_at, revision)"
                " VALUES (?,?,?,?,'pending',?,?,?,?,1)",
                (item_id, slug, kind, message, author, author_id, now, now),
            )
            row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (item_id,)).fetchone()
        return dict(row)

    def withdraw_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    return None
                if row["status"] not in {"pending", "claimed", "proposed"}:
                    conn.execute("ROLLBACK")
                    raise RuntimeError("conflict")
                if row["proposal_id"]:
                    prop = conn.execute("SELECT * FROM r5_proposals WHERE id=?", (row["proposal_id"],)).fetchone()
                    if prop and prop["status"] == "confirmed":
                        conn.execute("ROLLBACK")
                        raise RuntimeError("conflict")
                    if prop and prop["status"] == "draft":
                        conn.execute("UPDATE r5_proposals SET status='cancelled', updated_at=? WHERE id=?", (_now_iso(), prop["id"]))
                conn.execute(
                    "UPDATE r5_requests SET status='withdrawn', proposal_id='', updated_at=?, revision=? WHERE id=?",
                    (_now_iso(), int(row["revision"]) + 1, request_id),
                )
                fresh = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return dict(fresh)

    # ── receipts & media ─────────────────────────────────────────────────

    def _receipt(self, conn, request_id: str, principal_id: str = "") -> Optional[Dict[str, Any]]:
        if not request_id:
            return None
        row = conn.execute(
            "SELECT result_json FROM r5_receipts WHERE principal_id=? AND request_id=?",
            (principal_id or "", request_id),
        ).fetchone()
        return _json_load(row["result_json"], None) if row else None

    def _store_receipt(self, conn, request_id: str, result: Any, principal_id: str = "") -> None:
        if not request_id:
            return
        conn.execute(
            "INSERT OR REPLACE INTO r5_receipts (principal_id, request_id, result_json, created_at) VALUES (?,?,?,?)",
            (principal_id or "", request_id, json.dumps(result, ensure_ascii=False), _now_iso()),
        )

    def media_file(self, name: str) -> Optional[Path]:
        if not MEDIA_NAME.match(name or ""):
            return None
        candidate = (self.media_dir / name).resolve()
        try:
            candidate.relative_to(self.media_dir.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    # ── payload builders used by the HTTP API ────────────────────────────

    def _visible_annotations(self, annotations: List[Dict[str, Any]], principal, slug: str = "") -> List[Dict[str, Any]]:
        if principal is None:
            return annotations
        kind = getattr(principal, "kind", "")
        permissions = getattr(principal, "permissions", frozenset())
        grants = getattr(principal, "resource_grants", frozenset())
        if kind == "service" or (kind == "human" and "admin" in permissions and "*" in grants):
            return annotations
        role = self.role_for(principal, slug) if slug else None
        author_id = getattr(principal, "principal_id", "")
        out = []
        for ann in annotations:
            if (ann.get("visibility") or "project") != "private":
                out.append(ann)
            elif ann.get("author_id") == author_id or role == "owner":
                out.append(ann)
        return out

    def _evidence_for(self, slug: str) -> List[Dict[str, Any]]:
        return self.evidence(slug)

    def _documents_for(self, slug: str, principal=None) -> List[Dict[str, Any]]:
        docs = self.documents(slug)
        out: List[Dict[str, Any]] = []
        for doc in docs:
            versions = self.versions(doc["id"])
            current_version = int(doc["current_version"])
            current = next((v for v in versions if int(v["version"]) == current_version), None)
            blocks = (current or {}).get("blocks") or []
            paragraphs = [b for b in blocks if b.get("kind", "paragraph") != "heading"]
            active_annotations = self._visible_annotations(
                self.annotations(doc["id"], current_version), principal, slug,
            )
            review = self.review(doc["id"])
            text_length = sum(len(str(b.get("text") or "")) for b in paragraphs)
            summary = {
                "id": doc["id"],
                "project_slug": slug,
                "title": doc["title"],
                "kind": doc["kind"],
                "version": current_version,
                "version_label": f"第 {current_version} 稿",
                "status": doc["status"],
                "review_status": review.get("status", "pending"),
                "summary": doc["summary"],
                "annotation_count": len(active_annotations),
                "paragraph_count": len(paragraphs),
                "word_count": text_length,
                "review_due": doc["review_due"],
                "updated_at": doc["updated_at"],
                "reviewer": review.get("reviewer", ""),
                "review_note": review.get("note", ""),
            }
            out.append(summary)
        return out

    def _format_due(self, value: str) -> str:
        return value or ""

    def _project_cards(self, projects: List[Dict[str, Any]], principal=None) -> List[Dict[str, Any]]:
        cards: List[Dict[str, Any]] = []
        for proj in projects:
            if not isinstance(proj, dict) or not proj.get("slug"):
                continue
            if (proj.get("extra") or {}).get("archived"):
                continue
            slug = proj["slug"]
            if principal is not None and not self.can(principal, slug, "read", proj):
                continue
            content = self.content(slug) or {}
            deliverables = self.deliverables(slug)
            evidence = self.evidence(slug)
            docs = self._documents_for(slug, principal)
            doc = next((d for d in docs if d["review_status"] == "pending" and d["status"] != "approved"), None) or (docs[0] if docs else None)
            deliverable = deliverables[0] if deliverables else None
            due_delivery = (deliverable or {}).get("due_delivery") or proj.get("deadline") or ""
            due_review = (deliverable or {}).get("due_review") or (doc or {}).get("review_due") or ""
            image = next((e for e in evidence if e.get("image_url") and e.get("kind") == "actual"), None) or next((e for e in evidence if e.get("image_url")), None)
            badge = ""
            if doc:
                status_label = "待审阅" if doc["review_status"] == "pending" else "已退回" if doc["review_status"] == "returned" else "方向已同意"
                badge = f"{doc['version_label']}{status_label}"
                if doc["annotation_count"]:
                    badge += f" · {doc['annotation_count']} 条批注"
            elif deliverable:
                badge = deliverable.get("status") or deliverable.get("current_step") or ""
            brief_md = content.get("brief_md") or ""
            legacy_brief = False
            if not brief_md:
                brief_md = proj.get("brief") or proj.get("what") or proj.get("goal") or ""
                legacy_brief = True
            overview_md = content.get("overview_md") or proj.get("goal") or ""
            tagline = content.get("tagline") or proj.get("domain") or ""
            cards.append({
                "slug": slug,
                "name": proj.get("name") or slug,
                "status": proj.get("status") or "",
                "domain": proj.get("domain") or "",
                "tagline": tagline,
                "what": proj.get("what") or "",
                "owner": content.get("owner") or "",
                "brief": brief_md,
                "brief_short": _plain_first_paragraph(brief_md),
                "brief_as_of": content.get("brief_as_of") or proj.get("updated_at") or "",
                "brief_legacy": legacy_brief,
                "overview": overview_md,
                "due_delivery": due_delivery,
                "due_review": due_review,
                "deliverable_title": (deliverable or {}).get("title") or "",
                "current_step": (deliverable or {}).get("current_step") or proj.get("next") or "",
                "badge": badge,
                "image_url": (image or {}).get("image_url") or "",
                "doc": doc,
                "has_r5": bool(content or deliverables or evidence or docs),
                "is_main": bool(proj.get("is_main")),
                "updated_at": proj.get("updated_at") or "",
            })
        return cards

    def _can_panel_request(self, principal) -> bool:
        if principal is None or getattr(principal, "kind", "") == "service":
            return True
        permissions = getattr(principal, "permissions", frozenset())
        return "write" in permissions

    def _visible_requests(self, principal=None, slug: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self.requests(slug=slug, principal=principal)
        return rows

    def home_payload(self, principal=None) -> Dict[str, Any]:
        projects = self.db.list_projects()
        cards = self._project_cards(projects, principal)
        scene = self.get_scene()
        if not cards:
            return {"today": _today_str(), "timezone": "Asia/Shanghai", "headline": "", "as_of": "",
                    "featured": None, "projects": [], "timeline": None, "featured_doc": None,
                    "requests": self._visible_requests(principal), "proposals": self.project_proposals(principal),
                    "scene": scene, "can_write": self._can_panel_request(principal),
                    "can_manage_site": self.can(principal, "", "create_project")}
        cards.sort(key=lambda c: (
            0 if c["doc"] and c["doc"]["review_status"] == "pending" else 1,
            0 if c["has_r5"] else 1,
            0 if c["is_main"] else 1,
            0 if "进行" in (c["status"] or "") else 1,
            c["name"],
        ))
        featured = cards[0]
        others = sorted(cards[1:4], key=lambda c: (_date_part(c.get("due_delivery")) or "9999-99-99", c["name"]))
        timeline_order = {card["slug"]: index for index, card in enumerate([featured, *others])}
        all_projects = [
            {
                "slug": c["slug"], "name": c["name"], "status": c["status"],
                "domain": c["domain"], "owner": c["owner"],
                "brief_short": c.get("brief_short") or c.get("what") or "",
                "current_step": c.get("current_step") or "",
                "due_delivery": c.get("due_delivery") or "",
                "image_url": c.get("image_url") or "",
                "is_main": bool(c.get("is_main")),
                "doc_review_pending": bool(c.get("doc") and c["doc"].get("review_status") == "pending"),
            }
            for c in cards
        ]
        visible_slug_set = {c["slug"] for c in cards}
        decisions_open: List[Dict[str, Any]] = []
        try:
            for dec in (self.db.list_decisions(status="open") or []):
                if dec.get("project_slug") in visible_slug_set:
                    decisions_open.append({
                        "id": dec.get("id"), "project_slug": dec.get("project_slug"),
                        "project_label": dec.get("project_label") or dec.get("project_slug"),
                        "question": dec.get("question") or "",
                        "blocking": bool(dec.get("blocking")),
                        "evidence": (dec.get("evidence") or "")[:160],
                        "options": dec.get("options") or [],
                    })
            decisions_open.sort(key=lambda d: (0 if d["blocking"] else 1, d.get("id") or ""))
        except Exception:
            decisions_open = []
        recent_events: List[Dict[str, Any]] = []
        try:
            tl = self.db.get_timeline(days=14)
            items = tl.get("items") if isinstance(tl, dict) else []
            for ev in (items or []):
                ev_slug = ev.get("slug") or ""
                if not ev_slug or ev_slug in visible_slug_set:
                    recent_events.append({
                        "slug": ev_slug,
                        "kind": ev.get("kind") or "",
                        "actor": ev.get("actor_label") or ev.get("actor") or "",
                        "summary": ev.get("summary") or "",
                        "created_at": ev.get("created_at") or "",
                    })
                if len(recent_events) >= 10:
                    break
        except Exception:
            recent_events = []
        ideas_recent: List[Dict[str, Any]] = []
        try:
            for idea in (self.db.list_ideas() or []):
                if idea.get("shelved"):
                    continue
                ideas_recent.append({
                    "slug": idea.get("slug") or "",
                    "title": idea.get("title") or "",
                    "stage": idea.get("stage") or "",
                    "summary": (idea.get("summary") or "")[:120],
                    "project_slug": idea.get("project_slug") or "",
                    "updated_at": idea.get("updated_at") or "",
                })
                if len(ideas_recent) >= 3:
                    break
        except Exception:
            ideas_recent = []
        tz_name = "Asia/Shanghai"
        today = _today_str(tz_name)
        window_end = _add_days(today, 6)
        window_start = _add_days(today, -1)
        deliverables = self.deliverables()
        rows: List[Dict[str, Any]] = []
        unscheduled: List[Dict[str, Any]] = []
        projects_by_slug = {c["slug"]: c for c in cards}
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for item in deliverables:
            slug = item["project_slug"]
            if slug not in projects_by_slug:
                continue
            review_date = _date_part(item.get("due_review"))
            delivery_date = _date_part(item.get("due_delivery"))
            start = review_date or delivery_date
            end = delivery_date or review_date
            if not start or not end:
                unscheduled.append({"project_slug": slug, "project_name": projects_by_slug[slug]["name"],
                                    "id": item["id"], "title": item["title"]})
                continue
            if end < window_start or start > window_end:
                continue
            tone = "overdue" if end < today else "today" if start <= today <= end else "future"
            bar = {
                "id": item["id"],
                "title": item.get("current_step") or item["title"],
                "start_date": max(start, window_start),
                "end_date": min(end, window_end),
                "due_delivery": item.get("due_delivery") or "",
                "due_review": item.get("due_review") or "",
                "tone": tone,
                "status": item.get("status") or "",
                "overdue": end < today,
            }
            grouped.setdefault(slug, []).append(bar)
        for slug, bars in grouped.items():
            card = projects_by_slug[slug]
            rows.append({"project_slug": slug, "project_name": card["name"],
                         "owner": card["owner"], "bars": sorted(bars, key=lambda b: b["start_date"])})
        # Fall back to project deadlines for legacy workspaces with no R5 deliverables.
        if not rows and not deliverables:
            for card in cards:
                due = _date_part(card.get("due_delivery"))
                if not due or due > window_end:
                    continue
                tone = "overdue" if due < today else "today" if due == today else "future"
                rows.append({"project_slug": card["slug"], "project_name": card["name"], "owner": card["owner"],
                             "bars": [{"id": f"deadline-{card['slug']}", "title": card["current_step"] or "交付",
                                       "start_date": max(due, window_start), "end_date": min(due, window_end),
                                       "due_delivery": due, "due_review": card.get("due_review") or "",
                                       "tone": tone, "status": card["status"], "overdue": due < today}]})
        rows.sort(key=lambda row: timeline_order.get(row["project_slug"], 999))
        headline = featured.get("brief_short") or featured.get("what") or ""
        return {
            "today": today,
            "timezone": tz_name,
            "headline": headline,
            "as_of": featured.get("brief_as_of") or "",
            "featured": featured,
            "projects": others,
            "all_projects": all_projects,
            "total_projects": len(all_projects),
            "decisions_open": decisions_open[:8],
            "recent_events": recent_events,
            "ideas_recent": ideas_recent,
            "timeline": {"start_date": window_start, "end_date": window_end, "today": today,
                         "rows": rows, "unscheduled": unscheduled},
            "featured_doc": featured.get("doc"),
            "requests": self._visible_requests(principal),
            "proposals": self.project_proposals(principal),
            "scene": scene,
            "can_write": self._can_panel_request(principal),
            "can_manage_site": self.can(principal, "", "create_project"),
        }

    def project_payload(self, slug: str, principal=None) -> Dict[str, Any]:
        project = self.db.get_project(slug)
        if not project:
            raise KeyError(slug)
        role = self.role_for(principal, slug, project)
        if role is None:
            raise PermissionError("没有查看该项目的权限")
        content = self.content(slug) or {}
        deliverables = self.deliverables(slug)
        evidence = self.evidence(slug)
        docs = self._documents_for(slug, principal)
        legacy_overview = False
        overview_md = content.get("overview_md") or ""
        if not overview_md:
            overview_md = project.get("goal") or project.get("what") or project.get("brief") or ""
            legacy_overview = True
        brief_md = content.get("brief_md") or ""
        legacy_brief = False
        if not brief_md:
            brief_md = project.get("brief") or project.get("what") or project.get("goal") or ""
            legacy_brief = True
        weekly = None
        if content.get("weekly_md"):
            weekly = {
                "title": content.get("weekly_title") or "本周项目周讯",
                "markdown": content.get("weekly_md") or "",
                "period_start": content.get("weekly_period_start") or "",
                "period_end": content.get("weekly_period_end") or "",
                "as_of": content.get("weekly_as_of") or "",
                "status": content.get("weekly_status") or "进行中",
                "updated_at": content.get("weekly_updated_at") or "",
                "history": content.get("weekly_history") or [],
            }
        if not deliverables:
            inferred = {
                "id": f"deadline-{slug}", "project_slug": slug,
                "title": project.get("next") or "项目交付",
                "owner": content.get("owner") or "", "summary": project.get("what") or "",
                "due_review": "", "due_delivery": project.get("deadline") or "",
                "status": project.get("status") or "", "current_step": project.get("next") or "",
                "sort_order": 0, "revision": 0, "inferred": True,
                "created_at": project.get("updated_at") or "", "updated_at": project.get("updated_at") or "",
            }
            deliverables = [inferred] if inferred["due_delivery"] or project.get("status") else []
        milestones = content.get("milestones") or []
        if not milestones:
            milestones = self._derive_milestones(deliverables, evidence, docs)
        decisions = []
        try:
            decisions = self.db.list_decisions(project_slug=slug) or []
        except Exception:
            decisions = []
        resources = project.get("resources") or []
        issues = project.get("issues") or []
        progress = project.get("progress") or []
        focus = project.get("focus") if isinstance(project.get("focus"), dict) else {}
        brief_as_of = content.get("brief_as_of") or project.get("updated_at") or ""
        with self.db._connect() as conn:
            brief_needs_review = self._brief_needs_review(conn, slug, brief_as_of)
        can_write = self.can(principal, slug, "edit", project)
        can_comment = self.can(principal, slug, "comment", project)
        can_review = self.can(principal, slug, "review", project)
        can_accept = self.can(principal, slug, "accept", project)
        can_manage = self.can(principal, slug, "manage", project)
        members = self.members(slug) if can_manage else []
        proposals = self.project_proposals(principal, project_slug=slug)
        requests = self._visible_requests(principal, slug=slug)
        changes = self.changes(slug, 30)
        blocks = _project_blocks(project.get("blocks"))
        parent_info = None
        parent_slug = project.get("parent") or project.get("parent_slug") or ""
        if parent_slug:
            p_row = self.db.get_project(parent_slug)
            if p_row and self.can(principal, parent_slug, "read", p_row):
                parent_info = {"slug": parent_slug, "name": p_row.get("name") or parent_slug}
        children_info: List[Dict[str, Any]] = []
        try:
            for child in (self.db.list_projects() or []):
                if (child.get("parent") or child.get("parent_slug")) == slug and self.can(principal, child.get("slug", ""), "read", child):
                    children_info.append({
                        "slug": child.get("slug"),
                        "name": child.get("name") or child.get("slug"),
                        "status": child.get("status") or "",
                        "doing": child.get("doing") or "",
                        "deadline": child.get("deadline") or "",
                    })
        except Exception:
            children_info = []
        actions_list: List[Dict[str, Any]] = []
        try:
            actions_list = self.db.list_actions(slug) or []
        except Exception:
            actions_list = []
        recent_items: List[Dict[str, Any]] = []
        try:
            tl = self.db.get_timeline(slug=slug, days=30)
            recent_items = (tl.get("items") if isinstance(tl, dict) else []) or []
        except Exception:
            recent_items = []
        pid = getattr(principal, "principal_id", "")
        now = time.time()
        with self.db._connect() as conn:
            claim = conn.execute("SELECT * FROM claims WHERE slug=? AND expires_at>?", (slug, now)).fetchone()
        active_claim = None
        if claim:
            active_claim = dict(slug=slug, by=claim["claimed_by"], note=claim["note"],
                                mine=bool(pid and pid == claim["principal_id"]),
                                expires_in_min=max(1, int((claim["expires_at"] - now + 59) // 60)))
        return {
            "project": {
                "slug": slug, "name": project.get("name") or slug,
                "status": project.get("status") or "", "domain": project.get("domain") or "",
                "what": project.get("what") or "", "path": project.get("path") or "",
                "deadline": project.get("deadline") or "", "updated_at": project.get("updated_at") or "",
                "is_main": bool(project.get("is_main")),
                "doing": project.get("doing") or "", "next": project.get("next") or "",
                "parent_slug": parent_slug,
            },
            "parent": parent_info,
            "children": children_info,
            "blocks": blocks,
            "actions": actions_list,
            "active_claim": active_claim,
            "preferences": self.db.project_preferences(pid, [slug]).get(slug, {}),
            "can_personalize": principal is None or "write" in principal.permissions,
            "can_plan": can_write and self.can(principal, slug, "approve_workflow", project),
            "content": {
                "owner": content.get("owner") or "",
                "tagline": content.get("tagline") or project.get("domain") or "",
                "overview": {"markdown": overview_md, "updated_at": content.get("overview_updated_at") or project.get("updated_at") or "",
                             "revision": int(content.get("overview_revision") or 0), "legacy": legacy_overview},
                "brief": {"markdown": brief_md, "as_of": brief_as_of,
                          "updated_at": content.get("brief_updated_at") or project.get("updated_at") or "",
                          "revision": int(content.get("brief_revision") or 0), "legacy": legacy_brief,
                          "needs_review": brief_needs_review},
                "weekly": weekly,
                "stage": {"title": content.get("stage_title") or focus.get("title") or "",
                          "detail": content.get("stage_detail") or focus.get("detail") or project.get("doing") or ""},
                "timezone": content.get("timezone") or "Asia/Shanghai",
                "revision": int(content.get("revision") or 0),
            },
            "deliverables": deliverables,
            "evidence": evidence,
            "documents": docs,
            "milestones": milestones,
            "decisions": decisions,
            "issues": issues,
            "resources": resources,
            "progress": progress,
            "requests": requests,
            "proposals": proposals,
            "changes": changes,
            "members": members,
            "my_role": role,
            "scene": self.get_scene(),
            "can_write": can_write,
            "can_comment": can_comment,
            "can_review": can_review,
            "can_accept": can_accept,
            "can_manage": can_manage,
            "recent": recent_items,
        }

    def _derive_milestones(self, deliverables: List[Dict[str, Any]], evidence: List[Dict[str, Any]],
                            docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        milestones: List[Dict[str, Any]] = []
        for ev in evidence:
            if ev.get("date"):
                milestones.append({"date": ev["date"], "label": ev.get("label") or ev.get("caption") or "成果版本",
                                   "status": "done" if ev.get("kind") == "target" else "active" if ev.get("kind") == "actual" else "done"})
        for item in deliverables:
            due = _date_part(item.get("due_delivery"))
            if due:
                milestones.append({"date": due, "label": item.get("current_step") or "正式交付", "status": "pending"})
        milestones.sort(key=lambda m: m.get("date") or "")
        return milestones[:8]

    def document_payload(self, doc_id: str, *, view_version: Optional[int] = None, principal=None) -> Dict[str, Any]:
        doc = self.document_row(doc_id)
        if not doc:
            raise KeyError(doc_id)
        project = self.db.get_project(doc["project_slug"]) or {"slug": doc["project_slug"], "name": doc["project_slug"]}
        slug = doc["project_slug"]
        role = self.role_for(principal, slug, project)
        if role is None:
            raise PermissionError("没有查看该文稿的权限")
        versions = self.versions(doc_id)
        current = int(doc["current_version"])
        selected_version = int(view_version) if view_version else current
        selected = next((v for v in versions if int(v["version"]) == selected_version), None)
        if selected is None:
            selected = next((v for v in versions if int(v["version"]) == current), None) or (versions[-1] if versions else None)
            selected_version = int(selected["version"]) if selected else current
        annotations = self._visible_annotations(self.annotations(doc_id), principal, slug)
        review = self.review(doc_id)
        evidence = self.evidence(slug)
        due = self.deliverables(slug)
        due_delivery = due[0].get("due_delivery") if due else (project.get("deadline") or "")
        due_review = doc.get("review_due") or (due[0].get("due_review") if due else "")
        version_blocks: Dict[str, List[Dict[str, Any]]] = {}
        version_summaries = []
        for version in versions:
            vblocks = version.get("blocks") or []
            vnum = 0
            numbered: List[Dict[str, Any]] = []
            for vb in vblocks:
                vkind = vb.get("kind") or "paragraph"
                if vkind != "heading":
                    vnum += 1
                numbered.append({"id": vb.get("id") or f"b{len(numbered)+1}", "kind": vkind,
                                 "text": vb.get("text") or "",
                                 "number": None if vkind == "heading" else vnum})
            version_blocks[str(int(version["version"]))] = numbered
            vparas = [b for b in numbered if b["kind"] != "heading"]
            vtext = "".join(str(b.get("text") or "") for b in vparas)
            version_summaries.append({
                "version": int(version["version"]), "label": f"第 {version['version']} 稿",
                "summary": version.get("summary") or "", "author": version.get("author") or "",
                "created_at": version.get("created_at") or "",
                "return_reason": version.get("return_reason") or "",
                "responses": version.get("responses") or [],
                "is_current": int(version["version"]) == current,
                "is_viewed": int(version["version"]) == selected_version,
                "word_count": len(vtext),
                "annotation_count": sum(1 for a in annotations if int(a["version"]) == int(version["version"])),
            })
        out_blocks = version_blocks.get(str(selected_version), [])
        return {
            "doc": {
                "id": doc_id, "project_slug": doc["project_slug"], "project_name": project.get("name") or doc["project_slug"],
                "title": doc["title"], "kind": doc["kind"], "summary": doc.get("summary") or "",
                "status": doc["status"], "version": current, "current_version": current, "view_version": selected_version,
                "review_due": due_review, "due_delivery": due_delivery, "updated_at": doc.get("updated_at") or "",
                "author": (selected or {}).get("author") or "",
                "word_count": sum(len(str(b.get("text") or "")) for b in out_blocks if b["kind"] != "heading"),
            },
            "blocks": out_blocks,
            "version_blocks": version_blocks,
            "annotations": annotations,
            "review": review,
            "versions": version_summaries,
            "related_evidence": [{"id": e["id"], "label": e["label"], "kind": e["kind"],
                                  "image_url": e["image_url"], "version": e.get("version") or ""} for e in evidence],
            "project": {"slug": project.get("slug"), "name": project.get("name")},
            "scene": self.get_scene(),
            "review_enabled": bool(self.get_scene().get("review_enabled", True)),
            "can_write": self.can(principal, slug, "edit", project),
            "can_comment": self.can(principal, slug, "comment", project),
            "can_review": self.can(principal, slug, "review", project),
            "my_role": role,
        }

    def document_annotation_count(self, doc_id: str) -> int:
        doc = self.document_row(doc_id)
        if not doc:
            return 0
        return len(self.annotations(doc_id, int(doc["current_version"])))

