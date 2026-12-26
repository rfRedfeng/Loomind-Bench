"""Project-scoped reads, changes of basis and resumable work."""

from __future__ import annotations

import json
import time
from datetime import datetime

from .db import iso_from_ts
from .r6_store import R6Error, _sha256, _canonical_json, measure_utf8_bytes
from .r6_workflow import identified_links


def page(items, offset, budget, **meta):
    if offset < 0 or offset > len(items):
        raise R6Error("invalid_offset", 422)
    result = dict(ok=True, **meta, total=len(items), offset=offset, items=[], has_more=False)
    for index, item in enumerate(items[offset:], offset):
        if result["items"] and measure_utf8_bytes(dict(result, items=result["items"] + [item])) + 48 > budget:
            result.update(has_more=True, next_offset=index)
            break
        result["items"].append(item)
    return result


class WorkExtensions:
    def scope_key(self, conn, principal, project, workflow="", task=""):
        server = conn.execute("SELECT value FROM r6_meta WHERE key='server_id'").fetchone()[0]
        return _sha256(
            [
                server,
                self.auth_version(),
                self._principal_id(principal),
                sorted(getattr(principal, "resource_grants", [])),
                sorted(getattr(principal, "permissions", [])),
                project,
                workflow,
                task,
            ]
        )[:16]

    def directory(self, project, principal, *, workflow_id="", component_id="", offset=0, max_bytes=2048):
        with self.db._connect() as conn:
            conn.execute("BEGIN")
            try:
                p = self._require_project(conn, project, principal, "read")
                rows = conn.execute(
                    "SELECT workflow_id,current_revision FROM r6_workflows w WHERE project_slug=? "
                    "AND (w.workflow_id!='adhoc' OR EXISTS (SELECT 1 FROM r6_tasks t WHERE t.project_slug=w.project_slug "
                    "AND t.workflow_id=w.workflow_id AND t.status!='removed')) "
                    "AND current_revision>0 AND (?='' OR workflow_id=?) ORDER BY workflow_id",
                    (project, workflow_id, workflow_id),
                ).fetchall()
                if workflow_id and not rows:
                    raise R6Error("workflow_not_found", 404)
                if component_id and not workflow_id:
                    raise R6Error("workflow_required", 422)
                items = []
                blocked = 0
                seq = conn.execute(
                    "SELECT COALESCE(max(seq),0) FROM r6_task_events WHERE project_slug=?", (project,)
                ).fetchone()[0]
                cursor = f"v{self.scope_key(conn, principal, project, workflow_id)}:c{seq}"
                scope = dict(project_slug=project, workflow_id=workflow_id)
                for wf, revision in rows:
                    graph = self._current_graph_dict(conn, project, wf)
                    design = graph.get("architecture", {})
                    comps = design.get("components", [])
                    reqs = [(f["id"], r) for f in design.get("features", []) for r in f["requirements"]]
                    if component_id:
                        comp = next((c for c in comps if c["id"] == component_id), None)
                        if not comp:
                            raise R6Error("component_not_found", 404)
                        ids = set(comp["tasks"])
                        items.extend(
                            {"link": l}
                            for l in identified_links(design["links"])
                            if component_id in (l["from"], l["to"])
                        )
                        items.extend(
                            {"requirement": dict(r, feature_id=f)}
                            for f, r in reqs
                            if ids.intersection(r["tasks"])
                        )
                        for task in graph["tasks"]:
                            tid = task["id"]
                            if tid in ids:
                                pf = self._preflight_locked(conn, project, wf, tid, principal, "", time.time())
                                items.append({"task": tid, "title": task["title"], "state": pf["state"]})
                                items.extend(
                                    {"to": tid, "gate": g} for g in self._task_gates(conn, project, wf, tid)
                                )
                        return page(items, offset, max_bytes, revision=revision, component=comp, cursor=cursor, cursor_scope=scope)
                    for task in graph["tasks"]:
                        pf = self._preflight_locked(conn, project, wf, task["id"], principal, "", time.time())
                        if pf["state"] != "ready" and pf.get("reason") != "already_claimed":
                            blocked += 1
                    assigned = {tid for c in comps for tid in c["tasks"]}
                    items.append(
                        dict(
                            workflow_id=wf,
                            revision=revision,
                            components=[c["id"] for c in comps],
                            features=[f["id"] for f in design.get("features", [])],
                            unowned=[t["id"] for t in graph["tasks"] if t["id"] not in assigned],
                            unassigned=[f + "/" + r["id"] for f, r in reqs if not r["tasks"]],
                        )
                    )
                active = conn.execute(
                    "SELECT count(*) FROM r6_runs WHERE project_slug=? AND ended_at='' AND expires_at>?",
                    (project, time.time()),
                ).fetchone()[0]
                decisions = conn.execute(
                    "SELECT id,blocking,status FROM decisions WHERE project_slug=? ORDER BY created_at DESC",
                    (project,),
                ).fetchall()
                items.extend(
                    {"decision": d["id"], "state": d["status"], "blocking": bool(d["blocking"])}
                    for d in decisions
                )
                return page(
                    items,
                    offset,
                    max_bytes,
                    project=project,
                    goal=(p["goal"] or p["what"] or "")[:120],
                    due=p["deadline"],
                    active=active,
                    blocked=blocked,
                    rules="loomind_app:project_compact",
                    cursor=cursor, cursor_scope=scope,
                )
            except R6Error as exc:
                return exc.as_dict()

    def change_basis(
        self,
        project,
        workflow,
        task_id,
        principal,
        *,
        action,
        text,
        impact="info",
        changed_by="",
        occurred_at="",
        expected_revision=None,
        change_seq=None,
        instance_id="",
        run_id="",
        lease_epoch=None,
        request_id="",
        expected_action="",
        basis_version="",
    ):
        ts = time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        key = (project, workflow, task_id)
        digest = _sha256(
            [
                key,
                action,
                text,
                impact,
                changed_by,
                occurred_at,
                expected_revision,
                change_seq,
                run_id,
                lease_epoch,
                expected_action,
                basis_version,
            ]
        )
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project, principal, "work")
                prior = self._check_receipt(conn, pid, inst, request_id, digest)
                if prior:
                    return prior
                if (
                    action not in ("record_change", "recheck")
                    or not text.strip()
                    or impact not in ("info", "input", "acceptance")
                ):
                    raise R6Error(
                        "invalid_change", 422, "请说明修改或复核结论，impact 为 info/input/acceptance"
                    )
                if occurred_at:
                    try:
                        when = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
                        if not when.tzinfo or when.timestamp() > ts + 60:
                            raise ValueError()
                    except ValueError:
                        raise R6Error("invalid_time", 422, "发生时间需带时区，且不能晚于当前时间")
                task = conn.execute(
                    "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "AND status!='removed'",
                    key,
                ).fetchone()
                if not task:
                    raise R6Error("task_not_found", 404)
                revision = task["workflow_revision"]
                if expected_revision != revision:
                    raise R6Error("revision_conflict", 409, "请重新读取任务依据", current_revision=revision)
                run = conn.execute(
                    "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "AND ended_at='' AND expires_at>? ORDER BY lease_epoch DESC LIMIT 1",
                    (*key, ts),
                ).fetchone()
                actual = run["run_id"] if run else ""
                details = dict(
                    executor=run["principal_id"] if run else "",
                    registered_by=pid,
                    revision=revision,
                    basis_version=basis_version[:160],
                    occurred_at=occurred_at or iso,
                )
                if action == "record_change":
                    proxy = bool(changed_by and changed_by != pid) or getattr(principal, "kind", "") == "agent"
                    details.update(
                        impact=impact,
                        changed_by=(changed_by or pid)[:120],
                        source="reported" if proxy else "direct",
                        expected_action=expected_action[:300],
                    )
                else:
                    pending = conn.execute(
                        "SELECT change_seq FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        key,
                    ).fetchone()
                    if (pending and pending[0] != change_seq) or (
                        not pending and not (run and run["input_changed"])
                    ):
                        raise R6Error("review_conflict", 409, "请读取最新变更后再复核")
                    if run:
                        if not run_id or lease_epoch is None:
                            raise R6Error("run_required", 409, "需要当前执行者复核")
                        self._require_owned_run(
                            conn,
                            project,
                            task_id,
                            principal,
                            inst,
                            workflow_id=workflow,
                            run_id=run_id,
                            lease_epoch=lease_epoch,
                            now_ts=ts,
                        )
                    elif run_id:
                        raise R6Error("run_closed", 409)
                    conn.execute(
                        "DELETE FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?", key
                    )
                    check = self._preflight_locked(conn, project, workflow, task_id, principal, inst, ts)
                    if check["state"] != "ready":
                        return dict(check, ok=False, status=409)
                    if run:
                        basis = json.loads(task["source_ref_json"] or "{}")
                        basis.update(review_seq=change_seq, basis_version=basis_version[:160])
                        conn.execute(
                            "UPDATE r6_runs SET input_changed=0,input_changed_reason='',workflow_revision=?,"
                            "basis_ref_json=?,writes_json=?,reads_json=?,read_only=?,updated_at=? WHERE run_id=?",
                            (
                                revision,
                                _canonical_json(basis),
                                task["writes_json"],
                                task["reads_json"],
                                task["read_only"],
                                iso,
                                actual,
                            ),
                        )
                    conn.execute(
                        "UPDATE r6_tasks SET needs_recheck=0,recheck_reason='',updated_at=? "
                        "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        (iso, *key),
                    )
                    details.update(reviewed_seq=change_seq)
                seq = self._append_event(
                    conn,
                    *key,
                    action,
                    text,
                    actor_principal=pid,
                    actor_instance=inst,
                    actor_label=self._actor_label(principal),
                    run_id=actual,
                    detail=details,
                    now_ts=ts,
                    now_iso=iso,
                    mirror_workspace=True,
                )
                block = action == "record_change" and impact != "info"
                if block:
                    conn.execute("INSERT OR REPLACE INTO r7_reviews VALUES(?,?,?,?)", (*key, seq))
                    conn.execute(
                        "UPDATE r6_tasks SET needs_recheck=1,recheck_reason=?,updated_at=? "
                        "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        (text[:300], iso, *key),
                    )
                    conn.execute(
                        "UPDATE r6_runs SET input_changed=1,input_changed_reason=?,updated_at=? WHERE run_id=?",
                        (text[:300], iso, actual),
                    )
                result = dict(ok=True, event=action, seq=seq, cursor=f"c{seq}", review_required=block)
                self._store_receipt(conn, pid, inst, request_id, digest, result, iso)
                conn.commit()
            except R6Error as exc:
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": project, "task_id": task_id, "kind": action})
        return result
