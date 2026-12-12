"""Seed Loomind SQLite database from a clean JSON seed file."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from loomind_bench.core.domain_codes import legacy_project, legacy_stage
from loomind_bench.core.db import LoomindDB, _slugify, iso_from_ts, now_ts_val


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def seed_from_json(seed_path: Path, db: LoomindDB) -> Dict[str, int]:
    """Seed a clean LoomindDB from a demo or custom seed JSON file."""
    return seed_records(_read_json(Path(seed_path), {}) or {}, db)


def seed_records(doc: dict, db: LoomindDB) -> Dict[str, int]:
    """Store an already decoded initial set of business records."""
    now_iso = iso_from_ts()
    ts_now = now_ts_val()
    counts = {"projects": 0, "decisions": 0, "ideas": 0, "actions": 0, "events": 0}

    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for p in doc.get("projects") or []:
                conn.execute(
                    """
                    INSERT INTO projects (
                        slug, name, kind, path, status, domain, visibility, deadline,
                        what, doing, next, note, parent, is_main, agent_claimable,
                        detail_type, goal, brief, blocks_json, issues_json, resources_json, progress_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        name = excluded.name,
                        status = excluded.status,
                        what = excluded.what,
                        doing = excluded.doing,
                        next = excluded.next,
                        is_main = excluded.is_main,
                        updated_at = excluded.updated_at
                    """,
                    (
                        p["slug"],
                        p["name"],
                        p.get("kind") or "code",
                        p.get("path") or "",
                        legacy_project(p.get("status_code") or p.get("status") or "active"),
                        p.get("domain") or "",
                        p.get("visibility") or "public",
                        p.get("deadline") or "",
                        p.get("what") or "",
                        p.get("doing") or "",
                        p.get("next") or "",
                        p.get("note") or "",
                        p.get("parent") or "",
                        1 if p.get("main") else 0,
                        1 if p.get("agent_claimable", True) else 0,
                        p.get("detail_type") or "engineering",
                        p.get("goal") or "",
                        p.get("brief") or "",
                        json.dumps(p.get("blocks") or {}, ensure_ascii=False),
                        json.dumps(p.get("issues") or [], ensure_ascii=False),
                        json.dumps(p.get("resources") or [], ensure_ascii=False),
                        json.dumps(p.get("progress") or [], ensure_ascii=False),
                        now_iso,
                    ),
                )
                counts["projects"] += 1

            for d in doc.get("decisions") or []:
                pslug = d.get("project_slug") or db.resolve_project_slug(conn, d.get("project") or "")
                conn.execute(
                    """
                    INSERT INTO decisions (
                        id, project_slug, project_label, question, options_json,
                        evidence, impact, blocking, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    (
                        d["id"],
                        pslug,
                        d.get("project") or pslug,
                        d["question"],
                        json.dumps(d.get("options") or [], ensure_ascii=False),
                        d.get("evidence") or "",
                        d.get("impact") or "",
                        1 if d.get("blocking") else 0,
                        now_iso,
                    ),
                )
                counts["decisions"] += 1

            for it in doc.get("ideas") or []:
                islug = it.get("slug") or _slugify(it["title"], "idea")
                conn.execute(
                    """
                    INSERT INTO ideas (slug, title, type, stage, project_slug, summary, body, shelved, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'seed', ?, ?)
                    ON CONFLICT(slug) DO NOTHING
                    """,
                    (
                        islug,
                        it["title"],
                        it.get("type") or "产品构思",
                        legacy_stage(it.get("stage"), it.get("stage_code"), default="developing"),
                        it.get("project_slug") or "",
                        it.get("summary") or "",
                        it.get("body") or "",
                        now_iso,
                        now_iso,
                    ),
                )
                counts["ideas"] += 1

            for idx, a in enumerate(doc.get("actions") or []):
                aid = a.get("id") or ("act-%d" % (idx + 1))
                conn.execute(
                    """
                    INSERT INTO actions (id, project_slug, project_label, title, why, source, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    (
                        aid,
                        a.get("project_slug") or "",
                        a.get("project") or "",
                        a["title"],
                        a.get("why") or "",
                        a.get("source") or "seed",
                        now_iso,
                    ),
                )
                counts["actions"] += 1

            if conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
                for ev in doc.get("events") or []:
                    conn.execute(
                        "INSERT INTO events (slug, kind, actor, summary, detail, created_at, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            ev.get("slug") or "",
                            ev.get("kind") or "progress",
                            ev.get("actor") or "seed",
                            ev.get("summary") or "",
                            ev.get("detail") or "",
                            now_iso,
                            ts_now,
                        ),
                    )
                    counts["events"] += 1

            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

    for key in ("schedule", "project_types", "sources"):
        if key in doc:
            db.set_kv(key, doc[key])

    return counts
