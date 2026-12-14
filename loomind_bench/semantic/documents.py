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
