"""Compact pages and a single-idea reader. Writes stay in business_ops.ideas."""
from __future__ import annotations

from typing import Any, Literal

from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.r8_covers import attach_covers


Shelved = Literal["active", "all", "only"]
_CATEGORY = "coalesce(nullif(type,''),'待整理')"
_STAGE = "coalesce(nullif(stage,''),'想法')"
_FIELDS = f"""slug, title, {_CATEGORY} AS type, {_STAGE} AS stage,
              project_slug, shelved, updated_at, revision, length(coalesce(body,'')) AS chars"""


def _authorize(principal: Principal) -> dict[str, Any]:
    if not principal.allows("read", "ideas"):
        raise PermissionError("ideas")
    return {"can_write": principal.allows("write", "ideas"), "principal_id": principal.principal_id}


def ideas_page(db: LoomindDB, principal: Principal, *, q: str = "", category: str = "",
               stage: str = "", shelved: Shelved = "active", page: int = 1,
               limit: int = 6) -> dict[str, Any]:
    result = _authorize(principal)
    if not 1 <= limit <= 30 or page < 1 or shelved not in ("active", "all", "only"):
        raise ValueError("Invalid ideas page")
    q = q.strip().casefold()
    clauses = ["1"]
    values = []
    if shelved != "all":
        clauses.append("coalesce(shelved,0)=?")
        values.append(int(shelved == "only"))
    if stage:
        clauses.append(f"{_STAGE}=?")
        values.append(stage)
    if q:
        # Literal Unicode substring search, including '%' and '_' in user text.
        clauses.append("matches_idea(title,summary,body,project_slug,type,stage)")
    where = " AND ".join(clauses)
    with db._connect() as conn:
        if q:
            conn.create_function("matches_idea", 6, lambda *parts: any(
                q in (part or "").casefold() for part in parts))
        # One snapshot for the counts, first item, page and note totals.
        conn.execute("BEGIN")
        categories = [dict(row) for row in conn.execute(
            f"SELECT {_CATEGORY} AS name, count(*) AS count FROM ideas WHERE {where} "
            "GROUP BY name ORDER BY count DESC, name", values)]
        stages = [row[0] for row in conn.execute(f"SELECT DISTINCT {_STAGE} FROM ideas ORDER BY 1")]
        total = sum(c["count"] for c in categories if not category or c["name"] == category)
        if category:
            where += f" AND {_CATEGORY}=?"
            values.append(category)
        lead = int(bool(total and not (q or stage or category) and shelved == "active"))
        remaining = total - lead
        pages = max(1, (remaining + limit - 1) // limit)
        page = min(page, pages)
        # Read the lead and its cards in a single deterministic slice. Later
        # pages always skip the lead even though it's only sent on page one.
        offset = (page - 1) * limit + (lead if page > 1 else 0)
        records = [dict(row) for row in conn.execute(
            f"""SELECT {_FIELDS}, substr(coalesce(nullif(summary,''),body,''),1,150) AS summary
                FROM ideas WHERE {where} ORDER BY updated_at DESC, slug ASC LIMIT ? OFFSET ?""",
            (*values, limit + (lead if page == 1 else 0), offset))]
        if records:
            ids = [record["slug"] for record in records]
            markers = ",".join("?" for _ in ids)
            counts = dict(conn.execute(
                f"SELECT idea_slug,count(*) FROM idea_notes WHERE idea_slug IN ({markers}) GROUP BY idea_slug",
                ids))
            for record in records:
                record["note_count"] = counts.get(record["slug"], 0)
    attach_covers(db, principal, "ideas", records)
    featured = records.pop(0) if lead and page == 1 else None
    return dict(result, featured=featured, records=records, total=total, remaining=remaining,
                page=page, pages=pages, limit=limit, stages=stages, categories=categories)


def idea_detail(db: LoomindDB, principal: Principal, slug: str) -> dict[str, Any] | None:
    result = _authorize(principal)
    with db._connect() as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            f"SELECT {_FIELDS}, summary, summary_source, body, source, created_at FROM ideas WHERE slug=?",
            (slug,)).fetchone()
        if row is None:
            return None
        idea = dict(row)
        idea["notes"] = [dict(note) for note in conn.execute(
            """SELECT id, date, text, source, revision FROM idea_notes
               WHERE idea_slug=? ORDER BY date, id""", (slug,))]
        idea["note_count"] = len(idea["notes"])
    attach_covers(db, principal, "ideas", [idea])
    return dict(result, idea=idea)
