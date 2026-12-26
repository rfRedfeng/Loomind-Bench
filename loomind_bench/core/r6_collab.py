"""R6.3–R6.5: task messages, controlled artifacts, submissions, handoffs, cross-project reuse, and UI views."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from loomind_bench.core.db import iso_from_ts
from .r7_work import WorkExtensions
from loomind_bench.core.r6_store import (
    ACTIVE_RUN_STATES,
    BUDGET_CHANGES_BYTES,
    BUDGET_INDEX_BYTES,
    BUDGET_START_PACK_BYTES,
    BUDGET_UNCHANGED_BYTES,
    R6Error,
    R6Store,
    _canonical_json,
    _json_load,
    _sha256,
    measure_utf8_bytes,
)
from loomind_bench.core.r6_workflow import export_mermaid_flowchart, parallel_batch, task_design

MESSAGE_KINDS = frozenset({"info", "help", "blocked", "delivery", "reply"})
ARTIFACT_KINDS = frozenset({"git", "r5_media", "r5_doc", "file", "url", "local_path", "report", "package"})
SAFE_UPLOAD_MIMES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "application/pdf": "pdf",
    "application/json": "json",
    "text/plain": "txt",
    "text/markdown": "md",
    "application/zip": "zip",
    "video/mp4": "mp4",
}
MAX_ARTIFACT_BYTES = 10 * 1024 * 1024
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def _upload_mime(name: str) -> str:
    suffix = Path(name).suffix.lower().lstrip(".")
    return next((mime for mime, ext in SAFE_UPLOAD_MIMES.items() if ext == suffix), "")


def _download_metadata(art: sqlite3.Row) -> Tuple[str, str]:
    # Older MCP uploads may only have an extension in their display label.
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", art["label"]).strip(" .") or art["artifact_id"]
    mime = art["mime"] or _upload_mime(name)
    ext = SAFE_UPLOAD_MIMES.get(mime, "bin")
    if not name.lower().endswith("." + ext):
        name += "." + ext
    return mime or "application/octet-stream", name


def _parse_cursor(cursor: str) -> Tuple[int, str]:
    """Parse cursor like `c17` or `v2:c17` into (seq, auth_version)."""
    raw = str(cursor or "").strip()
    if not raw:
        return 0, ""
    auth_v = ""
    if ":" in raw:
        left, raw = raw.split(":", 1)
        if left.startswith("v"):
            auth_v = left[1:]
    if raw.startswith("c"):
        raw = raw[1:]
    try:
        return max(0, int(raw)), auth_v
    except ValueError:
        return 0, auth_v


def _format_cursor(seq: int, auth_version: str = "") -> str:
    if auth_version:
        return f"v{auth_version}:c{int(seq)}"
    return f"c{int(seq)}"


def _tokenize_query(text: str) -> List[str]:
    cleaned = re.sub(r"[^\w\u4e00-\u9fa5]+", " ", (text or "").lower()).strip()
    if not cleaned:
        return []
    tokens: List[str] = []
    for part in cleaned.split():
        tokens.append(part)
        # Add CJK bigrams for deterministic Chinese keyword matching without external embeddings
        if any("\u4e00" <= ch <= "\u9fa5" for ch in part) and len(part) >= 2:
            for i in range(len(part) - 1):
                bg = part[i:i + 2]
                if bg not in tokens:
                    tokens.append(bg)
    return list(dict.fromkeys(tokens))


class R6Service(WorkExtensions, R6Store):
    """Unified R6 service combining R6.1–R6.5 operations."""

    # ── R6.3 Controlled Artifacts ───────────────────────────────────────

    def register_artifact(
        self, project_slug: str, principal: Any, *,
        label: str, kind: str = "report", version: str = "1",
        workflow_id: str = "", task_id: str = "",
        ref_uri: str = "", git_repo: str = "", git_commit: str = "",
        content_base64: str = "", filename: str = "", mime: str = "",
        note: str = "", by: str = "", artifact_id: str = "",
    ) -> Dict[str, Any]:
        """Register or upload a controlled artifact reference.

        - git: requires git_repo & git_commit => status='verified'
        - r5_media: references existing R5 evidence/media => checks existence
        - file/report/package with content_base64: stored safely under artifacts_dir
        - local_path: marked status='needs_upload' (never pretends verified!)
        - url without reachability check: marked status='unverified'
        """
        if kind not in ARTIFACT_KINDS:
            return R6Error("invalid_artifact_kind", 422, f"不支持的产物类型: {kind!r}").as_dict()
        clean_label = (label or "").strip()[:200]
        if not clean_label:
            return R6Error("validation_failed", 422, "产物名称 label 必填").as_dict()

        pid = self._principal_id(principal)
        actor = self._actor_label(principal, by)
        now_iso = iso_from_ts()
        art_id = (artifact_id or "").strip()[:64] or f"art-{uuid.uuid4().hex[:10]}"
        if not _SAFE_NAME_RE.match(art_id):
            return R6Error("validation_failed", 422, "artifact_id 格式非法").as_dict()

        storage_name = ""
        size_bytes = 0
        sha256_hex = ""
        status = "verified"
        eff_mime = (mime or "").strip().lower()

        if kind == "git":
            if not git_repo.strip() or not git_commit.strip():
                return R6Error("validation_failed", 422, "git 产物必须提供 git_repo 和 git_commit").as_dict()
            ref_uri = ref_uri or f"git://{git_repo.strip()}@{git_commit.strip()}"
            sha256_hex = hashlib.sha256(ref_uri.encode("utf-8")).hexdigest()
        elif kind == "local_path":
            # Local-only paths are NOT accessible to other agents or the user's browser!
            status = "needs_upload"
        elif kind == "url":
            if not ref_uri.startswith(("http://", "https://")):
                return R6Error("validation_failed", 422, "url 必须以 http:// 或 https:// 开头").as_dict()
            status = "unverified"
        elif content_base64:
            eff_mime = eff_mime or _upload_mime(filename) or _upload_mime(clean_label)
            if eff_mime and eff_mime not in SAFE_UPLOAD_MIMES:
                return R6Error("unsupported_media_type", 422, f"不支持的文件类型: {eff_mime}").as_dict()
            try:
                raw = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError):
                return R6Error("invalid_base64", 422, "文件内容 base64 解码失败").as_dict()
            if len(raw) > MAX_ARTIFACT_BYTES:
                return R6Error("artifact_too_large", 422, f"文件大小 {len(raw)} 超过上限 {MAX_ARTIFACT_BYTES}").as_dict()
            ext = SAFE_UPLOAD_MIMES.get(eff_mime, "bin")
            storage_name = f"{art_id}-v{re.sub(r'[^A-Za-z0-9._-]', '_', str(version))}.{ext}"
            target = (self.artifacts_dir / storage_name).resolve()
            if target.parent != self.artifacts_dir.resolve():
                return R6Error("invalid_path", 422, "非法文件名").as_dict()
            size_bytes = len(raw)
            sha256_hex = hashlib.sha256(raw).hexdigest()
            ref_uri = f"/api/v1/r6/artifacts/{art_id}/download"
            status = "verified"
        elif kind == "r5_media":
            if not ref_uri.strip():
                return R6Error("validation_failed", 422, "r5_media 必须提供媒体文件名 ref_uri").as_dict()
            media_name = ref_uri.strip().split("/")[-1]
            if not _SAFE_NAME_RE.match(media_name):
                return R6Error("validation_failed", 422, "非法媒体文件名").as_dict()
            status = "verified" if (self.instance_dir / "r5" / "media" / media_name).is_file() else "needs_upload"
            ref_uri = f"/api/v1/r5/media/{media_name}"
        elif kind == "r5_doc":
            doc_ref = ref_uri.strip().split("/")[-1]
            if not doc_ref or not _SAFE_NAME_RE.match(doc_ref):
                return R6Error("validation_failed", 422, "r5_doc 必须提供合法文档 ID").as_dict()
            ref_uri = f"/projects/{project_slug}/review/{doc_ref}"
        elif not ref_uri.strip():
            status = "needs_upload"

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "edit")
                if kind == "r5_doc":
                    doc_id = ref_uri.rsplit("/", 1)[-1]
                    has_docs = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r5_docs'").fetchone()
                    if has_docs:
                        doc_row = conn.execute(
                            "SELECT id FROM r5_docs WHERE id=? AND project_slug=?", (doc_id, project_slug)
                        ).fetchone()
                        if doc_row is None:
                            raise R6Error("record_not_found", 404, "引用的 R5 文档不存在或不属于该项目")
                    else:
                        status = "needs_upload"
                existing = conn.execute("SELECT * FROM r6_artifacts WHERE artifact_id=?", (art_id,)).fetchone()
                if existing is not None and existing["project_slug"] != project_slug:
                    raise R6Error("artifact_conflict", 409, "产物标识不可用")
                if storage_name:
                    if (existing and existing["storage_name"] and existing["version"] == str(version)
                            and existing["sha256"] != sha256_hex):
                        raise R6Error("artifact_conflict", 409, "内容已改变，请使用新版本")
                    target.write_bytes(raw)
                if existing is not None:
                    # Version bump: mark reuse links referencing older version as superseded!
                    old_ver = existing["version"]
                    conn.execute(
                        "UPDATE r6_artifacts SET label=?, kind=?, version=?, ref_uri=?, storage_name=?, mime=?, "
                        "size_bytes=?, sha256=?, git_repo=?, git_commit=?, status=?, note=?, revoked=0, created_at=? "
                        "WHERE artifact_id=? AND project_slug=?",
                        (clean_label, kind, str(version), ref_uri, storage_name, eff_mime, size_bytes,
                         sha256_hex, git_repo.strip(), git_commit.strip(), status, note.strip()[:500],
                         now_iso, art_id, project_slug),
                    )
                    if str(version) != old_ver:
                        self._flag_downstream_reuse_change(conn, project_slug, art_id, old_ver, str(version), "upgraded", now_iso)
                else:
                    conn.execute(
                        "INSERT INTO r6_artifacts(artifact_id, project_slug, workflow_id, task_id, kind, label, version, "
                        "ref_uri, storage_name, mime, size_bytes, sha256, git_repo, git_commit, status, note, created_by, created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (art_id, project_slug, workflow_id, task_id, kind, clean_label, str(version),
                         ref_uri, storage_name, eff_mime, size_bytes, sha256_hex,
                         git_repo.strip(), git_commit.strip(), status, note.strip()[:500], pid, now_iso),
                    )
                row = conn.execute("SELECT * FROM r6_artifacts WHERE artifact_id=?", (art_id,)).fetchone()
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self.db._publish("r6_update", {"project_slug": project_slug, "artifact_id": art_id, "kind": "artifact"})
        return {"ok": True, "artifact": dict(row)}

    def revoke_artifact(self, project_slug: str, artifact_id: str, principal: Any, *, reason: str = "") -> Dict[str, Any]:
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "read")
                if not self.is_human_approver(principal, project_slug, "manage"):
                    raise R6Error("forbidden", 403, "撤销产物需要项目管理者权限")
                art = conn.execute(
                    "SELECT * FROM r6_artifacts WHERE artifact_id=? AND project_slug=?",
                    (artifact_id, project_slug),
                ).fetchone()
                if art is None:
                    raise R6Error("record_not_found", 404, "产物不存在")
                conn.execute("UPDATE r6_artifacts SET revoked=1, status='revoked', note=? WHERE artifact_id=?",
                             (reason.strip()[:500] or art["note"], artifact_id))
                impacted = self._flag_downstream_reuse_change(
                    conn, project_slug, artifact_id, art["version"], "", "revoked", now_iso
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": project_slug, "artifact_id": artifact_id, "kind": "artifact_revoked"})
        return {"ok": True, "artifact_id": artifact_id, "revoked": True, "impacted_tasks": impacted}

    def get_artifact_download(self, artifact_id: str, principal: Any, *, version: str = "") -> Tuple[Path, str, str]:
        with self.db._connect() as conn:
            art = conn.execute("SELECT * FROM r6_artifacts WHERE artifact_id=?", (artifact_id,)).fetchone()
            if art is None or art["revoked"]:
                raise R6Error("record_not_found", 404, "产物不存在或已撤销")
            self._require_project(conn, art["project_slug"], principal, "read")
            if version and version != art["version"]:
                raise R6Error("artifact_changed", 409, "该版本已被替换，请重新核对提交")
            if not art["storage_name"]:
                raise R6Error("needs_upload", 404, "产物尚未上传受控文件")
            path = (self.artifacts_dir / art["storage_name"]).resolve()
            if path.parent != self.artifacts_dir.resolve() or not path.is_file():
                raise R6Error("record_not_found", 404, "产物文件缺失")
            return path, *_download_metadata(art)

    def _flag_downstream_reuse_change(
        self, conn: sqlite3.Connection, source_project: str, artifact_id: str,
        old_version: str, new_version: str, kind: str, now_iso: str,
    ) -> List[Dict[str, str]]:
        """Mark reuse links & downstream tasks pending review without silently switching pinned versions."""
        impacted: List[Dict[str, str]] = []
        reason = (
            f"引用产物 {artifact_id} 已撤销" if kind == "revoked"
            else f"引用产物 {artifact_id} 已从 v{old_version} 更新至 v{new_version}（当前仍固定旧版本，待复核）"
        )
        new_status = "revoked" if kind == "revoked" else "superseded"
        links = conn.execute(
            "SELECT * FROM r6_reuse_links WHERE source_project=? AND source_artifact_id=? AND status='confirmed'",
            (source_project, artifact_id),
        ).fetchall()
        for link in links:
            conn.execute(
                "UPDATE r6_reuse_links SET status=?, review_note=?, updated_at=? WHERE relation_id=?",
                (new_status, reason, now_iso, link["relation_id"]),
            )
            if link["target_project"] and link["target_task"]:
                conn.execute(
                    "UPDATE r6_tasks SET needs_recheck=1, recheck_reason=?, updated_at=? "
                    "WHERE project_slug=? AND task_id=? AND (?='' OR workflow_id=?)",
                    (reason, now_iso, link["target_project"], link["target_task"],
                     link["target_workflow"], link["target_workflow"]),
                )
                impacted.append({
                    "project_slug": link["target_project"],
                    "workflow_id": link["target_workflow"],
                    "task_id": link["target_task"],
                    "reason": reason,
                })
        # Also scan tasks pinning this artifact in inputs_json directly
        for task in conn.execute("SELECT project_slug, workflow_id, task_id, inputs_json FROM r6_tasks"):
            inputs = _json_load(task["inputs_json"], [])
            matched = any(
                inp.get("project") == source_project and inp.get("artifact_id") == artifact_id
                and (not inp.get("version") or str(inp["version"]) == str(old_version))
                for inp in inputs
            )
            if matched:
                conn.execute(
                    "UPDATE r6_tasks SET needs_recheck=1, recheck_reason=?, updated_at=? "
                    "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (reason, now_iso, task["project_slug"], task["workflow_id"], task["task_id"]),
                )
                entry = {
                    "project_slug": task["project_slug"],
                    "workflow_id": task["workflow_id"],
                    "task_id": task["task_id"],
                    "reason": reason,
                }
                if entry not in impacted:
                    impacted.append(entry)
        for dst in impacted:
            for row in conn.execute("SELECT workflow_id FROM r6_tasks WHERE project_slug=? AND task_id=? "
                                    "AND (?='' OR workflow_id=?)", (dst["project_slug"], dst["task_id"],
                                                                  dst["workflow_id"], dst["workflow_id"])):
                self._require_recheck(conn, dst["project_slug"], row[0], dst["task_id"], reason, now_iso)
        return impacted

    # ── R6.3 Submissions, Verify/Accept/Return & Handoffs ───────────────

    def _create_handoffs_locked(
        self, conn: sqlite3.Connection, sub_row: sqlite3.Row, now_ts: float, now_iso: str,
    ) -> List[Dict[str, Any]]:
        """Create idempotent handoff records for outgoing DAG edges whose requires gate is now met."""
        project_slug = sub_row["project_slug"]
        workflow_id = sub_row["workflow_id"]
        task_id = sub_row["task_id"]
        edges = conn.execute(
            "SELECT * FROM r6_edges WHERE project_slug=? AND workflow_id=? AND from_task=?",
            (project_slug, workflow_id, task_id),
        ).fetchall()
        created: List[Dict[str, Any]] = []
        outputs_map = _json_load(sub_row["outputs_json"], {})

        for edge in edges:
            sat, missing, avail = self._edge_satisfaction(conn, project_slug, workflow_id, edge)
            if not sat:
                continue
            target_task = edge["to_task"]
            dedup_key = _sha256({
                "src": f"{project_slug}/{workflow_id}/{task_id}",
                "dst": f"{project_slug}/{workflow_id}/{target_task}",
                "sub": sub_row["submission_id"],
                "inputs": avail,
            })
            existing = conn.execute("SELECT * FROM r6_handoffs WHERE dedup_key=?", (dedup_key,)).fetchone()
            if existing is not None:
                continue
            handoff_id = f"H-{uuid.uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO r6_handoffs(handoff_id, dedup_key, source_project, source_workflow, source_task, "
                "source_submission_id, source_version, target_project, target_workflow, target_task, summary, "
                "inputs_json, limitations, status, created_at, created_ts) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'available', ?, ?)",
                (handoff_id, dedup_key, project_slug, workflow_id, task_id,
                 sub_row["submission_id"], f"v{sub_row['workflow_revision']}",
                 project_slug, workflow_id, target_task,
                 sub_row["summary"][:500], _canonical_json(avail),
                 "; ".join(_json_load(sub_row["untested_json"], []))[:400],
                 now_iso, now_ts),
            )
            self._append_event(
                conn, project_slug, workflow_id, target_task, "handoff_available",
                f"来自 {task_id} 的交接 {handoff_id} 可接收",
                detail={"handoff_id": handoff_id, "from_task": task_id, "inputs": avail},
                now_ts=now_ts, now_iso=now_iso,
            )
            created.append({
                "handoff_id": handoff_id, "from_task": task_id, "to_task": target_task,
                "inputs": avail, "status": "available",
            })
        return created

    def _delivery_state(self, conn, source, handoffs, principal, ts):
        targets = list(dict.fromkeys(h["to_task"] for h in handoffs))
        ready = [t for t in targets if self._candidate(conn, source["project_slug"], source["workflow_id"], t, principal, ts)]
        return {"handoff_available": targets, "unlocked": ready, "ready": ready}

    def _candidate(self, conn, project, workflow, task, principal, ts):
        row = conn.execute("SELECT status,needs_recheck FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
                           (project, workflow, task)).fetchone()
        if not self.can(principal,project,"edit") or not row or row["needs_recheck"] or row["status"] not in ("open", "returned"):
            return False
        pf = self._preflight_locked(conn, project, workflow, task, principal, "", ts)
        return pf["state"] == "ready" and not pf.get("warnings")

    def submit_task(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", run_id: str = "", instance_id: str = "", lease_epoch: Optional[int] = None,
        summary: str, changes_summary: str = "", outputs: Optional[Dict[str, Any]] = None,
        artifacts: Optional[Sequence[Dict[str, Any]]] = None,
        verification_evidence: str = "", mark_verified: bool = False,
        untested: Optional[Sequence[str]] = None, risks: Optional[Sequence[str]] = None,
        next_action: str = "", target_tasks: Optional[Sequence[str]] = None,
        by: str = "", request_id: str = "", release_after: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Submit concrete results bound to run_id & lease_epoch. Triggers handoffs ONLY when gate satisfied."""
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        out_map = dict(outputs or {})
        art_list = list(artifacts or [])
        req_hash = _sha256({
            "op": "submit", "project": project_slug, "wf": workflow_id, "task": task_id,
            "run_id": run_id, "summary": summary, "outputs": out_map, "artifacts": art_list,
            "mark_verified": bool(mark_verified),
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
                if run["input_changed"]:
                    raise R6Error("input_changed_pause", 409,
                                  "上游输入或工作流已变化，请先核对新版本后再提交")

                pending = conn.execute("SELECT 1 FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?",
                                       (project_slug, run["workflow_id"], run["task_id"])).fetchone()
                if pending or any(not gate["met"] for gate in self._task_gates(conn,project_slug,run["workflow_id"],run["task_id"])):
                    raise R6Error("input_changed_pause",409,"请复核最新输入")

                # Check artifact references are valid and belong to authorized projects
                for item in art_list:
                    aid = str(item.get("artifact_id") or "").strip()
                    if aid:
                        art = conn.execute("SELECT * FROM r6_artifacts WHERE artifact_id=?", (aid,)).fetchone()
                        if art is None or art["revoked"] or not self.can(principal, art["project_slug"], "read"):
                            raise R6Error("artifact_missing", 422, f"引用的产物 {aid} 不存在或已撤销")

                # Only human approvers or runs with explicit verification_evidence may mark verified
                ver_status = "submitted"
                ver_by = ""
                ver_at = ""
                if mark_verified:
                    if not verification_evidence.strip():
                        raise R6Error("validation_failed", 422, "标记 verified 必须附验证依据")
                    ver_status = "verified"
                    ver_by = pid
                    ver_at = iso

                # Supersede previous active submission on this task (without erasing history!)
                sub_id = f"sub-{uuid.uuid4().hex[:10]}"
                old_subs = conn.execute(
                    "SELECT submission_id FROM r6_submissions WHERE project_slug=? AND workflow_id=? "
                    "AND task_id=? AND superseded_by=''",
                    (project_slug, run["workflow_id"], run["task_id"]),
                ).fetchall()
                for os_row in old_subs:
                    conn.execute("UPDATE r6_submissions SET superseded_by=? WHERE submission_id=?",
                                 (sub_id, os_row["submission_id"]))

                conn.execute(
                    "INSERT INTO r6_submissions(submission_id, project_slug, workflow_id, task_id, run_id, lease_epoch, "
                    "workflow_revision, summary, changes_summary, outputs_json, artifacts_json, verification_status, "
                    "verification_evidence, verified_by, verified_at, accepted_status, untested_json, risks_json, "
                    "next_action, target_tasks_json, submitted_by, submitted_instance, request_id, created_at, created_ts) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?,?,?,?,?,?,?,?,?)",
                    (sub_id, project_slug, run["workflow_id"], run["task_id"], run["run_id"], int(run["lease_epoch"]),
                     int(run["workflow_revision"]), summary.strip()[:1000], changes_summary.strip()[:2000],
                     _canonical_json(out_map), _canonical_json(art_list),
                     ver_status, verification_evidence.strip()[:2000], ver_by, ver_at,
                     _canonical_json(list(untested or [])), _canonical_json(list(risks or [])),
                     next_action.strip()[:500], _canonical_json(list(target_tasks or [])),
                     pid, inst, request_id, iso, ts),
                )
                conn.execute(
                    "UPDATE r6_tasks SET last_submission_id=?, status=?, updated_at=? "
                    "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (sub_id, "verified" if ver_status == "verified" else "submitted", iso,
                     project_slug, run["workflow_id"], run["task_id"]),
                )

                # If replacing a prior submission, flag downstream tasks that already acked or are running!
                if old_subs:
                    edges = conn.execute(
                        "SELECT to_task FROM r6_edges WHERE project_slug=? AND workflow_id=? AND from_task=?",
                        (project_slug, run["workflow_id"], run["task_id"]),
                    ).fetchall()
                    for edge in edges:
                        used = conn.execute(
                            "SELECT 1 FROM r6_handoffs h JOIN r6_submissions s ON h.source_submission_id=s.submission_id "
                            "WHERE s.superseded_by=? AND h.target_task=? AND (h.status='accepted' OR EXISTS "
                            "(SELECT 1 FROM r6_runs r WHERE r.project_slug=h.target_project AND r.workflow_id=h.target_workflow "
                            "AND r.task_id=h.target_task AND r.started_ts>=h.created_ts))",
                            (sub_id, edge["to_task"])).fetchone()
                        if not used:
                            continue
                        self._require_recheck(conn, project_slug, run["workflow_id"], edge["to_task"],
                                              f"上游 {run['task_id']} 提交版本已变更至 {sub_id}", iso)

                sub_row = conn.execute("SELECT * FROM r6_submissions WHERE submission_id=?", (sub_id,)).fetchone()
                handoffs = self._create_handoffs_locked(conn, sub_row, ts, iso)

                # Compute what outgoing outputs are still missing
                missing_out: List[str] = []
                for edge in conn.execute(
                    "SELECT * FROM r6_edges WHERE project_slug=? AND workflow_id=? AND from_task=?",
                    (project_slug, run["workflow_id"], run["task_id"]),
                ):
                    sat, miss, _ = self._edge_satisfaction(conn, project_slug, run["workflow_id"], edge)
                    if not sat:
                        missing_out.extend(m for m in miss if m not in missing_out)

                if release_after:
                    self._close_interval(conn, run, ts)
                    conn.execute("UPDATE r6_runs SET status='submitted', liveness='ended', ended_at=?, ended_ts=?, updated_at=? WHERE run_id=?",
                                 (iso, ts, iso, run["run_id"]))

                delivery = self._delivery_state(conn, run, handoffs, principal, ts)
                seq = self._append_event(
                    conn, project_slug, run["workflow_id"], run["task_id"], "submit",
                    f"提交 {run['task_id']}（{ver_status}）：{summary.strip()[:100]}",
                    run_id=run["run_id"], lease_epoch=run["lease_epoch"],
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"submission_id": sub_id, **delivery, "missing": missing_out},
                    now_ts=ts, now_iso=iso, mirror_workspace=True,
                )
                result = {
                    "ok": True,
                    "submission_id": sub_id,
                    "task_id": run["task_id"],
                    "verification_status": ver_status,
                    "submitted": list(out_map.keys()),
                    "missing": missing_out,
                    **delivery,
                    "handoffs": handoffs,
                    "cursor": f"c{seq}",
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
        self.db._publish("r6_submission", {"project_slug": project_slug, "task_id": run["task_id"], "submission_id": sub_id})
        return result

    def verify_submission(
        self, submission_id: str, principal: Any, *, evidence: str, by: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        actor = self._actor_label(principal, by)
        if not evidence.strip():
            return R6Error("validation_failed", 422, "验证必须填写可核对依据").as_dict()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                sub = conn.execute("SELECT * FROM r6_submissions WHERE submission_id=?", (submission_id,)).fetchone()
                if sub is None:
                    raise R6Error("record_not_found", 404, "提交记录不存在")
                self._require_project(conn, sub["project_slug"], principal, "work")
                self._locate_task(conn, sub["project_slug"], sub["task_id"], sub["workflow_id"])
                if conn.execute("SELECT 1 FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?",
                                (sub["project_slug"], sub["workflow_id"], sub["task_id"])).fetchone():
                    raise R6Error("review_required",409,"请先确认最新依据")
                if sub["superseded_by"] or sub["accepted_status"] == "returned":
                    raise R6Error("stale_submission",409,"请读取最新成果")
                conn.execute(
                    "UPDATE r6_submissions SET verification_status='verified', verification_evidence=?, verified_by=?, verified_at=? "
                    "WHERE submission_id=?",
                    (evidence.strip()[:2000], pid, iso, submission_id),
                )
                conn.execute(
                    "UPDATE r6_tasks SET status='verified', updated_at=? WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (iso, sub["project_slug"], sub["workflow_id"], sub["task_id"]),
                )
                fresh = conn.execute("SELECT * FROM r6_submissions WHERE submission_id=?", (submission_id,)).fetchone()
                handoffs = self._create_handoffs_locked(conn, fresh, ts, iso)
                delivery = self._delivery_state(conn, sub, handoffs, principal, ts)
                seq = self._append_event(
                    conn, sub["project_slug"], sub["workflow_id"], sub["task_id"], "verified",
                    f"{sub['task_id']} 验证通过",
                    run_id=sub["run_id"], lease_epoch=sub["lease_epoch"],
                    actor_principal=pid, actor_label=actor,
                    detail={"submission_id": submission_id, **delivery},
                    now_ts=ts, now_iso=iso, mirror_workspace=True,
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": sub["project_slug"], "task_id": sub["task_id"], "kind": "verified"})
        return {"ok": True, "submission_id": submission_id, "verification_status": "verified",
                **delivery, "handoffs": handoffs, "cursor": f"c{seq}"}

    def accept_submission(
        self, submission_id: str, decision: str, principal: Any, *, note: str = "", by: str = "",
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Human acceptance or return gate. Restricted agents CANNOT accept/return their own submissions."""
        if decision not in {"accepted", "returned"}:
            return R6Error("validation_failed", 422, "decision 必须是 accepted 或 returned").as_dict()
        if decision == "returned" and not note.strip():
            return R6Error("validation_failed", 422, "退回返工必须填写原因").as_dict()
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        actor = self._actor_label(principal, by)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                sub = conn.execute("SELECT * FROM r6_submissions WHERE submission_id=?", (submission_id,)).fetchone()
                if sub is None:
                    raise R6Error("record_not_found", 404, "提交记录不存在")
                self._require_project(conn, sub["project_slug"], principal, "read")
                self._locate_task(conn, sub["project_slug"], sub["task_id"], sub["workflow_id"])
                if not self.is_human_approver(principal, sub["project_slug"], "accept"):
                    raise R6Error("human_acceptance_required", 403, "受限 Agent 不能代签人工验收或退回")
                conn.execute(
                    "UPDATE r6_submissions SET accepted_status=?, accepted_by=?, accepted_at=?, acceptance_note=? "
                    "WHERE submission_id=?",
                    (decision, pid, iso, note.strip()[:1000], submission_id),
                )
                if decision == "accepted" and conn.execute(
                    "SELECT 1 FROM r7_reviews WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (sub["project_slug"], sub["workflow_id"], sub["task_id"])).fetchone():
                    raise R6Error("review_required",409,"请先确认最新依据")
                if sub["superseded_by"] or (decision == "accepted" and sub["accepted_status"] == "returned"):
                    raise R6Error("stale_submission",409,"请读取最新成果")
                if decision == "accepted":
                    conn.execute(
                        "UPDATE r6_tasks SET status='accepted', updated_at=? WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        (iso, sub["project_slug"], sub["workflow_id"], sub["task_id"]),
                    )
                    fresh = conn.execute("SELECT * FROM r6_submissions WHERE submission_id=?", (submission_id,)).fetchone()
                    handoffs = self._create_handoffs_locked(conn, fresh, ts, iso)
                else:
                    handoffs = []
                    conn.execute(
                        "UPDATE r6_tasks SET status='returned', needs_recheck=1, recheck_reason=?, updated_at=? "
                        "WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        (f"验收退回：{note.strip()[:200]}", iso, sub["project_slug"], sub["workflow_id"], sub["task_id"]),
                    )
                    # Notify downstream tasks that upstream was returned
                    for edge in conn.execute(
                        "SELECT to_task FROM r6_edges WHERE project_slug=? AND workflow_id=? AND from_task=?",
                        (sub["project_slug"], sub["workflow_id"], sub["task_id"]),
                    ):
                        used = conn.execute("SELECT 1 FROM r6_handoffs h WHERE h.source_submission_id=? AND h.target_task=? "
                                            "AND (h.status='accepted' OR EXISTS (SELECT 1 FROM r6_runs r "
                                            "WHERE r.project_slug=h.target_project AND r.workflow_id=h.target_workflow "
                                            "AND r.task_id=h.target_task AND r.started_ts>=h.created_ts))",
                                            (submission_id,edge["to_task"])).fetchone()
                        if used:
                            self._require_recheck(conn, sub["project_slug"], sub["workflow_id"], edge["to_task"],
                                                  f"前置任务 {sub['task_id']} 被退回返工：{note.strip()[:120]}", iso)
                delivery = self._delivery_state(conn, sub, handoffs, principal, ts)
                seq = self._append_event(
                    conn, sub["project_slug"], sub["workflow_id"], sub["task_id"],
                    "accepted" if decision == "accepted" else "returned",
                    f"{sub['task_id']} {'验收通过' if decision == 'accepted' else '退回返工'}",
                    run_id=sub["run_id"], lease_epoch=sub["lease_epoch"],
                    actor_principal=pid, actor_label=actor,
                    detail={"submission_id": submission_id, "note": note, **delivery},
                    now_ts=ts, now_iso=iso, mirror_workspace=True,
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": sub["project_slug"], "task_id": sub["task_id"], "kind": decision})
        return {
            "ok": True, "submission_id": submission_id, "accepted_status": decision,
            **delivery, "handoffs": handoffs, "cursor": f"c{seq}",
        }

    def acknowledge_handoff(
        self, handoff_id: str, target_task: str, principal: Any, *,
        instance_id: str = "", run_id: str = "", note: str = "", by: str = "", request_id: str = "",
    ) -> Dict[str, Any]:
        """Idempotently acknowledge a handoff and pin input versions for the downstream task."""
        iso = iso_from_ts()
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                hf = conn.execute("SELECT * FROM r6_handoffs WHERE handoff_id=?", (handoff_id,)).fetchone()
                if hf is None:
                    raise R6Error("handoff_not_found", 404, "交接记录不存在")
                self._require_project(conn, hf["target_project"], principal, "work")
                if not self.can(principal, hf["source_project"], "read"):
                    raise R6Error("forbidden", 403, "源项目权限已撤回，无法读取交接输入")
                eff_target = target_task or hf["target_task"]
                if eff_target != hf["target_task"]:
                    raise R6Error("handoff_mismatch",409,"目标任务不匹配")
                if conn.execute("SELECT 1 FROM r6_submissions WHERE submission_id=? "
                                "AND (superseded_by!='' OR accepted_status='returned')",(hf["source_submission_id"],)).fetchone():
                    raise R6Error("stale_handoff",409,"请读取最新交接")
                existing = conn.execute(
                    "SELECT * FROM r6_handoff_acks WHERE handoff_id=? AND target_project=? AND target_workflow=? AND target_task=?",
                    (handoff_id, hf["target_project"], hf["target_workflow"], eff_target),
                ).fetchone()
                if existing is not None:
                    conn.execute("COMMIT")
                    return {"ok": True, "duplicate": True, "ack": dict(existing)}
                conn.execute(
                    "INSERT INTO r6_handoff_acks(handoff_id, target_project, target_workflow, target_task, run_id, "
                    "acked_by, acked_instance, pinned_inputs_json, note, acked_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (handoff_id, hf["target_project"], hf["target_workflow"], eff_target, run_id,
                     pid, inst, hf["inputs_json"], note.strip()[:500], iso),
                )
                conn.execute("UPDATE r6_handoffs SET status='accepted' WHERE handoff_id=?", (handoff_id,))
                seq = self._append_event(
                    conn, hf["target_project"], hf["target_workflow"], eff_target, "handoff_acked",
                    f"{actor} 已接收交接 {handoff_id}",
                    run_id=run_id, actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"handoff_id": handoff_id, "inputs": _json_load(hf["inputs_json"], [])},
                    now_iso=iso,
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": hf["target_project"], "task_id": eff_target, "kind": "handoff_acked"})
        return {
            "ok": True, "duplicate": False, "handoff_id": handoff_id,
            "target_task": eff_target, "pinned_inputs": _json_load(hf["inputs_json"], []),
            "cursor": f"c{seq}",
        }

    # ── R6.3 Task Messages & Incremental Changes ────────────────────────

    def send_message(
        self, project_slug: str, to_task: str, body: str, principal: Any, *,
        workflow_id: str = "", from_task: str = "", kind: str = "info",
        dependency_ref: str = "", basis_version: str = "", expected_action: str = "",
        refs: Optional[Sequence[Dict[str, Any]]] = None, reply_to: str = "",
        instance_id: str = "", by: str = "", request_id: str = "",
    ) -> Dict[str, Any]:
        if kind not in MESSAGE_KINDS:
            return R6Error("invalid_message_kind", 422, f"不支持的消息类型: {kind!r}").as_dict()
        clean_body = (body or "").strip()[:2000]
        if not clean_body:
            return R6Error("validation_failed", 422, "留言内容不能为空").as_dict()
        ts = time.time()
        iso = iso_from_ts(ts)
        pid = self._principal_id(principal)
        inst = self._instance_id(principal, instance_id)
        actor = self._actor_label(principal, by)
        req_hash = _sha256({
            "op": "msg", "project": project_slug, "wf": workflow_id,
            "from": from_task, "to": to_task, "kind": kind, "body": clean_body, "reply_to": reply_to,
        })
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "comment")
                prior = self._check_receipt(conn, pid, inst, request_id, req_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                wf_id, _ = self._locate_task(conn, project_slug, to_task, workflow_id, create_adhoc=True, now_iso=iso)
                msg_id = f"msg-{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO r6_messages(message_id, project_slug, workflow_id, from_task, to_task, to_project, "
                    "kind, dependency_ref, basis_version, body, expected_action, refs_json, sender_principal, "
                    "sender_instance, sender_label, status, reply_to, created_at, created_ts) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'unread', ?,?,?)",
                    (msg_id, project_slug, wf_id, from_task.strip(), to_task.strip(), project_slug,
                     kind, dependency_ref.strip(), basis_version.strip(), clean_body,
                     expected_action.strip()[:300], _canonical_json(list(refs or [])),
                     pid, inst, actor, reply_to.strip(), iso, ts),
                )
                seq = self._append_event(
                    conn, project_slug, wf_id, to_task.strip(), "message",
                    f"{from_task or actor} → {to_task}：{clean_body[:80]}",
                    actor_principal=pid, actor_instance=inst, actor_label=actor,
                    detail={"message_id": msg_id, "kind": kind, "from_task": from_task},
                    now_ts=ts, now_iso=iso,
                )
                result = {
                    "ok": True, "message_id": msg_id, "project_slug": project_slug,
                    "workflow_id": wf_id, "to_task": to_task, "kind": kind, "status": "unread",
                    "cursor": f"c{seq}", "duplicate": False,
                }
                self._store_receipt(conn, pid, inst, request_id, req_hash, result, iso)
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_message", {"project_slug": project_slug, "to_task": to_task, "message_id": msg_id})
        return result

    def mark_message_status(self, message_id: str, status: str, principal: Any) -> Dict[str, Any]:
        if status not in {"read", "accepted"}:
            return R6Error("validation_failed", 422, "status 必须是 read 或 accepted").as_dict()
        with self.db._connect() as conn:
            msg = conn.execute("SELECT * FROM r6_messages WHERE message_id=?", (message_id,)).fetchone()
            if msg is None:
                return R6Error("record_not_found", 404, "消息不存在").as_dict()
            try:
                self._require_project(conn, msg["project_slug"], principal, "read")
            except R6Error as exc:
                return exc.as_dict()
            conn.execute("UPDATE r6_messages SET status=? WHERE message_id=?", (status, message_id))
        return {"ok": True, "message_id": message_id, "status": status}

    def get_changes(
        self, project_slug: str, principal: Any, *,
        cursor: str = "", workflow_id: str = "", task_id: str = "", max_bytes: int = BUDGET_CHANGES_BYTES,
    ) -> Dict[str, Any]:
        """Incremental delta reader with auth_version invalidation and strict byte budget."""
        since_seq, cur_auth = _parse_cursor(cursor)
        with self.db._connect() as conn:
            conn.execute("BEGIN")
            try:
                self._require_project(conn, project_slug, principal, "read")
            except R6Error as exc:
                return exc.as_dict()
            # A task-only resume resolves the workflow by ID. Use the same
            # resolution here, so a later ambiguity cannot broaden the feed.
            if task_id and not workflow_id:
                try:
                    workflow_id, _ = self._locate_task(conn, project_slug, task_id)
                except R6Error as exc:
                    return exc.as_dict()
            current_auth = self.scope_key(conn, principal, project_slug, workflow_id, task_id)
            if (cursor and not re.fullmatch(r"(?:v[0-9a-z-]+:)?c?[0-9]+", cursor)) or (cur_auth and cur_auth != current_auth):
                return {
                    "ok": False, "reason": "cursor_invalidated", "status": 409,
                    "auth_version": current_auth,
                    "message": "游标与当前查询范围或授权不匹配，请按相同范围重新获取快照",
                    "cursor_scope": {"project_slug": project_slug, "workflow_id": workflow_id, "task_id": task_id},
                }
            params: List[Any] = [project_slug, since_seq]
            extra_sql = ""
            if workflow_id:
                extra_sql += " AND workflow_id=?"
                params.append(workflow_id)
            if task_id:
                extra_sql += " AND (task_id=? OR task_id='')"
                params.append(task_id)
            where = f"FROM r6_task_events WHERE project_slug=? AND seq>? {extra_sql}"
            total = conn.execute("SELECT COUNT(*) " + where, params).fetchone()[0]
            result = dict(ok=True, cursor=_format_cursor(since_seq, current_auth), unchanged=not total, events=[])
            if not total:
                return result
            result.update(ready=[], handoff_available=[], total=total, has_more=True)
            seen = set()
            for r in conn.execute("SELECT * " + where + " ORDER BY seq LIMIT 100", params):
                task, wf = r["task_id"], r["workflow_id"]
                item = dict(seq=r["seq"], task=task, wf=wf, kind=r["kind"], by=r["actor_label"],
                            summary=r["summary"][:160], at=r["created_at"])
                detail = _json_load(r["detail_json"], {})
                if detail.get("handoff_id"):
                    item["handoff"] = detail["handoff_id"]
                if r["kind"] in {"record_change", "recheck", "workflow_published"}:
                    item.update({k: detail[k] for k in ("impact", "changed_by", "source", "expected_action", "revision") if k in detail})
                candidate = dict(result, cursor=_format_cursor(r["seq"], current_auth), events=result["events"]+[item],
                                 has_more=len(result["events"])+1 < total)
                if r["kind"] == "handoff_available" and task and (wf, task) not in seen:
                    seen.add((wf, task))
                    candidate["handoff_available"] = result["handoff_available"] + [task]
                    item["ready"] = self._candidate(conn, project_slug, wf, task, principal, time.time())
                    if item["ready"]:
                        candidate["ready"] = result["ready"] + [task]
                size = measure_utf8_bytes(candidate)
                if size > max(512, max_bytes):
                    if not result["events"]:
                        return R6Error("budget_too_small", 422, "增加 max_bytes", min_bytes=size).as_dict()
                    break
                result = candidate
            return result

    def project_architecture(self, project_slug: str, principal: Any, workflow_id: str = "") -> Dict[str, Any]:
        """Only published workflow versions contribute to the project design."""
        with self.db._connect() as conn:
            try:
                self._require_project(conn, project_slug, principal, "read")
            except R6Error as exc:
                return exc.as_dict()
            rows = conn.execute(
                "SELECT w.workflow_id, w.title, w.current_revision, v.graph_json FROM r6_workflows w "
                "LEFT JOIN r6_workflow_versions v ON v.project_slug=w.project_slug AND v.workflow_id=w.workflow_id "
                "AND v.revision=w.current_revision WHERE w.project_slug=? AND w.current_revision>0 "
                "AND (w.workflow_id!='adhoc' OR EXISTS (SELECT 1 FROM r6_tasks t WHERE t.project_slug=w.project_slug "
                "AND t.workflow_id=w.workflow_id AND t.status!='removed')) "
                "AND (?='' OR w.workflow_id=?) ORDER BY w.workflow_id",
                (project_slug, workflow_id, workflow_id),
            ).fetchall()
        if workflow_id and not rows:
            return R6Error("workflow_not_found", 404, "工作流不存在").as_dict()
        return {"ok": True, "project_slug": project_slug, "workflows": [
            {"workflow_id": r["workflow_id"], "title": r["title"], "revision": r["current_revision"],
             "architecture": _json_load(r["graph_json"], {}).get("architecture")} for r in rows
        ]}

    def work_plan(self, project_slug: str, principal: Any, *, workflow_id: str = "",
                  feature_id: str = "", task_id: str = "", now_ts: Optional[float] = None) -> Dict[str, Any]:
        """Read a consistent snapshot. A suggested batch does not reserve any task."""
        if not workflow_id:
            if feature_id or task_id:
                return R6Error("workflow_required", 422, "请指定 workflow_id").as_dict()
            result = self.project_architecture(project_slug, principal)
            for wf in result.get("workflows", []):
                design = wf.pop("architecture") or {}
                wf["features"] = [{"id": f["id"], "title": f["title"]} for f in design.get("features", [])]
                wf["component_count"] = len(design.get("components", []))
            return result

        ts = now_ts if now_ts is not None else time.time()
        with self.db._connect() as conn:
            conn.execute("BEGIN")
            try:
                self._require_project(conn, project_slug, principal, "read")
                graph = self._current_graph_dict(conn, project_slug, workflow_id)
                if not graph:
                    raise R6Error("workflow_not_found", 404, "工作流未发布")
                design = graph.get("architecture", {})
                features = design.get("features", [])
                feature = next((f for f in features if f["id"] == feature_id), None)
                if feature_id and not feature:
                    raise R6Error("feature_not_found", 404, "功能未登记")
                targets = {tid for r in feature["requirements"] for tid in r["tasks"]} if feature else None
                tasks = {r["task_id"]: r for r in conn.execute(
                    "SELECT task_id, status, needs_recheck, recheck_reason FROM r6_tasks "
                    "WHERE project_slug=? AND workflow_id=? AND status!='removed'", (project_slug, workflow_id))}
                if task_id and (task_id not in tasks or (targets is not None and task_id not in targets)):
                    raise R6Error("task_not_found", 404, "没有对应任务")
                selected = [t for t in graph["tasks"] if t["id"] in tasks and
                            (targets is None or t["id"] in targets) and (not task_id or task_id == t["id"])]
                holders = {r["task_id"]: self._serialize_run(conn, r, ts) for r in conn.execute(
                    "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND expires_at>? "
                    "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline')",
                    (project_slug, workflow_id, ts))}
                rows = []
                ready = []
                for t in selected:
                    tid = t["id"]
                    task = tasks[tid]
                    # Empty instance ensures even our own running task isn't offered twice.
                    pf = self._preflight_locked(conn, project_slug, workflow_id, tid, principal, "", ts)
                    pf = self._display_preflight(pf, task["status"])
                    state = pf["state"]
                    holder = holders.get(tid)
                    if holder:
                        state = "review" if holder["input_changed"] else holder["display_state"]
                    elif task["status"] in {"submitted", "verified", "accepted"}:
                        state = task["status"]
                    elif state == "ready":
                        if not (t["reads"] or t["writes"]):
                            state = "needs_scope"
                        elif task["needs_recheck"] or pf.get("warnings"):
                            state = "review"
                        else:
                            ready.append(t)
                    item = {"id": tid, "title": t["title"], "state": state,
                            **{k: pf[k] for k in ("reason", "held_by_task", "scope", "missing", "warnings",
                                                  "question", "decision_id") if k in pf}}
                    if holder:
                        item["run"] = {k: holder[k] for k in ("actor_label", "current_action", "next_step",
                                                             "status", "input_changed", "input_changed_reason")}
                    if task["needs_recheck"]:
                        item["recheck_reason"] = task["recheck_reason"]
                    gates = self._task_gates(conn, project_slug, workflow_id, tid)
                    if gates:
                        item["prerequisites"] = gates
                    if task_id or feature_id:
                        item.update({k: t[k] for k in ("description", "acceptance", "outputs", "reads", "writes",
                                                       "read_only", "due", "source_ref", "inputs") if t.get(k)})
                        item["components"] = [c["id"] for c in design.get("components", []) if tid in c["tasks"]]
                    rows.append(item)
                revision = conn.execute("SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                                        (project_slug, workflow_id)).fetchone()[0]
            except R6Error as exc:
                return exc.as_dict()
            finally:
                conn.rollback()

        batch, alternatives = parallel_batch(ready)
        result = {"ok": True, "project_slug": project_slug, "workflow_id": workflow_id, "revision": revision,
                  "tasks": rows, "parallel_candidates": batch, "alternatives": alternatives,
                  "claim_granted": False, "next": "resume_pack → preflight → claim(expected_revision=revision) (require claim_granted=true)"}
        if feature:
            result["feature"] = feature
            result["unassigned_requirements"] = [r["id"] for r in feature["requirements"] if not r["tasks"]]
        elif not task_id:
            result["features"] = [{"id": f["id"], "title": f["title"]} for f in features]
        if task_id:
            result["design"] = task_design(design, task_id)
        return result

    def task_resume_pack(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", instance_id: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Single low-token handoff/recovery pack for a brand new Agent session."""
        ts = now_ts if now_ts is not None else time.time()
        with self.db._connect() as conn:
            conn.execute("BEGIN")
            try:
                self._require_project(conn, project_slug, principal, "read")
                wf_id, task = self._locate_task(conn, project_slug, task_id, workflow_id)
            except R6Error as exc:
                return exc.as_dict()

            last_run = conn.execute(
                "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                "ORDER BY lease_epoch DESC LIMIT 1",
                (project_slug, wf_id, task["task_id"]),
            ).fetchone()
            last_sub = conn.execute(
                "SELECT submission_id, summary, verification_status, accepted_status, outputs_json, untested_json, risks_json, created_at "
                "FROM r6_submissions WHERE project_slug=? AND workflow_id=? AND task_id=? "
                "ORDER BY created_ts DESC LIMIT 1",
                (project_slug, wf_id, task["task_id"]),
            ).fetchone()
            msgs = [
                {"id": m["message_id"], "from": m["from_task"] or m["sender_label"],
                 "kind": m["kind"], "status": m["status"], "body": m["body"][:280],
                 "expected_action": m["expected_action"], "at": m["created_at"]}
                for m in conn.execute(
                    "SELECT * FROM r6_messages WHERE project_slug=? AND workflow_id=? AND to_task=? "
                    "ORDER BY created_ts DESC LIMIT 10",
                    (project_slug, wf_id, task["task_id"]),
                )
            ]
            unread_human_msgs = [
                {"id": m["id"], "from": m["from"], "kind": m["kind"], "body": m["body"], "at": m["at"]}
                for m in msgs if m["status"] == "unread"
            ]
            project_notes: List[Dict[str, Any]] = []
            has_r5_req = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='r5_requests'"
            ).fetchone()
            if has_r5_req:
                try:
                    req_rows = conn.execute(
                        "SELECT id, text, status, created_at FROM r5_requests "
                        "WHERE project_slug=? AND status IN ('open','pending','new') ORDER BY created_at DESC LIMIT 3",
                        (project_slug,),
                    ).fetchall()
                    project_notes = [
                        {"id": rr["id"], "text": str(rr["text"] or "")[:200], "status": rr["status"], "at": rr["created_at"]}
                        for rr in req_rows
                    ]
                except Exception:
                    project_notes = []
            return_note = ""
            if last_sub and last_sub["accepted_status"] == "returned":
                sub_extra = conn.execute(
                    "SELECT acceptance_note FROM r6_submissions WHERE submission_id=?",
                    (last_sub["submission_id"],),
                ).fetchone()
                return_note = (sub_extra["acceptance_note"] if sub_extra else "") or ""
            human_feedback = {
                "unread_messages": unread_human_msgs,
                "return_note": return_note[:300],
                "recheck_reason": (task["recheck_reason"] or "")[:300] if task["needs_recheck"] else "",
                "project_notes": project_notes,
            }
            handoffs = [
                {"handoff_id": h["handoff_id"], "from_task": h["source_task"], "status": h["status"],
                 "summary": h["summary"][:280], "inputs": _json_load(h["inputs_json"], []),
                 "limitations": h["limitations"]}
                for h in conn.execute(
                    "SELECT * FROM r6_handoffs WHERE target_project=? AND target_workflow=? AND target_task=? "
                    "ORDER BY created_ts DESC LIMIT 5",
                    (project_slug, wf_id, task["task_id"]),
                )
                if self.can(principal, h["source_project"], "read")
            ]
            pf = self._preflight_locked(conn, project_slug, wf_id, task["task_id"], principal,
                                        self._instance_id(principal, instance_id), ts)
            ev_seq = conn.execute("SELECT COALESCE(MAX(seq),0) AS c FROM r6_task_events WHERE project_slug=?", (project_slug,)).fetchone()
            cursor = _format_cursor(int(ev_seq["c"]), self.scope_key(conn, principal, project_slug, wf_id, task["task_id"]))
            changes = conn.execute("SELECT seq,summary,detail_json FROM r6_task_events WHERE project_slug=? "
                                   "AND workflow_id=? AND task_id=? AND kind IN ('record_change','recheck') "
                                   "ORDER BY seq DESC LIMIT 3", (project_slug, wf_id, task["task_id"])).fetchall()
            if changes:
                human_feedback["changes"] = [dict(seq=c["seq"], text=c["summary"], **_json_load(c["detail_json"], {})) for c in changes]
            graph = self._current_graph_dict(conn, project_slug, wf_id) or {}
            context = task_design(graph.get("architecture", {}), task["task_id"])
            gates = self._task_gates(conn, project_slug, wf_id, task["task_id"])

        pack: Dict[str, Any] = {
            "ok": True,
            "cursor": cursor,
            "cursor_scope": {"project_slug": project_slug, "workflow_id": wf_id, "task_id": task["task_id"]},
            "project_slug": project_slug,
            "workflow_id": wf_id,
            "task": {
                "id": task["task_id"], "title": task["title"], "status": task["status"],
                "due": task["due"], "acceptance": task["acceptance"],
                "writes": _json_load(task["writes_json"], []),
                "reads": _json_load(task["reads_json"], []),
                "read_only": bool(task["read_only"]),
                "inputs": _json_load(task["inputs_json"], []),
                "source_ref": _json_load(task["source_ref_json"], {}),
                "needs_recheck": bool(task["needs_recheck"]),
                "recheck_reason": task["recheck_reason"],
            },
            "preflight": pf,
            "last_run": {
                "run_id": last_run["run_id"], "epoch": int(last_run["lease_epoch"]),
                "status": last_run["status"], "by": last_run["actor_label"],
                "last_action": last_run["current_action"], "next_step": last_run["next_step"],
                "recovery_note": last_run["recovery_note"],
            } if last_run else None,
            "last_submission": {
                "submission_id": last_sub["submission_id"], "summary": last_sub["summary"][:280],
                "verification_status": last_sub["verification_status"],
                "accepted_status": last_sub["accepted_status"],
                "outputs": _json_load(last_sub["outputs_json"], {}),
                "untested": _json_load(last_sub["untested_json"], []),
                "risks": _json_load(last_sub["risks_json"], []),
            } if last_sub else None,
            "handoffs": handoffs,
            "messages": msgs,
            "human_feedback": human_feedback,
        }
        pack["task"]["outputs"] = _json_load(task["outputs_json"], [])
        pack["workflow_revision"] = task["workflow_revision"]
        pack["plan_lookup"] = {"action": "plan", "project_slug": project_slug, "workflow_id": wf_id, "task_id": task["task_id"]}
        if gates:
            pack["prerequisites"] = gates
        if any(context.values()):
            pack["design"] = context
        if measure_utf8_bytes(pack) > BUDGET_START_PACK_BYTES - 32:
            pack.pop("design", None)
            pack.pop("prerequisites", None)
            pack["read_plan_for_details"] = True
        pack["byte_size"] = measure_utf8_bytes(pack)
        return pack

    # ── R6.4 Capabilities, Discovery & Cross-Project Reuse ──────────────

    def register_capability(
        self, project_slug: str, principal: Any, *,
        name: str, summary: str = "", tags: Optional[Sequence[str]] = None,
        artifact_id: str = "", artifact_version: str = "", scope: str = "",
        limitations: str = "", verification: str = "", source_ref: Optional[Dict[str, Any]] = None,
        capability_id: str = "",
    ) -> Dict[str, Any]:
        clean_name = (name or "").strip()[:120]
        if not clean_name:
            return R6Error("validation_failed", 422, "能力名称必填").as_dict()
        cid = (capability_id or "").strip()[:64] or f"cap-{uuid.uuid4().hex[:8]}"
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "edit")
                conn.execute(
                    "INSERT INTO r6_capabilities(id, project_slug, name, summary, tags_json, source_ref_json, "
                    "artifact_id, artifact_version, scope, limitations, verification, status, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?, 'active', ?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, summary=excluded.summary, "
                    "tags_json=excluded.tags_json, source_ref_json=excluded.source_ref_json, "
                    "artifact_id=excluded.artifact_id, artifact_version=excluded.artifact_version, "
                    "scope=excluded.scope, limitations=excluded.limitations, verification=excluded.verification, "
                    "updated_at=excluded.updated_at",
                    (cid, project_slug, clean_name, summary.strip()[:400],
                     _canonical_json([str(t).strip() for t in (tags or []) if str(t).strip()]),
                     _canonical_json(source_ref or {}), artifact_id.strip(), artifact_version.strip(),
                     scope.strip()[:300], limitations.strip()[:400], verification.strip()[:400], now_iso),
                )
                row = conn.execute("SELECT * FROM r6_capabilities WHERE id=?", (cid,)).fetchone()
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        return {"ok": True, "capability": dict(row)}

    def discover_projects(
        self, principal: Any, *, query: str = "", exclude_project: str = "",
        limit: int = 10, max_bytes: int = BUDGET_INDEX_BYTES,
    ) -> Dict[str, Any]:
        """Deterministic authorized project & reusable capability discovery (works fully offline)."""
        tokens = _tokenize_query(query)
        with self.db._connect() as conn:
            proj_rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            visible_projects: List[Dict[str, Any]] = []
            for p in proj_rows:
                pd = dict(p)
                if not self.can(principal, pd["slug"], "read", pd):
                    continue
                if exclude_project and pd["slug"] == exclude_project:
                    continue
                caps = [
                    dict(c) for c in conn.execute(
                        "SELECT * FROM r6_capabilities WHERE project_slug=? AND status='active'",
                        (pd["slug"],),
                    )
                ]
                arts = [
                    dict(a) for a in conn.execute(
                        "SELECT artifact_id, label, version, kind, status, ref_uri FROM r6_artifacts "
                        "WHERE project_slug=? AND revoked=0 AND status='verified' ORDER BY created_at DESC LIMIT 5",
                        (pd["slug"],),
                    )
                ]
                rejected_keys = {
                    (r["source_project"], r["source_artifact_id"], r["source_version"])
                    for r in conn.execute(
                        "SELECT source_project, source_artifact_id, source_version FROM r6_reuse_links "
                        "WHERE target_project=? AND status='rejected'",
                        (exclude_project,),
                    )
                } if exclude_project else set()

                score = 0
                matched_caps: List[Dict[str, Any]] = []
                matched_reasons: List[str] = []
                if tokens:
                    hay_proj = f"{pd.get('name','')} {pd.get('what','')} {pd.get('domain','')} {pd.get('brief','')}".lower()
                    for tok in tokens:
                        if tok in hay_proj:
                            score += 1
                    for c in caps:
                        if (pd["slug"], c["artifact_id"], c["artifact_version"]) in rejected_keys:
                            continue
                        cap_tags = " ".join(_json_load(c["tags_json"], []))
                        hay_cap = f"{c['name']} {c['summary']} {cap_tags} {c['scope']}".lower()
                        hits = [tok for tok in tokens if tok in hay_cap]
                        if hits:
                            score += 3 * len(hits)
                            matched_caps.append({
                                "id": c["id"], "name": c["name"], "summary": c["summary"][:120],
                                "artifact_id": c["artifact_id"], "version": c["artifact_version"],
                                "scope": c["scope"], "limitations": c["limitations"],
                                "verification": c["verification"],
                                "rationale": f"匹配能力「{c['name']}」: {', '.join(hits[:4])}",
                            })
                            matched_reasons.append(f"能力匹配:{c['name']}")
                else:
                    score = 1
                    matched_caps = [
                        {"id": c["id"], "name": c["name"], "artifact_id": c["artifact_id"], "version": c["artifact_version"]}
                        for c in caps[:3]
                    ]

                if tokens and score == 0:
                    continue

                entry = {
                    "slug": pd["slug"],
                    "name": pd["name"],
                    "what": (pd.get("what") or "")[:120],
                    "domain": pd.get("domain") or "",
                    "capabilities": matched_caps,
                    "verified_artifacts": [
                        {"id": a["artifact_id"], "label": a["label"], "version": a["version"], "ref_uri": a["ref_uri"]}
                        for a in arts[:3]
                        if (pd["slug"], a["artifact_id"], a["version"]) not in rejected_keys
                    ],
                    "updated_at": pd.get("updated_at") or "",
                    "score": score,
                    "match_kind": "capability_match" if matched_reasons else ("weak_keyword" if tokens else "index"),
                }
                visible_projects.append(entry)

        visible_projects.sort(key=lambda x: (-x["score"], x["slug"]))
        limited = visible_projects[:max(1, min(limit, 50))]
        # Enforce index byte budget conservatively without hiding core match metadata
        out_items: List[Dict[str, Any]] = []
        truncated = False
        for item in limited:
            probe = {"ok": True, "auth_version": self.auth_version(), "projects": out_items + [item]}
            if out_items and measure_utf8_bytes(probe) > max(512, max_bytes):
                truncated = True
                break
            out_items.append(item)

        return {
            "ok": True,
            "auth_version": self.auth_version(),
            "mode": "deterministic_offline",
            "projects": out_items,
            "has_more": truncated or len(visible_projects) > len(out_items),
            "byte_size": measure_utf8_bytes(out_items),
        }

    def propose_reuse(
        self, source_project: str, source_artifact_id: str, source_version: str,
        target_project: str, principal: Any, *,
        target_workflow: str = "", target_task: str = "",
        rationale: str, scope: str = "", limitations: str, verification: str,
    ) -> Dict[str, Any]:
        """Propose a cross-project reuse link (remains candidate until human confirms)."""
        if not rationale.strip() or not limitations.strip() or not verification.strip():
            return R6Error("validation_failed", 422, "rationale、limitations 和 verification 均必填").as_dict()
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, target_project, principal, "edit")
                src_row = conn.execute("SELECT * FROM projects WHERE slug=?", (source_project,)).fetchone()
                if src_row is None or not self.can(principal, source_project, "read", dict(src_row)):
                    raise R6Error("unavailable_reference", 403, "源项目或产物不可用")
                art = conn.execute(
                    "SELECT * FROM r6_artifacts WHERE artifact_id=? AND project_slug=? AND revoked=0",
                    (source_artifact_id, source_project),
                ).fetchone()
                if art is None:
                    raise R6Error("unavailable_reference", 404, "源产物不可用")
                if source_version and art["version"] != str(source_version):
                    raise R6Error("version_mismatch", 409, f"源产物当前版本为 {art['version']}，与请求 {source_version} 不一致")

                # Do not re-propose a previously rejected version!
                rej = conn.execute(
                    "SELECT relation_id FROM r6_reuse_links WHERE source_project=? AND source_artifact_id=? "
                    "AND source_version=? AND target_project=? AND status='rejected'",
                    (source_project, source_artifact_id, str(source_version), target_project),
                ).fetchone()
                if rej is not None:
                    raise R6Error("previously_rejected", 409, "该版本关联已被人工拒绝，不再重复推荐", relation_id=rej["relation_id"])

                rel_id = f"reuse-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO r6_reuse_links(relation_id, source_project, source_artifact_id, source_version, "
                    "target_project, target_workflow, target_task, rationale, scope, limitations, verification, "
                    "status, proposed_by, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?, 'candidate', ?,?,?)",
                    (rel_id, source_project, source_artifact_id, str(source_version),
                     target_project, target_workflow, target_task,
                     rationale.strip()[:800], scope.strip()[:300], limitations.strip()[:800],
                     verification.strip()[:800], self._principal_id(principal), now_iso, now_iso),
                )
                row = conn.execute("SELECT * FROM r6_reuse_links WHERE relation_id=?", (rel_id,)).fetchone()
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": target_project, "kind": "reuse_proposed"})
        return {"ok": True, "relation": dict(row)}

    def review_reuse(
        self, relation_id: str, action: str, principal: Any, *, note: str = "",
    ) -> Dict[str, Any]:
        """Confirm or reject a reuse link (human gate required). Confirmed does NOT mutate target permissions."""
        if action not in {"confirm", "reject"}:
            return R6Error("validation_failed", 422, "action 必须是 confirm 或 reject").as_dict()
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rel = conn.execute("SELECT * FROM r6_reuse_links WHERE relation_id=?", (relation_id,)).fetchone()
                if rel is None:
                    raise R6Error("record_not_found", 404, "关联记录不存在")
                self._require_project(conn, rel["target_project"], principal, "read")
                if not self.is_human_approver(principal, rel["target_project"], "accept"):
                    raise R6Error("human_confirmation_required", 403, "需要有权人工确认复用关联")
                if not self.can(principal, rel["source_project"], "read"):
                    raise R6Error("unavailable_reference", 403, "源项目不可读")
                new_status = "confirmed" if action == "confirm" else "rejected"
                conn.execute(
                    "UPDATE r6_reuse_links SET status=?, reviewed_by=?, review_note=?, updated_at=? WHERE relation_id=?",
                    (new_status, self._principal_id(principal), note.strip()[:500], now_iso, relation_id),
                )
                fresh = conn.execute("SELECT * FROM r6_reuse_links WHERE relation_id=?", (relation_id,)).fetchone()
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": rel["target_project"], "kind": "reuse_reviewed"})
        return {"ok": True, "relation": dict(fresh)}

    # ── R6.5 UI View Payloads ───────────────────────────────────────────

    @staticmethod
    def _display_preflight(check, status):
        # A claim attempt must still obey the lock. In the UI a project lock
        # is one occupancy notice, not a write collision on every task.
        if check.get("state") != "conflict":
            return check
        if status in {"submitted", "verified", "accepted"}:
            return {"state": status, "claim_granted": False, "prerequisites": check.get("prerequisites", [])}
        if check.get("reason") == "project_claimed":
            return {**check, "state": "project_claimed"}
        return check

    def collaboration_view(self, principal: Any, *, project_slug: str = "", now_ts: Optional[float] = None) -> Dict[str, Any]:
        """Full authorized snapshot for the Collaboration page."""
        ts = now_ts if now_ts is not None else time.time()
        iso = iso_from_ts(ts)
        with self.db._connect() as conn:
            self._expire_runs(conn, ts, iso)
            if not conn.in_transaction:
                conn.execute("BEGIN")
            proj_rows = conn.execute("SELECT * FROM projects").fetchall()
            visible_slugs = {
                r["slug"]: dict(r) for r in proj_rows
                if self.can(principal, r["slug"], "read", dict(r))
            }
            if project_slug:
                if project_slug not in visible_slugs:
                    return R6Error("forbidden", 403, "没有查看该项目的权限").as_dict()
                target_slugs = [project_slug]
            else:
                target_slugs = sorted(visible_slugs.keys())

            active_runs: List[Dict[str, Any]] = []
            task_cards: List[Dict[str, Any]] = []
            workflows: List[Dict[str, Any]] = []
            handoffs: List[Dict[str, Any]] = []
            drafts: List[Dict[str, Any]] = []
            conflicts: List[Dict[str, Any]] = []
            project_claims = []

            if target_slugs:
                placeholders = ",".join("?" for _ in target_slugs)
                project_claims = [
                    dict(project_slug=r["slug"], project_name=visible_slugs[r["slug"]]["name"],
                         held_by=r["claimed_by"], expires_at=r["expires_at"])
                    for r in conn.execute(f"SELECT slug,claimed_by,expires_at FROM claims WHERE slug IN ({placeholders}) "
                                          "AND expires_at>?", (*target_slugs, ts))
                ]
                run_rows = conn.execute(
                    f"SELECT * FROM r6_runs WHERE project_slug IN ({placeholders}) "
                    "AND status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
                    "AND expires_at > ? ORDER BY started_ts ASC",
                    (*target_slugs, ts),
                ).fetchall()
                for rr in run_rows:
                    item = self._serialize_run(conn, rr, ts)
                    t_row = conn.execute(
                        "SELECT title, due, acceptance, source_ref_json FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
                        (rr["project_slug"], rr["workflow_id"], rr["task_id"]),
                    ).fetchone()
                    wf_meta = conn.execute(
                        "SELECT title, source_ref_json FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                        (rr["project_slug"], rr["workflow_id"]),
                    ).fetchone()
                    item["project_name"] = visible_slugs[rr["project_slug"]]["name"]
                    item["task_title"] = t_row["title"] if t_row else rr["task_id"]
                    item["due"] = (t_row["due"] if t_row else "") or rr["eta"]
                    item["acceptance"] = t_row["acceptance"] if t_row else ""
                    item["workflow_title"] = (wf_meta["title"] if wf_meta else "") or rr["workflow_id"]
                    task_src = _json_load(t_row["source_ref_json"], {}) if t_row else {}
                    wf_src = _json_load(wf_meta["source_ref_json"], {}) if wf_meta else {}
                    item["source_ref"] = task_src or wf_src
                    active_runs.append(item)

                wf_rows = conn.execute(
                    f"SELECT * FROM r6_workflows WHERE project_slug IN ({placeholders}) ORDER BY updated_at DESC",
                    tuple(target_slugs),
                ).fetchall()
                for wf in wf_rows:
                    tasks = [
                        dict(t) for t in conn.execute(
                            "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND status!='removed' ORDER BY task_id",
                            (wf["project_slug"], wf["workflow_id"]),
                        )
                    ]
                    edges = [
                        {"from": e["from_task"], "to": e["to_task"], "requires": e["requires"],
                         "outputs": _json_load(e["outputs_json"], [])}
                        for e in conn.execute(
                            "SELECT * FROM r6_edges WHERE project_slug=? AND workflow_id=?",
                            (wf["project_slug"], wf["workflow_id"]),
                        )
                    ]
                    if not tasks and wf["workflow_id"] == "adhoc":
                        continue
                    ids = {t["task_id"] for t in tasks}
                    edges = [e for e in edges if e["from"] in ids and e["to"] in ids]
                    can_cleanup = wf["workflow_id"] == "adhoc" and self.is_human_approver(
                        principal, wf["project_slug"], "approve_workflow")
                    linked = {e[k] for e in edges for k in ("from", "to")}
                    serialized_tasks = []
                    for t in tasks:
                        pf = self._preflight_with_gates(
                            conn, wf["project_slug"], wf["workflow_id"], t["task_id"],
                            principal, "", ts,
                        )
                        pf = self._display_preflight(pf, t["status"])
                        holder = next(
                            (r for r in active_runs if r["project_slug"] == wf["project_slug"]
                             and r["workflow_id"] == wf["workflow_id"] and r["task_id"] == t["task_id"]),
                            None,
                        )
                        latest_sub = conn.execute(
                            "SELECT submission_id, verification_status, accepted_status, acceptance_note FROM r6_submissions "
                            "WHERE project_slug=? AND workflow_id=? AND task_id=? AND superseded_by='' "
                            "ORDER BY created_ts DESC LIMIT 1",
                            (wf["project_slug"], wf["workflow_id"], t["task_id"]),
                        ).fetchone()
                        unread_count = int(conn.execute(
                            "SELECT COUNT(*) FROM r6_messages WHERE project_slug=? AND workflow_id=? AND to_task=? AND status='unread'",
                            (wf["project_slug"], wf["workflow_id"], t["task_id"]),
                        ).fetchone()[0])

                        # Strict 6-state lifecycle: open | claimed | working | unknown | submitted | accepted
                        state_reason = ""
                        if holder is not None:
                            display_state = holder.get("display_state") or "claimed"
                            state_reason = holder.get("state_reason") or ""
                            if pf["state"] == "conflict" and pf.get("held_by_task") != t["task_id"]:
                                state_reason = state_reason or "conflict"
                        elif latest_sub is not None and latest_sub["accepted_status"] == "accepted":
                            display_state = "accepted"
                        elif latest_sub is not None and latest_sub["accepted_status"] == "pending":
                            display_state = "submitted"
                            state_reason = "verified" if latest_sub["verification_status"] == "verified" else "pending_verification"
                        elif latest_sub is not None and latest_sub["accepted_status"] == "returned":
                            display_state = "open"
                            state_reason = "returned"
                        else:
                            display_state = "open"
                            if pf["state"] in {"conflict", "project_claimed", "waiting_dependency", "blocked_decision", "needs_scope"}:
                                state_reason = pf["state"]

                        ui_state = (
                            "working" if display_state == "working"
                            else ("claimed" if display_state == "claimed"
                                  else ("unknown" if display_state == "unknown"
                                        else ("accepted" if display_state == "accepted"
                                              else ("submitted" if display_state == "submitted"
                                                    else (state_reason or t["status"])))))
                        )
                        if pf["state"] == "conflict" and pf.get("reason") == "scope_conflict" and not holder:
                            conflicts.append({
                                "project_slug": wf["project_slug"],
                                "workflow_id": wf["workflow_id"],
                                "task_id": t["task_id"],
                                "task_title": t["title"],
                                "scope": pf.get("scope", ""),
                                "held_by_task": pf.get("held_by_task", ""),
                                "held_by": pf.get("held_by", ""),
                                "reason": pf.get("reason", "scope_conflict"),
                            })
                        tc = {
                            "project_slug": wf["project_slug"],
                            "project_name": visible_slugs[wf["project_slug"]]["name"],
                            "workflow_id": wf["workflow_id"],
                            "workflow_title": wf["title"] or wf["workflow_id"],
                            "task_id": t["task_id"],
                            "title": t["title"],
                            "status": t["status"],
                            "ui_state": ui_state,
                            "can_remove": bool(can_cleanup and not holder and t["task_id"] not in linked
                                               and t["status"] in ("open", "verified", "accepted")),
                            "outputs": _json_load(t["outputs_json"], []),
                            "display_state": display_state,
                            "state_reason": state_reason,
                            "unread_feedback_count": unread_count,
                            "writes": _json_load(t["writes_json"], []),
                            "reads": _json_load(t["reads_json"], []),
                            "read_only": bool(t["read_only"]),
                            "due": t["due"],
                            "original_due": t["original_due"],
                            "acceptance": t["acceptance"],
                            "source_ref": _json_load(t["source_ref_json"], {}) or _json_load(wf["source_ref_json"], {}),
                            "inputs": _json_load(t["inputs_json"], []),
                            "needs_recheck": bool(t["needs_recheck"]),
                            "recheck_reason": t["recheck_reason"],
                            "preflight": pf,
                            "active_run": holder,
                        }
                        serialized_tasks.append(tc)
                        task_cards.append(tc)
                    workflows.append({
                        "project_slug": wf["project_slug"],
                        "project_name": visible_slugs[wf["project_slug"]]["name"],
                        "workflow_id": wf["workflow_id"],
                        "title": wf["title"],
                        "revision": int(wf["current_revision"]),
                        "can_cleanup": can_cleanup,
                        "direction": wf["direction"],
                        "tasks": serialized_tasks,
                        "edges": edges,
                        "mermaid": export_mermaid_flowchart(
                            {"tasks": [{"id": t["task_id"], "title": t["title"]} for t in serialized_tasks], "edges": edges},
                            wf["direction"],
                        ),
                    })

                hf_rows = conn.execute(
                    f"SELECT * FROM r6_handoffs WHERE target_project IN ({placeholders}) ORDER BY created_ts DESC LIMIT 20",
                    tuple(target_slugs),
                ).fetchall()
                for hf in hf_rows:
                    can_src = hf["source_project"] in visible_slugs
                    handoffs.append({
                        "handoff_id": hf["handoff_id"],
                        "source_project": hf["source_project"] if can_src else "",
                        "source_project_name": visible_slugs[hf["source_project"]]["name"] if can_src else "不可用来源",
                        "source_workflow": hf["source_workflow"] if can_src else "",
                        "source_task": hf["source_task"] if can_src else "",
                        "source_version": hf["source_version"],
                        "target_project": hf["target_project"],
                        "target_workflow": hf["target_workflow"],
                        "target_task": hf["target_task"],
                        "summary": hf["summary"] if can_src else "来源已撤权或不可用",
                        "inputs": _json_load(hf["inputs_json"], []) if can_src else [],
                        "limitations": hf["limitations"] if can_src else "",
                        "status": hf["status"] if can_src else "unavailable",
                        "created_at": hf["created_at"],
                    })

                draft_rows = conn.execute(
                    f"SELECT * FROM r6_workflow_drafts WHERE project_slug IN ({placeholders}) "
                    "AND status IN ('pending','incomplete') ORDER BY created_at DESC LIMIT 20",
                    tuple(target_slugs),
                ).fetchall()
                for d in draft_rows:
                    drafts.append({
                        "draft_id": d["draft_id"],
                        "can_approve": self.is_human_approver(principal, d["project_slug"], "approve_workflow"),
                        "project_slug": d["project_slug"],
                        "project_name": visible_slugs[d["project_slug"]]["name"],
                        "workflow_id": d["workflow_id"],
                        "base_revision": int(d["base_revision"]),
                        "status": d["status"],
                        "incomplete_fields": _json_load(d["incomplete_json"], {}),
                        "conflicts": _json_load(d["conflicts_json"], []),
                        "warnings": _json_load(d["warnings_json"], []),
                        "diff": _json_load(d["diff_json"], {}),
                        "proposed_by": d["proposed_by"],
                        "created_at": d["created_at"],
                    })

                ev_rows = conn.execute(
                    f"SELECT seq, project_slug, workflow_id, task_id, kind, actor_label, actor_instance, summary, created_at "
                    f"FROM r6_task_events WHERE project_slug IN ({placeholders}) ORDER BY seq DESC LIMIT 15",
                    tuple(target_slugs),
                ).fetchall()
                recent_events = [
                    {
                        "seq": int(e["seq"]),
                        "project_slug": e["project_slug"],
                        "project_name": visible_slugs[e["project_slug"]]["name"],
                        "workflow_id": e["workflow_id"],
                        "task_id": e["task_id"],
                        "kind": e["kind"],
                        "actor_label": e["actor_label"],
                        "actor_instance": e["actor_instance"],
                        "summary": e["summary"],
                        "created_at": e["created_at"],
                    }
                    for e in ev_rows
                ]
            else:
                recent_events = []

        state_counts = {
            "open": 0, "claimed": 0, "working": 0,
            "unknown": 0, "submitted": 0, "accepted": 0,
        }
        for tc in task_cards:
            ds = tc.get("display_state") or "open"
            state_counts[ds] = state_counts.get(ds, 0) + 1

        return {
            "ok": True,
            "snapshot_at": iso,
            "auth_version": self.auth_version(),
            "state_counts": state_counts,
            "project_claims": project_claims,
            "active_runs": active_runs,
            "workflows": workflows,
            "tasks": task_cards,
            "conflicts": conflicts,
            "handoffs": handoffs,
            "drafts": drafts,
            "recent_events": recent_events,
            "can_approve": any(self.is_human_approver(principal, s, "approve_workflow") for s in target_slugs),
            "projects": [{"slug": s, "name": visible_slugs[s]["name"]} for s in target_slugs],
        }

    def _submission_downloads(self, conn, principal, submission):
        """Expose only local, authorized files for the submitted version."""
        refs = {}
        for value in [*submission["artifacts"], *submission["outputs"].values()]:
            if isinstance(value, dict) and value.get("artifact_id"):
                aid = str(value["artifact_id"])
                if not refs.get(aid):
                    refs[aid] = str(value.get("version") or "")
            elif isinstance(value, str):
                match = re.fullmatch(r"/api/v1/r6/artifacts/([A-Za-z0-9._-]+)/download", value)
                if match:
                    refs.setdefault(match[1], "")
        downloads = []
        for aid, version in refs.items():
            art = conn.execute(
                "SELECT * FROM r6_artifacts WHERE artifact_id=? AND revoked=0 AND storage_name!=''", (aid,)
            ).fetchone()
            if not art or (version and version != art["version"]) or not self.can(principal, art["project_slug"], "read"):
                continue
            path = (self.artifacts_dir / art["storage_name"]).resolve()
            if path.parent != self.artifacts_dir.resolve() or not path.is_file():
                continue
            mime, name = _download_metadata(art)
            downloads.append(dict(artifact_id=aid, filename=name, mime=mime, version=art["version"],
                                  size_bytes=art["size_bytes"], sha256=art["sha256"]))
        return downloads

    def task_detail_view(
        self, project_slug: str, task_id: str, principal: Any, *,
        workflow_id: str = "", now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = now_ts if now_ts is not None else time.time()
        with self.db._connect() as conn:
            conn.execute("BEGIN")
            try:
                self._require_project(conn, project_slug, principal, "read")
                wf_id, task = self._locate_task(conn, project_slug, task_id, workflow_id)
            except R6Error as exc:
                return exc.as_dict()
            proj_row = conn.execute("SELECT name FROM projects WHERE slug=?", (project_slug,)).fetchone()
            runs = [
                self._serialize_run(conn, r, ts)
                for r in conn.execute(
                    "SELECT * FROM r6_runs WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "ORDER BY lease_epoch DESC LIMIT 10",
                    (project_slug, wf_id, task["task_id"]),
                )
            ]
            messages = [
                dict(m) for m in conn.execute(
                    "SELECT * FROM r6_messages WHERE project_slug=? AND workflow_id=? AND (to_task=? OR from_task=?) "
                    "ORDER BY created_ts ASC LIMIT 50",
                    (project_slug, wf_id, task["task_id"], task["task_id"]),
                )
            ]
            submissions = [
                {**dict(s), "outputs": _json_load(s["outputs_json"], {}), "artifacts": _json_load(s["artifacts_json"], []),
                 "untested": _json_load(s["untested_json"], []), "risks": _json_load(s["risks_json"], [])}
                for s in conn.execute(
                    "SELECT * FROM r6_submissions WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "ORDER BY created_ts DESC LIMIT 10",
                    (project_slug, wf_id, task["task_id"]),
                )
            ]
            for submission in submissions:
                submission["downloads"] = self._submission_downloads(conn, principal, submission)
            events = [
                {**dict(e), "detail": _json_load(e["detail_json"], {})}
                for e in conn.execute(
                    "SELECT * FROM r6_task_events WHERE project_slug=? AND workflow_id=? AND task_id=? "
                    "ORDER BY seq DESC LIMIT 30",
                    (project_slug, wf_id, task["task_id"]),
                )
            ]
            pf = self._preflight_locked(conn, project_slug, wf_id, task["task_id"], principal, "", ts)
            pf = self._display_preflight(pf, task["status"])
            pf["prerequisites"] = self._task_gates(conn, project_slug, wf_id, task["task_id"])
            graph = self._current_graph_dict(conn, project_slug, wf_id) or {}
            context = task_design(graph.get("architecture", {}), task["task_id"])
            wf = conn.execute("SELECT current_revision, title FROM r6_workflows WHERE project_slug=? AND workflow_id=?",
                              (project_slug, wf_id)).fetchone()
        return {
            "ok": True,
            "project_slug": project_slug,
            "project_name": proj_row["name"] if proj_row else project_slug,
            "workflow_id": wf_id,
            "workflow_title": wf["title"] if wf else wf_id,
            "workflow_revision": int(wf["current_revision"]) if wf else 1,
            "task": {
                **dict(task),
                "writes": _json_load(task["writes_json"], []),
                "reads": _json_load(task["reads_json"], []),
                "read_only": bool(task["read_only"]),
                "outputs": _json_load(task["outputs_json"], []),
                "source_ref": _json_load(task["source_ref_json"], {}),
                "inputs": _json_load(task["inputs_json"], []),
                "needs_recheck": bool(task["needs_recheck"]),
            },
            "preflight": pf,
            "design": context,
            "runs": runs,
            "messages": messages,
            "submissions": submissions,
            "events": events,
            "can_approve": self.is_human_approver(principal, project_slug, "approve_workflow"),
            "can_work": self.can(principal, project_slug, "edit"),
            "viewer_id": self._principal_id(principal),
            "can_accept": self.is_human_approver(principal, project_slug, "accept"),
        }

    def convert_idea_to_task(
        self, idea_slug: str, project_slug: str, principal: Any, *,
        workflow_id: str = "adhoc", task_id: str = "", due: str = "",
        request_id: str = "",
    ) -> Dict[str, Any]:
        """Idempotently convert an Idea into a verification task preserving the original Idea."""
        now_iso = iso_from_ts()
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_project(conn, project_slug, principal, "edit")
                idea = conn.execute("SELECT * FROM ideas WHERE slug=?", (idea_slug,)).fetchone()
                if idea is None:
                    raise R6Error("record_not_found", 404, "想法不存在")
                eff_tid = task_id.strip() or f"I{hashlib.sha1(idea_slug.encode('utf-8')).hexdigest()[:6].upper()}"
                existing = conn.execute(
                    "SELECT * FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=?",
                    (project_slug, workflow_id, eff_tid),
                ).fetchone()
                if existing is not None:
                    if existing["status"] == "removed":
                        raise R6Error("task_removed", 409, "原任务已移除，请使用新的任务 ID")
                    conn.execute("COMMIT")
                    return {"ok": True, "duplicate": True, "project_slug": project_slug,
                            "workflow_id": workflow_id, "task_id": eff_tid, "idea_slug": idea_slug}
                conn.execute(
                    "INSERT OR IGNORE INTO r6_workflows(project_slug, workflow_id, title, current_revision, created_at, updated_at) "
                    "VALUES(?,?,?,1,?,?)",
                    (project_slug, workflow_id, "验证任务" if workflow_id == "adhoc" else workflow_id, now_iso, now_iso),
                )
                src_ref = {"idea_slug": idea_slug, "idea_revision": int(idea["revision"])}
                conn.execute(
                    "INSERT INTO r6_tasks(project_slug, workflow_id, task_id, title, description, writes_json, reads_json, "
                    "scope_status, due, original_due, outputs_json, acceptance, source_ref_json, workflow_revision, status, "
                    "created_at, updated_at) VALUES(?,?,?,?,?, '[]', '[]', 'unknown', ?,?, '[\"verify_note\"]', ?, ?, "
                    "(SELECT current_revision FROM r6_workflows WHERE project_slug=? AND workflow_id=?), 'open', ?, ?)",
                    (project_slug, workflow_id, eff_tid, idea["title"][:200], (idea["summary"] or idea["body"] or "")[:800],
                     due, due, "核实想法可行性并回写验证结论", _canonical_json(src_ref), project_slug, workflow_id, now_iso, now_iso),
                )
                self._append_event(
                    conn, project_slug, workflow_id, eff_tid, "idea_converted",
                    f"从想法「{idea['title']}」转入验证任务",
                    actor_principal=self._principal_id(principal),
                    detail=src_ref, now_iso=now_iso,
                )
                conn.execute("COMMIT")
            except R6Error as exc:
                conn.execute("ROLLBACK")
                return exc.as_dict()
        self.db._publish("r6_update", {"project_slug": project_slug, "task_id": eff_tid, "kind": "idea_converted"})
        return {"ok": True, "duplicate": False, "project_slug": project_slug,
                "workflow_id": workflow_id, "task_id": eff_tid, "idea_slug": idea_slug,
                "source_ref": src_ref}

    def project_r6_panel(self, project_slug: str, principal: Any) -> Dict[str, Any]:
        """R6 collaboration + cross-project reuse summary for the Project detail page."""
        collab = self.collaboration_view(principal, project_slug=project_slug)
        if not collab.get("ok"):
            return collab
        with self.db._connect() as conn:
            reuse_links = []
            for r in conn.execute(
                "SELECT * FROM r6_reuse_links WHERE target_project=? OR source_project=? ORDER BY updated_at DESC LIMIT 20",
                (project_slug, project_slug),
            ):
                is_incoming = r["target_project"] == project_slug
                other = r["source_project"] if is_incoming else r["target_project"]
                if not self.can(principal, other, "read"):
                    if is_incoming:
                        reuse_links.append({
                            "relation_id": r["relation_id"],
                            "direction": "incoming",
                            "other_project": "",
                            "other_project_name": "来源不可用",
                            "status": "unavailable",
                            "rationale": "源项目权限已撤回",
                            "limitations": "无法读取源项目内容与版本",
                            "verification": "",
                            "source_artifact_id": "",
                            "source_version": "",
                            "target_project": r["target_project"],
                            "target_workflow": r["target_workflow"],
                            "target_task": r["target_task"],
                        })
                    continue
                other_row = conn.execute("SELECT name FROM projects WHERE slug=?", (other,)).fetchone()
                reuse_links.append({
                    **dict(r),
                    "direction": "incoming" if is_incoming else "outgoing",
                    "other_project": other,
                    "other_project_name": other_row["name"] if other_row else other,
                })
            caps = [
                {**dict(c), "tags": _json_load(c["tags_json"], [])}
                for c in conn.execute(
                    "SELECT * FROM r6_capabilities WHERE project_slug=? AND status='active'",
                    (project_slug,),
                )
            ]
        return {
            "ok": True,
            "project_slug": project_slug,
            "architecture_sources": self.project_architecture(project_slug, principal).get("workflows", []),
            "tasks": collab["tasks"],
            "conflicts": collab["conflicts"],
            "handoffs": collab["handoffs"],
            "drafts": collab["drafts"],
            "reuse_links": reuse_links,
            "capabilities": caps,
        }

    def schedule_r6_view(self, principal: Any, *, tz_name: str = "Asia/Shanghai") -> Dict[str, Any]:
        """Unified 4-source schedule: personal schedules + R6 tasks/handoffs + R5 deliverables + project deadlines."""
        from .r8_schedule import schedule_stamp, task_kind, unscheduled_groups

        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = ZoneInfo("Asia/Shanghai")
        now = datetime.now(tz)
        today_str = now.date().isoformat()
        personal_read = principal is None or principal.allows("read", "schedules")
        personal_write = personal_read and (principal is None or principal.allows("write", "schedules"))
        items: List[Dict[str, Any]] = []
        unscheduled: List[Dict[str, Any]] = []
        seen_deadlines: set[tuple[str, str]] = set()
        schedule_revision = 0

        collab = self.collaboration_view(principal)
        if not collab.get("ok"):
            return collab

        visible_projects = {p["slug"]: p["name"] for p in (collab.get("projects") or [])}

        # 1. R6 workflow tasks
        for t in collab["tasks"]:
            due = (t.get("due") or "").strip()
            day, clock = schedule_stamp(due, tz, "Asia/Shanghai")
            kind = task_kind(t["task_id"], t.get("read_only", False))
            entry = {
                "id": f"{t['project_slug']}/{t['workflow_id']}/{t['task_id']}",
                "project_slug": t["project_slug"],
                "project_name": t["project_name"],
                "workflow_id": t["workflow_id"],
                "task_id": t["task_id"],
                "title": t["title"],
                "kind": kind,
                "source_kind": kind,
                "target_route": f"/collaboration?project={t['project_slug']}&task={t['task_id']}&wf={t['workflow_id']}",
                "editable": False,
                "note": "",
                "status": t.get("display_state") or t["ui_state"],
                "due": due,
                "original_due": t.get("original_due") or due,
                "date": day,
                "time": clock,
                "state": t.get("display_state") or t["ui_state"],
                "actor": (t.get("active_run") or {}).get("actor_label", ""),
                "at_risk": bool(t["ui_state"] in {"waiting_dependency", "conflict", "blocked_decision"} or t.get("needs_recheck")),
                "slipped": bool(due and t.get("original_due") and due != t["original_due"]),
            }
            if entry["date"]:
                items.append(entry)
            elif t["status"] not in {"submitted", "verified", "accepted"}:
                unscheduled.append(entry)

        # 2. R6 handoffs
        for hf in collab["handoffs"]:
            created = hf.get("created_at") or ""
            day, clock = schedule_stamp(created, tz)
            if not day:
                continue
            items.append({
                "id": hf["handoff_id"],
                "project_slug": hf["target_project"],
                "project_name": hf["source_project_name"],
                "workflow_id": hf["target_workflow"],
                "task_id": hf["target_task"],
                "title": f"交接：{hf['source_task'] or '外部'} → {hf['target_task']}",
                "kind": "handoff",
                "source_kind": "handoff",
                "target_route": f"/collaboration?project={hf['target_project']}&task={hf['target_task']}&wf={hf['target_workflow']}",
                "editable": False,
                "note": hf.get("summary") or "",
                "status": hf["status"],
                "due": created,
                "original_due": created,
                "date": day,
                "time": clock,
                "state": hf["status"],
                "actor": "",
                "at_risk": hf["status"] == "unavailable",
                "slipped": False,
            })

        # 3. R5 deliverables (due_review & due_delivery)
        if self.r5 is not None:
            for deliv in (self.r5.deliverables() or []):
                slug = deliv.get("project_slug") or ""
                if slug not in visible_projects:
                    continue
                for kind, key, label, prefix in (
                    ("review", "due_review", "审阅", "rev"),
                    ("delivery", "due_delivery", "交付", "del"),
                ):
                    due = str(deliv.get(key) or "").strip()
                    day, clock = schedule_stamp(due, tz)
                    if not day:
                        continue
                    if kind == "delivery":
                        # The project stores a mirror of the source delivery date.
                        seen_deadlines.add((slug, due[:10]))
                    items.append({
                        "id": f"r5-{prefix}-{deliv['id']}",
                        "project_slug": slug,
                        "project_name": visible_projects[slug],
                        "workflow_id": "",
                        "task_id": "",
                        "title": f"{label}：{deliv.get('title') or '交付物'}",
                        "kind": kind,
                        "source_kind": kind,
                        "target_route": f"/projects/{slug}",
                        "editable": False,
                        "note": deliv.get("current_step") or "",
                        "status": deliv.get("status") or "",
                        "due": due,
                        "original_due": due,
                        "date": day,
                        "time": clock,
                        "state": deliv.get("status") or "open",
                        "actor": deliv.get("owner") or "",
                        "at_risk": False,
                        "slipped": False,
                    })

        # 4. Personal schedules (site_kv.schedule) & project deadlines
        with self.db._connect() as conn:
            kv_row = conn.execute(
                "SELECT value_json, revision FROM site_kv WHERE key='schedule'"
            ).fetchone() if personal_read else None
            if kv_row:
                schedule_revision = int(kv_row["revision"] or 0)
                env = _json_load(kv_row["value_json"], {})
                for entry in (env.get("items") or []):
                    if not isinstance(entry, dict):
                        continue
                    edate = str(entry.get("date") or "").strip()
                    if not edate:
                        continue
                    etime = str(entry.get("time") or "").strip()
                    source_zone = str(entry.get("timezone") or tz.key)
                    due = f"{edate}T{etime}:00" if etime else edate
                    day, clock = schedule_stamp(due, tz, source_zone)
                    if not day:
                        continue
                    items.append({
                        "id": str(entry.get("id") or ""),
                        "project_slug": "",
                        "project_name": "个人日程",
                        "workflow_id": "",
                        "task_id": "",
                        "title": str(entry.get("title") or ""),
                        "kind": "personal",
                        "source_kind": "personal",
                        "target_route": "",
                        "editable": personal_write and entry.get("status") != "cancelled",
                        "timezone": source_zone,
                        "note": str(entry.get("note") or ""),
                        "status": str(entry.get("status") or "scheduled"),
                        "due": due,
                        "original_due": due,
                        "date": day,
                        "time": clock,
                        "state": str(entry.get("status") or "scheduled"),
                        "actor": "",
                        "at_risk": False,
                        "slipped": False,
                    })
            for p_row in conn.execute("SELECT slug, deadline, status FROM projects WHERE deadline != ''"):
                p_slug = p_row["slug"]
                dl = str(p_row["deadline"] or "").strip()
                if p_slug not in visible_projects or (p_slug, dl[:10]) in seen_deadlines:
                    continue
                p_name = visible_projects[p_slug]
                day, clock = schedule_stamp(dl, tz)
                if not day:
                    continue
                items.append({
                    "id": f"deadline-{p_slug}",
                    "project_slug": p_slug,
                    "project_name": p_name,
                    "workflow_id": "",
                    "task_id": "",
                    "title": f"项目截止：{p_name}",
                    "kind": "deadline",
                    "source_kind": "deadline",
                    "target_route": f"/projects/{p_slug}",
                    "editable": False,
                    "note": "",
                    "status": p_row["status"] or "",
                    "due": dl,
                    "original_due": dl,
                    "date": day,
                    "time": clock,
                    "state": p_row["status"] or "",
                    "actor": "",
                    "at_risk": False,
                    "slipped": False,
                })

        for item in items:
            if item["slipped"]:
                original = schedule_stamp(item["original_due"], tz, "Asia/Shanghai")
                item["delayed"] = bool(original[0]) and (item["date"], item["time"]) > original
            item["completed"] = item["state"] in {
                "accepted", "completed", "done", "archived", "完成", "已完成", "已交付", "归档", "已归档",
            }
            item["overdue"] = (
                item["kind"] not in {"personal", "handoff"} and not item["completed"]
                and item["state"] != "cancelled"
                and (item["date"] < today_str or (
                    item["date"] == today_str and bool(item["time"]) and item["time"] < now.strftime("%H:%M")
                ))
            )
        items.sort(key=lambda x: (x["date"], x["time"], x["id"]))
        return {
            "ok": True,
            "timezone": tz.key,
            "can_edit_personal": personal_write,
            "today": today_str,
            "schedule_revision": schedule_revision,
            "items": items,
            "unscheduled": unscheduled,
            "unscheduled_groups": unscheduled_groups(unscheduled),
        }
