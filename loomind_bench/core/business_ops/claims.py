"""Versioned project claim operations with principal-based ownership."""
from __future__ import annotations

import json
import time
from typing import Any

from loomind_bench.core.business_ops.common import Mutation, clean_object, mutate
from loomind_bench.core.domain_codes import project_code
from loomind_bench.core.operations import OperationFailure


def read(service, request: dict[str, Any]) -> dict[str, Any]:
    slug = str(request.get("slug") or request.get("id") or "").strip()
    if not slug:
        now_ts = time.time()
        with service.db._connect() as conn:
            rows = conn.execute(
                "SELECT c.*,COALESCE(r.revision,c.revision) AS current_revision "
                "FROM claims c LEFT JOIN claim_revisions r ON r.slug=c.slug "
                "WHERE c.expires_at>? ORDER BY c.claimed_at DESC", (now_ts,),
            ).fetchall()
        records = []
        for row in rows:
            record = dict(row)
            record["revision"] = record.pop("current_revision")
            record["active"] = True
            records.append(record)
        return {"ok": True, "resource": "claims", "data": {"records": records}}
    with service.db._connect() as conn:
        revision = conn.execute("SELECT revision FROM claim_revisions WHERE slug=?", (slug,)).fetchone()
        row = conn.execute("SELECT * FROM claims WHERE slug=?", (slug,)).fetchone()
    rev = int(revision["revision"]) if revision else 0
    data = dict(row) if row else None
    if data:
        data["active"] = float(data["expires_at"]) > time.time()
    return {"ok": True, "resource": "claims", "id": slug, "revision": rev,
            "data": data}


