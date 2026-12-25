"""Bounded projections and stable references to authoritative workspace records."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


MAX_RECORDS_PER_RESOURCE = 2000
PROJECTION_VERSION = "1"
# All names and expressions below are fixed source contracts, never caller input.
_SOURCES = {
    "projects": (
        "slug", "name", "substr(what,1,1200),substr(goal,1,800),substr(brief,1,800),"
        "substr(doing,1,800),substr(next,1,500),substr(issues_json,1,16000)",
        "CASE WHEN json_valid(extra_json) THEN NOT COALESCE(json_extract(extra_json,'$.archived'),0) ELSE 0 END",
    ),
    "ideas": ("slug", "title", "substr(summary,1,800),substr(body,1,2800)", "NOT shelved"),
    "actions": ("id", "title", "substr(why,1,2800)", "status IN ('open','completed')"),
}

# Optional R6 read-only projections (used only when explicitly requested and tables exist).
_OPTIONAL_R6_SOURCES = {
    "r6_artifacts": (
        "artifact_id", "label", "project_slug, substr(version,1,40), substr(note,1,800)",
        "revoked = 0 AND status = 'verified'",
    ),
    "r6_tasks": (
        "project_slug || '/' || workflow_id || '/' || task_id", "title",
        "substr(description,1,800), substr(acceptance,1,600)",
        "status != 'removed'",
    ),
    "r6_handoffs": (
        "handoff_id", "source_task || ' -> ' || target_task",
        "substr(summary,1,600), substr(limitations,1,400)",
        "status IN ('available','accepted')",
    ),
}


@dataclass(frozen=True)
class Document:
    resource: str
    id: str
    revision: int
    title: str
    text: str

    @property
    def ref(self):
        return {"resource": self.resource, "id": self.id, "revision": self.revision}

    @property
    def digest(self):
        return hashlib.sha256(self.text.encode()).hexdigest()


def _project_issue_text(raw):
    try:
        issues = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return ""
    if not isinstance(issues, list):
        return ""
    return "\n".join(
        " · ".join(str(item.get(k) or "")[:240] for k in ("title", "detail", "status"))
        for item in issues[:5] if isinstance(item, dict)
    )


def _from_row(resource, row):
    body = list(row)[3:]
    if resource == "projects":
        body[-1] = _project_issue_text(body[-1])
    title = str(row[2] or "").strip()[:240]
    # Each displayed source references the indexed record. Trim the last field
    # conservatively to the preceding line when the source has paragraph breaks.
    text = "\n".join(str(part).strip() for part in [title, *body] if part and str(part).strip())
    if len(text) > 3600:
        head = text[:3600]
        text = head.rsplit("\n", 1)[0] if head.rfind("\n") >= 2800 else head
    return Document(resource, row[0], row[1], title, text)


def _select(resource):
    ident, title, body, eligible = _SOURCES[resource]
    return ident, f"SELECT {ident}, revision, {title}, {body} FROM {resource} WHERE ({eligible})"


def source_filter(resource):
    ident, _, _, eligible = _SOURCES[resource]
    return ident, eligible


def read_document(conn, resource, record_id):
    ident, sql = _select(resource)
    row = conn.execute(f"{sql} AND {ident}=?", (record_id,)).fetchone()
    return _from_row(resource, row) if row else None


def documents(conn, resources):
    found = {}
    truncated = False
    for resource in resources:
        ident, sql = _select(resource)
        rows = conn.execute(f"{sql} ORDER BY {ident} LIMIT ?", (MAX_RECORDS_PER_RESOURCE + 1,)).fetchall()
        truncated |= len(rows) > MAX_RECORDS_PER_RESOURCE
        for row in rows[:MAX_RECORDS_PER_RESOURCE]:
            doc = _from_row(resource, row)
            if doc.text:
                found[(resource, doc.id)] = doc
    return found, truncated


def r6_documents(
    conn,
    allowed_projects,
    resources=("r6_artifacts", "r6_tasks", "r6_handoffs"),
):
    """Controlled, authorized read-only projections for R6 artifacts, tasks, and handoffs.

    Safely skips tables that do not exist yet (older R4/R5 databases).
    Filters every row against ``allowed_projects`` and excludes revoked/removed records.
    """
    allowed = sorted({str(p).strip() for p in (allowed_projects or ()) if str(p).strip()})
    if not allowed:
        return {}, False

    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    placeholders = ",".join("?" for _ in allowed)
    found = {}
    truncated = False

    for resource in resources:
        if resource not in _OPTIONAL_R6_SOURCES or resource not in tables:
            continue
        if resource == "r6_artifacts":
            sql = (
                f"SELECT artifact_id, version, label, project_slug, substr(note,1,800) "
                f"FROM r6_artifacts WHERE revoked=0 AND status='verified' "
                f"AND project_slug IN ({placeholders}) ORDER BY artifact_id LIMIT ?"
            )
            params = (*allowed, MAX_RECORDS_PER_RESOURCE + 1)
        elif resource == "r6_tasks":
            sql = (
                f"SELECT project_slug || '/' || workflow_id || '/' || task_id, workflow_revision, "
                f"title, substr(description,1,800), substr(acceptance,1,600) "
                f"FROM r6_tasks WHERE status!='removed' "
                f"AND project_slug IN ({placeholders}) ORDER BY project_slug, workflow_id, task_id LIMIT ?"
            )
            params = (*allowed, MAX_RECORDS_PER_RESOURCE + 1)
        else:  # r6_handoffs: both source AND target projects must be readable
            sql = (
                f"SELECT handoff_id, source_version, source_task || ' -> ' || target_task, "
                f"substr(summary,1,600), substr(limitations,1,400) "
                f"FROM r6_handoffs WHERE status IN ('available','accepted') "
                f"AND source_project IN ({placeholders}) AND target_project IN ({placeholders}) "
                f"ORDER BY handoff_id LIMIT ?"
            )
            params = (*allowed, *allowed, MAX_RECORDS_PER_RESOURCE + 1)

        rows = conn.execute(sql, params).fetchall()
        truncated |= len(rows) > MAX_RECORDS_PER_RESOURCE
        for row in rows[:MAX_RECORDS_PER_RESOURCE]:
            rec_id = str(row[0])
            raw_rev = row[1]
            try:
                rev = int(str(raw_rev).lstrip("vV") or "1")
            except ValueError:
                rev = 1
            title = str(row[2] or "").strip()[:240]
            body_parts = [str(part).strip() for part in row[3:] if part and str(part).strip()]
            text = "\n".join([title, *body_parts])
            if len(text) > 1600:
                text = text[:1600]
            if text:
                found[(resource, rec_id)] = Document(resource, rec_id, rev, title, text)
    return found, truncated
