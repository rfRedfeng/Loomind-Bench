"""Durable MCP orchestration. Each domain still owns its validation and commit."""

from __future__ import annotations

import json
import re
import time
import uuid
from threading import RLock

from .builder import BuilderError
from .datasets import DatasetStore, DatasetError, parse_dataset_id
from .db import iso_from_ts
from .r6_store import R6Error, _sha256, _canonical_json
from .r6_workflow import WorkflowError, diff_graphs, validate_workflow_id

VIEWS = ("ProjectArchitecture", "WorkflowGraph")
LOCK = RLock()


def check(result):
    if not result.get("ok"):
        raise R6Error(
            result.get("reason", "validation_failed"), result.get("status", 422), result.get("message", "")
        )
    return result


def delegate(svc, project, principal, agent, enabled):
    with svc.db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            svc._require_project(conn, project, principal, "manage")
            if not re.fullmatch(r"agent:[^\s*]{1,96}", agent):
                raise R6Error("named_agent_required", 422, "请指定独立的 agent:名称 凭据")
            if enabled:
                conn.execute(
                    "INSERT OR REPLACE INTO r7_delegations VALUES(?,?,?)",
                    (project, agent, svc._principal_id(principal)),
                )
            else:
                conn.execute("DELETE FROM r7_delegations WHERE project_slug=? AND agent=?", (project, agent))
            svc._append_event(
                conn,
                project,
                "",
                "",
                "delegation",
                ("委托 " if enabled else "撤销委托 ") + agent,
                actor_principal=svc._principal_id(principal),
            )
            conn.commit()
            return dict(ok=True, agent=agent, enabled=enabled)
        except R6Error as exc:
            return exc.as_dict()


def delegated(conn, svc, p, project):
    grant = conn.execute(
        "SELECT granted_by FROM r7_delegations WHERE project_slug=? AND agent=?", (project, p.principal_id)
    ).fetchone()
    return bool(grant and p.kind == "agent" and svc.r5 and svc.r5.get_scene_id() == "personal")


def can_append(old, graph):
    if not old:
        return True
    diff = diff_graphs(old, graph, [])
    new = set(diff["added_tasks"])
    return (
        bool(new)
        and not any(
            diff[k]
            for k in (
                "removed_tasks",
                "changed_tasks",
                "changed_edges",
                "removed_edges",
                "architecture_changed",
            )
        )
        and all(edge["to"] not in new and edge["from"] not in new for edge in graph["edges"])
        and all(old.get(k) == graph.get(k) for k in ("title", "timezone", "direction"))
    )


def panel_versions(svc, builder, p, project):
    """Only return visible source revisions. Revoked or deleted sources disappear."""
    result = {}
    with svc.db._connect() as conn:
        svc._require_project(conn, project, p, "read")
        apps = conn.execute(
            "SELECT app_id, id, registration_id FROM r7_bindings WHERE project_slug=? ORDER BY id", (project,)
        ).fetchall()
    for app, bid, version in apps:
        if not p.allows("read", "page:" + app):
            continue
        if app not in result:
            try:
                info = builder.discover(p, app)
                records = {}
                for src in info["sources"]:
                    if src.startswith("dataset.") and p.allows("read", src):
                        store = DatasetStore(builder.pages_dir.parent / "datasets")
                        records[src] = store.read(parse_dataset_id(src), limit=1, view="compact", principal=p)[
                            "dataset_revision"
                        ]
                result[app] = dict(config=info["config_revision"], records=records, bindings={})
            except (BuilderError, DatasetError):
                continue
        result[app]["bindings"][bid] = version
    return result


