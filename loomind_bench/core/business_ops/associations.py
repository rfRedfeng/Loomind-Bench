"""Versioned hypotheses between two existing, authorized source records."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from loomind_bench.core.business_ops.common import Mutation, mutate, next_id
from loomind_bench.core.operations import OperationFailure
from loomind_bench.semantic.contracts import VersionedRef
from loomind_bench.semantic.documents import read_document


RESOURCE = "associations"


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: VersionedRef
    target: VersionedRef
    rationale: Annotated[str, Field(min_length=1, max_length=1600)]
    limitations: Annotated[str, Field(min_length=1, max_length=800)]
    verification: Annotated[str, Field(min_length=1, max_length=1000)]


def can_review(principal):
    return (principal.kind == "human" and "admin" in principal.permissions
            or principal.allows("confirm", RESOURCE))


def _refs(row):
    return [{key: row[f"{side}_{key}"] for key in ("resource", "id", "revision")}
            for side in ("source", "target")]


def _authorized(principal, refs):
    return all(principal.allows("read", ref["resource"]) for ref in refs)


def _current(conn, refs):
    for ref in refs:
        doc = read_document(conn, ref["resource"], ref["id"])
        if doc is None or doc.revision != ref["revision"]:
            return False
    return True


def _public(row, freshness):
    source, target = _refs(row)
    result = {key: row[key] for key in ("id", "revision", "status", "rationale", "limitations", "verification",
                                       "proposed_by", "reviewed_by", "review_note", "updated_at")} | {
        "kind": "hypothesis_for", "source": source, "target": target, "freshness": freshness,
    }
    if freshness == "stale":
        result.update(previous_status=row["status"], status="stale")
    return result


def _row(conn, record_id):
    return conn.execute("SELECT * FROM associations WHERE id=?", (record_id,)).fetchone()


def _read(service, request, principal):
    service._check_fields(request, {"operation", "id"})
    record_id = request.get("id")
    with service.db._connect() as conn:
        conn.execute("BEGIN")
        if record_id:
            row = _row(conn, record_id)
            if row is None or not _authorized(principal, _refs(row)):
                raise OperationFailure("record_not_found", 404, resource=RESOURCE)
            current = _current(conn, _refs(row))
            return {"ok": True, "resource": RESOURCE, "id": record_id, "revision": row["revision"],
                    "data": _public(row, "current" if current else "stale")}
        records = []
        for row in conn.execute("SELECT * FROM associations ORDER BY updated_at DESC, id DESC"):
            refs = _refs(row)
            if _authorized(principal, refs) and _current(conn, refs):
                records.append(_public(row, "current"))
                if len(records) == 51:
                    break
        return {"ok": True, "resource": RESOURCE,
                "data": {"records": records[:50], "has_more": len(records) == 51}}


def execute(service, operation, request, principal, source, actor_label):
    if operation == "read":
        return _read(service, request, principal)
    create = operation == "create"
    if not create and not can_review(principal):
        raise OperationFailure("human_confirmation_required", 403, resource=RESOURCE)
    service._check_fields(request, {"operation", "request_id", "data"} if create else {
        "operation", "request_id", "id", "expected_revision", "data",
    })
    record_id = request.get("id")
    data = request.get("data") or {}
    if create:
        try:
            proposal = Proposal.model_validate(data)
        except ValidationError as exc:
            raise OperationFailure("validation_failed", 422, errors=[
                {"path": "/data/" + "/".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()
            ]) from exc
        refs = [proposal.source.model_dump(), proposal.target.model_dump()]
        if (proposal.source.resource, proposal.source.id) == (proposal.target.resource, proposal.target.id):
            raise OperationFailure("same_source_and_target", 422)
        if not _authorized(principal, refs):
            raise OperationFailure("forbidden", 403, resource=RESOURCE)
    else:
        note = data.get("note") if isinstance(data, dict) else None
        if not record_id or not isinstance(note, str) or not 1 <= len(note.strip()) <= 1000 or set(data) != {"note"}:
            raise OperationFailure("validation_failed", 422, message="A review ID and note are required")

    def guard(conn):
        if create:
            endpoints = refs
        else:
            existing = _row(conn, record_id)
            if not existing or not _authorized(principal, _refs(existing)):
                raise OperationFailure("record_not_found", 404, resource=RESOURCE)
            endpoints = _refs(existing)
        if not _current(conn, endpoints):
            raise OperationFailure("association_sources_changed", 409, resource=RESOURCE)

    def revision(conn):
        return None if create else _row(conn, record_id)["revision"]

    def apply(conn, revision, now_ts, now_iso):
        if create:
            keys = (proposal.source.resource, proposal.source.id, proposal.source.revision,
                    proposal.target.resource, proposal.target.id, proposal.target.revision)
            existing = conn.execute("""SELECT * FROM associations WHERE
                source_resource=? AND source_id=? AND source_revision=? AND
                target_resource=? AND target_id=? AND target_revision=?""", keys).fetchone()
            if existing:
                current = _public(existing, "current")
                if any(current[key] != getattr(proposal, key) for key in ("rationale", "limitations", "verification")):
                    raise OperationFailure("association_exists", 409, id=existing["id"])
                return Mutation(existing["id"], existing["revision"], current, changed=False)
            new_id = next_id(conn, RESOURCE, "association")
            conn.execute("""INSERT INTO associations (
                id,source_resource,source_id,source_revision,target_resource,target_id,target_revision,
                rationale,limitations,verification,proposed_by,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (new_id, *keys, proposal.rationale, proposal.limitations, proposal.verification,
                          principal.principal_id, now_iso))
            label = "新增候选关联"
        else:
            existing = _row(conn, record_id)
            status = {"confirm": "confirmed", "reject": "rejected"}[operation]
            if existing["status"] == status:
                return Mutation(record_id, revision, _public(existing, "current"), changed=False)
            if existing["status"] == "rejected" or (operation == "confirm" and existing["status"] != "candidate"):
                raise OperationFailure("invalid_transition", 409)
            conn.execute("""UPDATE associations SET status=?,revision=revision+1,reviewed_by=?,
                            review_note=?,updated_at=? WHERE id=?""",
                         (status, principal.principal_id, note.strip(), now_iso, record_id))
            new_id = record_id
            label = "人工确认候选关联" if operation == "confirm" else "人工驳回候选关联"
        row = _row(conn, new_id)
        return Mutation(new_id, row["revision"], _public(row, "current"),
                        event_kind="association", summary=label, detail=new_id)

    return mutate(service, RESOURCE, operation, request, principal, source, actor_label,
                  revision, apply, create=create, preflight=guard)