def execute(service, operation: str, request: dict[str, Any], principal,
            source: str, actor_label: str) -> dict[str, Any]:
    if operation == "read":
        service._check_fields(request, {"operation", "slug", "id"})
        return read(service, request)
    if operation not in {"claim", "renew", "release", "override_release"}:
        return {"ok": False, "reason": "invalid_operation", "status": 422,
                "resource": "claims", "operation": operation}
    service._check_fields(request, {"operation", "slug", "id", "expected_revision", "request_id", "data"})
    slug = str(request.get("slug") or request.get("id") or "").strip()
    if not slug:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/slug", "message": "required"}])
    if operation == "override_release" and "admin" not in principal.permissions:
        raise OperationFailure("forbidden", 403, resource="claims", operation=operation)
    data = request.get("data") or {}
    allowed = {"note", "ttl_min"} if operation in {"claim", "renew"} else set()
    clean_object(data, allowed)
    note = data.get("note", "")
    if not isinstance(note, str) or len(note) > 2000:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/note", "message": "expected string up to 2000 chars"}])
    ttl = data.get("ttl_min", service.db.config.claim_ttl_minutes)
    if type(ttl) is not int or ttl < 1 or ttl > 240:
        raise OperationFailure("validation_failed", 422,
                               errors=[{"path": "/data/ttl_min", "message": "expected integer from 1 to 240"}])

    def load_revision(conn):
        row = conn.execute("SELECT revision FROM claim_revisions WHERE slug=?", (slug,)).fetchone()
        return int(row["revision"]) if row else 0

    def apply(conn, revision, now_ts, now_iso):
        project = conn.execute("SELECT slug,name,next,parent,status,agent_claimable,extra_json FROM projects WHERE slug=?",
                               (slug,)).fetchone()
        if project is None:
            raise OperationFailure("record_not_found", 404, resource="projects", id=slug)
        try:
            archived = bool(json.loads(project["extra_json"] or "{}").get("archived"))
        except (TypeError, ValueError, AttributeError):
            archived = False
        if archived:
            raise OperationFailure("project_archived", 409, resource="projects", id=slug)
        conn.execute("DELETE FROM claims WHERE expires_at<=?", (now_ts,))
        existing = conn.execute("SELECT * FROM claims WHERE slug=?", (slug,)).fetchone()
        display_actor = (actor_label or principal.actor_label or principal.principal_id).strip()[:120]
        if operation in {"claim", "renew"}:
            if project["parent"]:
                raise OperationFailure("subproject", 409, parent=project["parent"])
            code = project_code(project["status"])
            if code is None:
                raise OperationFailure("unknown_status", 409)
            if code == "paused":
                raise OperationFailure("paused", 409)
            if not project["agent_claimable"] and principal.kind == "agent":
                raise OperationFailure("not_claimable", 409)
            blocked = conn.execute(
                "SELECT id,question FROM decisions WHERE project_slug=? AND status='open' AND blocking=1 LIMIT 1",
                (slug,),
            ).fetchone()
            if blocked:
                raise OperationFailure("blocked", 409, decision_id=blocked["id"], question=blocked["question"])
            from loomind_bench.core.r6_store import has_active_task_runs
            task_run = has_active_task_runs(conn, slug, now_ts)
            if task_run is not None:
                raise OperationFailure(
                    "already_claimed", 409, reason="task_claimed",
                    claimed_by=task_run["actor_label"], held_by_task=task_run["task_id"],
                    workflow_id=task_run["workflow_id"],
                )
            if operation == "renew" and existing is None:
                raise OperationFailure("not_claimed", 409, id=slug)
            legacy_human_owner = bool(existing and not existing["principal_id"]
                                      and principal.kind == "human"
                                      and existing["claimed_by"] in {"web", "workspace-user"})
            if existing and existing["principal_id"] != principal.principal_id and not legacy_human_owner:
                raise OperationFailure("already_claimed", 409, claimed_by=existing["claimed_by"],
                                       note=existing["note"])
            final_note = note.strip() or (existing["note"] if existing else "")
            next_revision = revision + 1
            expires_at = now_ts + ttl * 60
            if existing:
                conn.execute(
                    "UPDATE claims SET claimed_by=?,principal_id=?,note=?,expires_at=?,updated_at=?,revision=? WHERE slug=?",
                    (display_actor, principal.principal_id, final_note, expires_at,
                     now_iso, next_revision, slug),
                )
            else:
                conn.execute(
                    "INSERT INTO claims(slug,claimed_by,note,claimed_at,expires_at,updated_at,principal_id,revision) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (slug, display_actor, final_note, now_iso, expires_at, now_iso,
                     principal.principal_id, next_revision),
                )
            conn.execute(
                "INSERT INTO claim_revisions(slug,revision) VALUES(?,?) "
                "ON CONFLICT(slug) DO UPDATE SET revision=excluded.revision", (slug, next_revision),
            )
            record = {"slug": slug, "claimed_by": display_actor, "principal_id": principal.principal_id,
                      "note": final_note, "claimed_at": existing["claimed_at"] if existing else now_iso,
                      "expires_at": expires_at, "revision": next_revision, "active": True}
            return Mutation(slug, next_revision, record, event_kind="claim",
                            event_slug=slug, summary="续期认领" if existing else "认领项目",
                            detail=final_note, affected_pages=("overview", "projects", "activity"))

        if existing is None:
            raise OperationFailure("not_claimed", 409, id=slug)
        legacy_human_owner = (not existing["principal_id"] and principal.kind == "human"
                              and existing["claimed_by"] in {"web", "workspace-user"})
        if operation == "release" and existing["principal_id"] != principal.principal_id and not legacy_human_owner:
            raise OperationFailure("held_by_other", 409, claimed_by=existing["claimed_by"])
        next_revision = revision + 1
        conn.execute("DELETE FROM claims WHERE slug=?", (slug,))
        conn.execute(
            "INSERT INTO claim_revisions(slug,revision) VALUES(?,?) "
            "ON CONFLICT(slug) DO UPDATE SET revision=excluded.revision", (slug, next_revision),
        )
        return Mutation(slug, next_revision,
                        {"slug": slug, "released_from": existing["claimed_by"],
                         "revision": next_revision, "active": False},
                        event_kind="release", event_slug=slug,
                        summary="管理员覆盖释放认领" if operation == "override_release" else "归还项目",
                        detail=existing["note"], affected_pages=("overview", "projects", "activity"))

    return mutate(service, "claims", operation, request, principal, source, actor_label,
                  load_revision, apply, event_kind="claim")