class Registration:
    def __init__(self, svc, builder, principal):
        self.svc, self.builder, self.p = svc, builder, principal
        self.pid = principal.principal_id

    def call(self, action, project, app, workflow, bindings, registration_id, request_id):
        try:
            with LOCK:
                if action in ("apply", "status"):
                    if app or workflow or bindings:
                        raise R6Error("immutable_plan", 409, "内容修改请重新预览")
                    return self.resume(action, registration_id, request_id, project)
                with self.svc.db._connect() as conn:
                    self.svc._require_project(conn, project, self.p, "read" if action == "discover" else "edit")
                    grant = delegated(conn, self.svc, self.p, project)
                if action == "discover":
                    return dict(
                        ok=True,
                        project=project,
                        delegated=grant,
                        views=VIEWS,
                        panels=panel_versions(self.svc, self.builder, self.p, project),
                        directory=self.svc.directory(project, self.p),
                        preview={
                            "app": "id + spec OR expected_revision + operations?",
                            "workflow": "id + expected_revision + graph OR changes? (loomind_workflow describe)",
                            "bindings": "[{id, type, workflow_id, revision?} OR {id,view_id,task_ref_field,workflow_id}]",
                        },
                        next="preview → apply(registration_id,request_id) → status(registration_id)",
                    )
                if action != "preview" or not (app or workflow):
                    raise R6Error("invalid_registration", 422)
                return self.preview(project, app, workflow, bindings, grant, request_id)
        except (R6Error, WorkflowError, BuilderError) as exc:
            return exc.as_dict()
        except (TypeError, ValueError, KeyError, AttributeError):
            return R6Error("invalid_registration", 422, "请按 discover 返回的格式填写").as_dict()

    def preview_app(self, app):
        if "spec" in app:
            return self.builder.preview(app["spec"], self.p)
        if "operations" in app:
            return self.builder.preview_patch(app["id"], app["expected_revision"], app["operations"], self.p)
        info = self.builder.discover(self.p, app["id"])
        if info["config_revision"] != app.get("expected_revision"):
            raise R6Error("revision_conflict", 409)
        return info

    def preview(self, project, app, wf, bindings, grant, request_id):
        if len(bindings) > 32 or ("changes" in wf and not wf["changes"]):
            raise R6Error("invalid_registration")
        if set(app) - {"id", "spec", "expected_revision", "operations"} or set(wf) - {
            "id",
            "expected_revision",
            "graph",
            "changes",
        }:
            raise R6Error("unknown_field", 422)
        if ("graph" in wf and "changes" in wf) or ("spec" in app and "operations" in app):
            raise R6Error("ambiguous_patch", 422)
        payload = dict(app=app, workflow=wf, bindings=bindings)
        digest = _sha256([project, payload])
        if request_id:
            prior = self.prior(request_id, digest)
            if prior:
                return prior
        rid = "reg-" + uuid.uuid4().hex
        expires = time.time() + 900
        parts = {}
        if wf:
            wid = validate_workflow_id(wf["id"])
            revision = wf.get("expected_revision", 0)
            if type(revision) is not int or revision < 0:
                raise R6Error("invalid_revision")
            if ("graph" in wf and not isinstance(wf["graph"], dict)) or (
                "changes" in wf and not isinstance(wf["changes"], list)
            ):
                raise R6Error("invalid_workflow")
            if "graph" in wf and revision:
                raise R6Error("patch_required", 409)
            if wf.get("graph", {}).get("activity") or any(
                c.get("op") == "activity" for c in wf.get("changes", [])
            ):
                raise R6Error("preview_activity_only", 422, "实际执行请使用 loomind_work")
            view = check(
                self.svc.preview_workflow(
                    project,
                    self.p,
                    graph=wf.get("graph"),
                    workflow_id=wid,
                    expected_revision=revision,
                    changes=wf.get("changes"),
                )
            )
            graph = {k: v for k, v in view["graph"].items() if k != "activity"}
            with self.svc.db._connect() as conn:
                old = self.svc._current_graph_dict(conn, project, wid)
                if old and revision == 0:
                    raise R6Error("revision_conflict", 409)
                ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT task_id FROM r6_runs WHERE project_slug=? AND workflow_id=? "
                        "AND ended_at='' AND expires_at>?",
                        (project, wid, time.time()),
                    )
                ]
            diff = diff_graphs(old, graph, ids)
            allowed = self.svc.is_human_approver(self.p, project, "approve_workflow") or (
                grant and can_append(old, graph)
            )
            parts["workflow"] = dict(
                id=wid,
                base=revision,
                state="preview",
                approval=not allowed,
                missing=view["incomplete_fields"],
                summary=view["summary"],
                impact={k: v for k, v in diff.items() if v and k != "preserved_runs"},
            )
            if view["incomplete_fields"]:
                raise R6Error("draft_incomplete", 422, missing=view["incomplete_fields"])
        if app:
            if "spec" not in app and not app.get("id"):
                raise R6Error("invalid_app_id")
            info = self.preview_app(app)
            aid = info["app_id"]
            if not self.p.allows("read", "page:" + aid):
                raise R6Error("forbidden", 403)
            if app.get("id", aid) != aid:
                raise R6Error("app_mismatch")
            parts["app"] = dict(
                id=aid,
                state="preview",
                permissions=info.get("permissions_required", []),
                compiled=info.get("compiled_digest"),
                plan_id=info.get("plan_id"),
            )
        if bindings:
            if not app or not wf or not self.p.allows("write", "page:" + aid):
                raise R6Error("binding_access_required", 403)
            seen = set()
            for b in bindings:
                if set(b) - {"id", "type", "workflow_id", "revision", "view_id", "task_ref_field"}:
                    raise R6Error("invalid_binding")
                if (
                    not re.fullmatch("[A-Za-z0-9_-]{1,64}", b["id"])
                    or b["id"] in seen
                    or b["workflow_id"] != wid
                ):
                    raise R6Error("invalid_binding")
                seen.add(b["id"])
                if b.get("type") in VIEWS and ("view_id" in b or "task_ref_field" in b):
                    raise R6Error("invalid_view")
                if b.get("type") not in VIEWS and not (
                    not b.get("type") and b.get("view_id") and b.get("task_ref_field")
                ):
                    raise R6Error("invalid_view")
                if "revision" in b:
                    if type(b["revision"]) is not int or not 1 <= b["revision"] <= revision:
                        raise R6Error("invalid_revision")
                    check(self.svc.get_workflow(project, wid, self.p, revision=b["revision"]))
            parts["bindings"] = dict(state="preview", ids=sorted(seen))
        receipt = dict(
            ok=True,
            registration_id=rid,
            plan_id=rid,
            project_slug=project,
            state="preview",
            parts=parts,
            expires_at=expires,
            next="apply",
        )
        with self.svc.db._connect() as conn:
            conn.execute(
                "INSERT INTO r7_registrations VALUES(?,?,?,?,?,?,?,?)",
                (
                    rid,
                    self.pid,
                    project,
                    request_id or None,
                    digest,
                    json.dumps(payload, ensure_ascii=False),
                    _canonical_json(receipt),
                    expires,
                ),
            )
        return receipt

    def prior(self, request_id, digest):
        with self.svc.db._connect() as conn:
            row = conn.execute(
                "SELECT digest,receipt FROM r7_registrations WHERE principal=? AND request_id=?",
                (self.pid, request_id),
            ).fetchone()
        if row and row["digest"] != digest:
            raise R6Error("request_id_conflict", 409)
        if row:
            prior = json.loads(row["receipt"])
            app = prior["parts"].get("app")
            if app and not self.p.allows("read", "page:" + app["id"]):
                raise R6Error("forbidden", 403)
            return prior
        return None

    def save(self, receipt):
        with self.svc.db._connect() as conn:
            conn.execute(
                "UPDATE r7_registrations SET receipt=? WHERE id=? AND principal=?",
                (_canonical_json(receipt), receipt["registration_id"], self.pid),
            )

    def publish_workflow(self, project, wf, part, rid):
        if not ("graph" in wf or "changes" in wf):
            data = check(self.svc.get_workflow(project, wf["id"], self.p))
            if data["revision"] != part["base"]:
                raise R6Error("revision_conflict", 409)
            part.update(state="published", revision=data["revision"])
            return
        params = dict(expected_revision=part["base"], request_id=rid + "-wf", instance_id=rid)
        if "changes" in wf:
            draft = self.svc.patch_workflow(project, wf["id"], wf["changes"], self.p, **params)
        else:
            draft = self.svc.propose_workflow(project, wf["id"], self.p, graph=wf["graph"], **params)
        part["draft_id"] = did = check(draft)["draft_id"]
        with self.svc.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.svc._require_project(conn, project, self.p, "edit")
            row = conn.execute("SELECT * FROM r6_workflow_drafts WHERE draft_id=?", (did,)).fetchone()
            if row["status"] == "rejected":
                raise R6Error("draft_rejected", 409)
            if row["status"] != "approved":
                old = self.svc._current_graph_dict(conn, project, wf["id"])
                graph = json.loads(row["graph_json"])
                self.svc._validate_cross_project_refs(conn, graph, self.p)
                human = self.svc.is_human_approver(self.p, project, "approve_workflow")
                if not human and not (delegated(conn, self.svc, self.p, project) and can_append(old, graph)):
                    part.update(state="pending", approval=True)
                    return
                ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT task_id FROM r6_runs WHERE project_slug=? AND workflow_id=? "
                        "AND ended_at='' AND expires_at>?",
                        (project, wf["id"], time.time()),
                    )
                ]
                if diff_graphs(old, graph, ids)["impacted_runs"] != part["impact"].get("impacted_runs", []):
                    raise R6Error("impact_changed", 409)
                now = time.time()
                self.svc._publish_draft_locked(
                    conn,
                    did,
                    self.pid,
                    self.svc._actor_label(self.p),
                    "统一登记" if human else "按项目委托发布",
                    now,
                    iso_from_ts(now),
                )
                conn.commit()
        part.update(state="published", revision=part["base"] + 1)
        self.svc.db._publish("r6_workflow", {"project_slug": project, "workflow_id": wf["id"]})

    def publish_app(self, app, part, receipt):
        if part.get("plan_id"):
            key = receipt["registration_id"] + "-app"
            try:
                info = self.builder.publish(part["plan_id"], key, self.p)
            except BuilderError as exc:
                if exc.reason not in ("plan_not_found", "plan_expired"):
                    raise
                preview = self.preview_app(app)
                if preview["compiled_digest"] != part["compiled"]:
                    raise R6Error("impact_changed", 409)
                part["plan_id"] = preview["plan_id"]
                self.save(receipt)
                info = self.builder.publish(part["plan_id"], key, self.p)
        else:
            info = self.preview_app(app)
        part.update(state="published", revision=info["config_revision"], route=info.get("route"))

    def bind(self, project, parts, bindings, rid):
        aid = parts["app"]["id"]
        info = self.builder.discover(self.p, aid)
        if info["config_revision"] != parts["app"]["revision"]:
            raise R6Error("revision_conflict", 409)
        if not self.p.allows("write", "page:" + aid):
            raise R6Error("forbidden", 403)
        with self.svc.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.svc._require_project(conn, project, self.p, "edit")
            wid = parts["workflow"]["id"]
            row = conn.execute(
                "SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                (project, wid),
            ).fetchone()
            if not row or row[0] != parts["workflow"]["revision"]:
                raise R6Error("revision_conflict", 409)
            for b in bindings:
                config = dict(b)
                if b.get("task_ref_field"):
                    view = next((v for v in info["views"] if v["id"] == b["view_id"]), None)
                    if not view or not view["source"].startswith("dataset."):
                        raise R6Error("invalid_task_view")
                    config["source"] = view["source"]
                    fields = DatasetStore(self.builder.pages_dir.parent / "datasets").describe(
                        parse_dataset_id(view["source"])
                    )["fields"]
                    if b["task_ref_field"] not in {field["id"] for field in fields}:
                        raise R6Error("unknown_task_field")
                old = conn.execute(
                    "SELECT * FROM r7_bindings WHERE app_id=? AND id=?", (aid, b["id"])
                ).fetchone()
                if old:
                    if old["project_slug"] != project or old["config"] != _canonical_json(config):
                        raise R6Error("binding_conflict", 409)
                    continue
                conn.execute(
                    "INSERT INTO r7_bindings VALUES(?,?,?,?,?,?)",
                    (aid, b["id"], project, wid, _canonical_json(config), rid),
                )
                self.svc._append_event(
                    conn, project, wid, "", "binding_added", b["id"], actor_principal=self.pid
                )
            conn.commit()
        parts["bindings"].update(state="published", revision=rid)
        self.svc.db._publish("r6_update", {"project_slug": project, "workflow_id": wid})

    def resume(self, action, rid, key, project):
        with self.svc.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM r7_registrations WHERE id=? AND principal=?", (rid, self.pid)
            ).fetchone()
            if not row or (project and project != row["project_slug"]):
                raise R6Error("registration_not_found", 404)
            project = row["project_slug"]
            self.svc._require_project(conn, project, self.p, "read" if action == "status" else "edit")
            receipt = json.loads(row["receipt"])
            parts = receipt["parts"]
            if "app" in parts and not self.p.allows("read", "page:" + parts["app"]["id"]):
                raise R6Error("forbidden", 403)
            if action == "status":
                if receipt["state"] == "pending":
                    draft = conn.execute(
                        "SELECT status FROM r6_workflow_drafts WHERE draft_id=?",
                        (parts["workflow"]["draft_id"],),
                    ).fetchone()
                    if draft and draft["status"] == "approved":
                        receipt.update(state="resumable", next="apply")
                    elif draft and draft["status"] == "rejected":
                        receipt.update(state="rejected", next="preview")
                return receipt
            if not key or (row["request_id"] and key != row["request_id"]):
                raise R6Error("request_id_conflict", 409)
            if not row["request_id"]:
                prior = self.prior(key, row["digest"])
                if prior:
                    return prior
                conn.execute("UPDATE r7_registrations SET request_id=? WHERE id=?", (key, rid))
            if receipt["state"] == "published":
                return receipt
            if receipt["state"] == "preview" and time.time() > row["expires"]:
                raise R6Error("preview_expired", 410)
            conn.commit()
        payload = json.loads(row["payload"])
        receipt.update(state="applying", ok=False, next="apply")
        self.save(receipt)
        for name in ("workflow", "app", "bindings"):
            part = parts.get(name)
            if not part or part["state"] == "published":
                continue
            part.pop("error", None)
            try:
                if name == "workflow":
                    self.publish_workflow(project, payload["workflow"], part, rid)
                elif name == "app":
                    self.publish_app(payload["app"], part, receipt)
                else:
                    self.bind(project, parts, payload["bindings"], rid)
            except (R6Error, BuilderError, DatasetError) as exc:
                part.update(state="failed", error=exc.reason)
            if part["state"] != "published":
                pending = part["state"] == "pending"
                for later in list(parts.values()):
                    if later.get("state") == "preview":
                        later.update(state="blocked")
                receipt.update(
                    state="pending" if pending else "partial",
                    ok=False,
                    next="approve draft then apply" if pending else "retry apply or preview updated inputs",
                )
                self.save(receipt)
                return receipt
            self.save(receipt)
        receipt.update(ok=True, state="published", next="status")
        self.save(receipt)
        return receipt
