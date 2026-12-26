"""HTTP API for R6 multi-agent task collaboration, workflows, handoffs, and reuse."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from loomind_bench.core.r6_store import R6Error
from loomind_bench.web.auth import check_csrf, extract_role_from_request, principal_from_request


_TOOL_HELP = {
    "loomind_register": "发现、预览和登记面板、工作流及绑定，查询分项回执",
    "loomind_workflow": "读取架构，校验、提议或修改任务和依赖",
    "loomind_work": "预检、领取、上报、复核、交接与跨项目发现",
    "loomind_requests": "查看协作指令、认领并提交提案",
    "loomind_claim": "认领项目或任务",
    "loomind_release": "释放项目或归还任务",
    "loomind_progress": "记录项目进展或任务动作",
    "loomind_app": "发现能力、预览与发布应用",
    "loomind_data": "按授权读取和更新业务记录",
    "loomind_pages": "列出页面",
    "loomind_page": "读取页面定义和数据",
    "loomind_page_write": "按版本写入自定义页面数据",
    "loomind_components": "查询组件目录",
    "loomind_page_component": "增删改页面组件",
    "loomind_page_layout": "读取和更新页面布局",
    "loomind_status": "查看工作台状态与占用",
    "loomind_timeline": "查看近期动态",
    "loomind_connections": "检查采集连接和数据时效",
    "loomind_idea": "创建或更新想法",
    "loomind_decision": "登记待确认的决定",
    "loomind_schedule": "添加或更新个人日程",
    "loomind_project_detail": "更新项目模块、问题与资料",
}


def create_r6_router(cfg, r6, builder=None, *, mcp) -> APIRouter:
    router = APIRouter(prefix="/api/v1/r6")

    def auth(request: Request, min_role: str = "read"):
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        if min_role == "write" and role != "write":
            raise HTTPException(status_code=403, detail="Write token required")
        principal = principal_from_request(request, cfg)
        check_csrf(request, src)
        return role, principal

    def _instance(request: Request, body: Optional[Dict[str, Any]] = None) -> str:
        hdr = request.headers.get("X-Loomind-Instance", "").strip()
        if hdr:
            return hdr
        return str((body or {}).get("instance_id") or "").strip()

    def _respond(result: Dict[str, Any]) -> Dict[str, Any]:
        if not result.get("ok"):
            status = int(result.get("status") or 422)
            raise HTTPException(status_code=status, detail=result)
        return result

    # ── Collaboration Overview & Task Detail ────────────────────────────

    @router.get("/collaboration")
    async def r6_collaboration(request: Request, project_slug: str = Query(default="")):
        _role, principal = auth(request, "read")
        return _respond(r6.collaboration_view(principal, project_slug=project_slug))

    @router.get("/mcp-info")
    async def r6_mcp_info(request: Request):
        _role, principal = auth(request, "read")
        collab = r6.collaboration_view(principal)
        if not collab.get("ok"):
            return _respond(collab)
        return {
            "ok": True,
            "endpoint_path": "/mcp",
            "auth_required": bool(getattr(getattr(cfg, "auth", None), "enabled", False)),
            "active_agent_count": len(collab.get("active_runs") or []),
            "recent_events": (collab.get("recent_events") or [])[:15],
            "oauth_enabled": cfg.oauth.enabled,
            "tools": [
                {"name": tool.name, "summary": _TOOL_HELP.get(tool.name, (tool.description or "").split("\n")[0])}
                for tool in await mcp.list_tools()
            ],
        }

    @router.get("/tasks/{project_slug}/{task_id}")
    async def r6_task_detail(request: Request, project_slug: str, task_id: str, workflow_id: str = Query(default="")):
        _role, principal = auth(request, "read")
        return _respond(r6.task_detail_view(project_slug, task_id, principal, workflow_id=workflow_id))

    @router.get("/tasks/{project_slug}/{task_id}/resume")
    async def r6_task_resume(request: Request, project_slug: str, task_id: str, workflow_id: str = Query(default="")):
        _role, principal = auth(request, "read")
        return _respond(r6.task_resume_pack(project_slug, task_id, principal, workflow_id=workflow_id, instance_id=_instance(request)))

    @router.get("/changes")
    async def r6_changes(request: Request, project_slug: str = Query(...), cursor: str = Query(default=""),
                         workflow_id: str = Query(default=""), task_id: str = Query(default=""),
                         max_bytes: int = Query(default=2048)):
        _role, principal = auth(request, "read")
        return _respond(r6.get_changes(project_slug, principal, cursor=cursor, workflow_id=workflow_id,
                                       task_id=task_id, max_bytes=max_bytes))

    @router.get("/bindings/{app_id}")
    def panel_bindings(app_id: str, request: Request):
        _, p = auth(request)
        if not builder or not p.allows("read", "page:"+app_id):
            return {"bindings": []}
        import json
        with r6.db._connect() as conn:
            rows = conn.execute("SELECT * FROM r7_bindings WHERE app_id=? ORDER BY rowid", (app_id,)).fetchall()
        if not rows:
            return {"bindings": []}
        from loomind_bench.core.builder import BuilderError
        try:
            builder.discover(p, app_id)
        except BuilderError:
            return {"bindings": []}
        result, live, designs = [], {}, {}
        for row in rows:
            project, wf = row["project_slug"], row["workflow_id"]
            if not r6.can(p, project, "read"):
                continue
            cfg_view = json.loads(row["config"])
            revision = cfg_view.get("revision")
            entry = dict(cfg_view, project_slug=project)
            if revision:
                doc = r6.get_workflow(project, wf, p, revision=revision)
                if not doc.get("ok"):
                    continue
                graph = doc["graph"]
                tasks = [dict(t, task_id=t["id"], workflow_id=wf, project_slug=project, active_run=None,
                              preflight={"state": "definition"}, ui_state="definition", status="definition")
                         for t in graph["tasks"]]
                flow = dict(workflow_id=wf, project_slug=project, title=graph.get("title", wf),
                            revision=revision, tasks=tasks, edges=graph["edges"], mermaid=doc["mermaid"])
                architecture = dict(workflow_id=wf, title=flow["title"], revision=revision,
                                    architecture=graph.get("architecture"))
            else:
                if project not in live:
                    live[project] = r6.collaboration_view(p, project_slug=project).get("workflows", [])
                    designs[project] = r6.project_architecture(project, p).get("workflows", [])
                flow = next((w for w in live[project] if w["workflow_id"] == wf), None)
                architecture = next((w for w in designs[project] if w["workflow_id"] == wf), None)
                if not flow or not architecture or architecture["revision"] != flow["revision"]:
                    continue
            if cfg_view.get("task_ref_field"):
                entry["task_ids"] = [t["task_id"] for t in flow["tasks"]]
            elif cfg_view["type"] == "WorkflowGraph":
                entry["workflow"] = flow
            else:
                entry["panel"] = dict(ok=True, project_slug=project, architecture_sources=[architecture], tasks=flow["tasks"])
            result.append(entry)
        return {"bindings": result}

    @router.get("/projects/{project_slug}/delegation")
    def grants(project_slug: str, request: Request):
        _, p = auth(request)
        if not r6.can(p, project_slug, "manage") or r6.r5.get_scene_id() != "personal":
            return {"agents": []}
        with r6.db._connect() as conn:
            granted = {r[0] for r in conn.execute("SELECT agent FROM r7_delegations WHERE project_slug=?", (project_slug,))}
        return {"agents": [{"id": "agent:"+k, "enabled": "agent:"+k in granted}
                           for k,v in cfg.auth.agents.items() if v.role=="write"]}

    @router.post("/projects/{project_slug}/delegation")
    def grant(project_slug: str, request: Request, body: Dict[str, Any]):
        from loomind_bench.core.r7_registration import delegate
        _, p = auth(request,"write")
        return _respond(delegate(r6,project_slug,p,str(body.get("agent","")),body.get("enabled") is True))

    @router.post("/tasks/{project_slug}/{task_id}/change")
    def change(project_slug: str, task_id: str, request: Request, body: Dict[str, Any]):
        _, p = auth(request, "write")
        return _respond(r6.change_basis(project_slug, str(body.get("workflow_id","")), task_id, p,
                        action=str(body.get("action","")), text=str(body.get("text","")),
                        impact=str(body.get("impact","info")), instance_id=_instance(request,body),
                        run_id=str(body.get("run_id","")), lease_epoch=body.get("lease_epoch"),
                        expected_revision=body.get("expected_revision"), change_seq=body.get("change_seq"),
                        request_id=str(body.get("request_id",""))))

    @router.post("/tasks/{project_slug}/{task_id}/submit")
    async def r6_submit_task(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.submit_task(
            project_slug, task_id, principal,
            workflow_id=str(body.get("workflow_id") or ""),
            run_id=str(body.get("run_id") or ""),
            instance_id=_instance(request, body),
            lease_epoch=body.get("lease_epoch"),
            summary=str(body.get("summary") or ""),
            changes_summary=str(body.get("changes_summary") or ""),
            outputs=body.get("outputs"),
            artifacts=body.get("artifacts"),
            verification_evidence=str(body.get("verification_evidence") or ""),
            mark_verified=bool(body.get("mark_verified")),
            untested=body.get("untested"),
            risks=body.get("risks"),
            next_action=str(body.get("next_action") or ""),
            target_tasks=body.get("target_tasks"),
            by=str(body.get("by") or ""),
            request_id=str(body.get("request_id") or ""),
            release_after=bool(body.get("release_after")),
        ))

    @router.post("/artifacts")
    async def r6_register_artifact(request: Request):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.register_artifact(
            str(body.get("project_slug") or ""), principal,
            label=str(body.get("label") or ""),
            kind=str(body.get("kind") or "report"),
            version=str(body.get("version") or "1"),
            workflow_id=str(body.get("workflow_id") or ""),
            task_id=str(body.get("task_id") or ""),
            ref_uri=str(body.get("ref_uri") or ""),
            git_repo=str(body.get("git_repo") or ""),
            git_commit=str(body.get("git_commit") or ""),
            content_base64=str(body.get("content_base64") or ""),
            filename=str(body.get("filename") or ""),
            mime=str(body.get("mime") or ""),
            note=str(body.get("note") or ""),
            by=str(body.get("by") or ""),
            artifact_id=str(body.get("artifact_id") or ""),
        ))

    @router.get("/projects/{project_slug}/panel")
    async def r6_project_panel(request: Request, project_slug: str):
        _role, principal = auth(request, "read")
        return _respond(r6.project_r6_panel(project_slug, principal))

    @router.get("/schedule")
    async def r6_schedule(request: Request, timezone: str = Query(default="Asia/Shanghai")):
        _role, principal = auth(request, "read")
        return _respond(r6.schedule_r6_view(principal, tz_name=timezone))

    # ── Workflows & Drafts ──────────────────────────────────────────────

    @router.get("/workflows/{project_slug}/{workflow_id}")
    async def r6_get_workflow(request: Request, project_slug: str, workflow_id: str,
                              revision: Optional[int] = Query(default=None),
                              format: str = Query(default="graph")):
        _role, principal = auth(request, "read")
        return _respond(r6.get_workflow(project_slug, workflow_id, principal, revision=revision, fmt=format))

    @router.post("/workflows/{project_slug}/preview")
    def r6_preview_workflow(request: Request, project_slug: str, body: Dict[str, Any]):
        _role, principal = auth(request, "read")
        return r6.preview_workflow(project_slug, principal, graph=body.get("graph"), changes=body.get("changes"))

    @router.post("/workflows/{project_slug}/validate")
    async def r6_validate_workflow(request: Request, project_slug: str):
        _role, principal = auth(request, "read")
        body = await request.json()
        return r6.validate_workflow(
            project_slug, principal,
            input_format=str(body.get("format") or ""),
            diagram=body.get("diagram"),
            graph=body.get("graph"),
            task_fields=body.get("task_fields"),
            edge_fields=body.get("edge_fields"),
            title=str(body.get("title") or ""),
            timezone_name=str(body.get("timezone") or "Asia/Shanghai"),
            source_ref=body.get("source_ref"),
        )

    @router.post("/workflows/{project_slug}/{workflow_id}/propose")
    async def r6_propose_workflow(request: Request, project_slug: str, workflow_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.propose_workflow(
            project_slug, workflow_id, principal,
            expected_revision=int(body.get("expected_revision") or 0),
            request_id=str(body.get("request_id") or ""),
            instance_id=_instance(request, body),
            input_format=str(body.get("format") or ""),
            diagram=body.get("diagram"),
            graph=body.get("graph"),
            task_fields=body.get("task_fields"),
            edge_fields=body.get("edge_fields"),
            title=str(body.get("title") or ""),
            timezone_name=str(body.get("timezone") or "Asia/Shanghai"),
            source_ref=body.get("source_ref"),
            by=str(body.get("by") or ""),
        ))

    @router.post("/workflows/{project_slug}/{workflow_id}/patch")
    async def r6_patch_workflow(request: Request, project_slug: str, workflow_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.patch_workflow(
            project_slug, workflow_id, body.get("changes") or [], principal,
            expected_revision=int(body.get("expected_revision") or 0),
            request_id=str(body.get("request_id") or ""),
            instance_id=_instance(request, body),
            by=str(body.get("by") or ""),
            auto_approve=bool(body.get("auto_approve")),
            review_note=str(body.get("review_note") or ""),
        ))

    @router.post("/drafts/{draft_id}/approve")
    async def r6_approve_draft(request: Request, draft_id: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.approve_draft(draft_id, principal, note=str(body.get("note") or "")))

    @router.post("/drafts/{draft_id}/reject")
    async def r6_reject_draft(request: Request, draft_id: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.reject_draft(draft_id, principal, note=str(body.get("note") or "")))

    # ── Task Execution, Messages, Submissions, Handoffs ─────────────────

    @router.post("/tasks/{project_slug}/{task_id}/preflight")
    async def r6_preflight(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "read")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.preflight(
            project_slug, task_id, principal,
            workflow_id=str(body.get("workflow_id") or ""),
            instance_id=_instance(request, body),
        ))

    @router.post("/tasks/{project_slug}/{task_id}/claim")
    async def r6_claim_task(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.claim_task(
            project_slug, task_id, principal,
            workflow_id=str(body.get("workflow_id") or ""),
            instance_id=_instance(request, body),
            by=str(body.get("by") or ""),
            note=str(body.get("note") or ""),
            goal=str(body.get("goal") or ""),
            eta=str(body.get("eta") or ""),
            ttl_min=int(body.get("ttl_min") or 30),
            writes=body.get("writes"),
            reads=body.get("reads"),
            read_only=body.get("read_only"),
            instruction_id=str(body.get("instruction_id") or ""),
            expected_revision=body.get("expected_revision"),
            takeover_run=str(body.get("takeover_run") or ""),
            heartbeat_enabled=bool(body.get("heartbeat_enabled")),
            request_id=str(body.get("request_id") or ""),
        ))

    @router.post("/tasks/{project_slug}/{task_id}/progress")
    async def r6_progress_task(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.progress_task(
            project_slug, task_id, str(body.get("text") or ""), principal,
            workflow_id=str(body.get("workflow_id") or ""),
            run_id=str(body.get("run_id") or ""),
            instance_id=_instance(request, body),
            lease_epoch=body.get("lease_epoch"),
            next_step=body.get("next_step"),
            eta=body.get("eta"),
            by=str(body.get("by") or ""),
            state=body.get("state"),
            request_id=str(body.get("request_id") or ""),
        ))

    @router.post("/tasks/{project_slug}/{task_id}/release")
    async def r6_release_task(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.release_task(
            project_slug, task_id, principal,
            workflow_id=str(body.get("workflow_id") or ""),
            run_id=str(body.get("run_id") or ""),
            instance_id=_instance(request, body),
            lease_epoch=body.get("lease_epoch"),
            force=bool(body.get("force")),
            reason=str(body.get("reason") or ""),
            recovery_note=str(body.get("recovery_note") or ""),
            by=str(body.get("by") or ""),
            cancel=bool(body.get("cancel")),
        ))

    @router.post("/tasks/{project_slug}/{task_id}/messages")
    async def r6_send_message(request: Request, project_slug: str, task_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.send_message(
            project_slug, task_id, str(body.get("body") or ""), principal,
            workflow_id=str(body.get("workflow_id") or ""),
            from_task=str(body.get("from_task") or ""),
            kind=str(body.get("kind") or "info"),
            dependency_ref=str(body.get("dependency_ref") or ""),
            basis_version=str(body.get("basis_version") or ""),
            expected_action=str(body.get("expected_action") or ""),
            refs=body.get("refs"),
            reply_to=str(body.get("reply_to") or ""),
            instance_id=_instance(request, body),
            by=str(body.get("by") or ""),
            request_id=str(body.get("request_id") or ""),
        ))

    @router.post("/submissions/{submission_id}/verify")
    async def r6_verify_submission(request: Request, submission_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.verify_submission(submission_id, principal, evidence=str(body.get("evidence") or "")))

    @router.post("/submissions/{submission_id}/accept")
    async def r6_accept_submission(request: Request, submission_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.accept_submission(
            submission_id, str(body.get("decision") or "accepted"), principal,
            note=str(body.get("note") or ""),
        ))

    @router.post("/handoffs/{handoff_id}/acknowledge")
    async def r6_ack_handoff(request: Request, handoff_id: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.acknowledge_handoff(
            handoff_id, str(body.get("target_task") or ""), principal,
            instance_id=_instance(request, body),
            run_id=str(body.get("run_id") or ""),
            note=str(body.get("note") or ""),
        ))

    @router.get("/artifacts/{artifact_id}/download")
    async def r6_download_artifact(request: Request, artifact_id: str, version: str = ""):
        _role, principal = auth(request, "read")
        try:
            path, mime, label = r6.get_artifact_download(artifact_id, principal, version=version)
        except R6Error as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc
        return FileResponse(path, media_type=mime, filename=label,
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    # ── Ideas Conversion & Cross-Project Discovery / Reuse ──────────────

    @router.post("/ideas/{idea_slug}/convert")
    async def r6_convert_idea(request: Request, idea_slug: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.convert_idea_to_task(
            idea_slug, str(body.get("project_slug") or ""), principal,
            workflow_id=str(body.get("workflow_id") or "adhoc"),
            task_id=str(body.get("task_id") or ""),
            due=str(body.get("due") or ""),
        ))

    @router.get("/discover")
    async def r6_discover(request: Request, q: str = Query(default=""), exclude: str = Query(default=""),
                          limit: int = Query(default=10)):
        _role, principal = auth(request, "read")
        return r6.discover_projects(principal, query=q, exclude_project=exclude, limit=limit)

    @router.post("/reuse")
    async def r6_propose_reuse(request: Request):
        _role, principal = auth(request, "write")
        body = await request.json()
        return _respond(r6.propose_reuse(
            str(body.get("source_project") or ""),
            str(body.get("source_artifact_id") or ""),
            str(body.get("source_version") or ""),
            str(body.get("target_project") or ""),
            principal,
            target_workflow=str(body.get("target_workflow") or ""),
            target_task=str(body.get("target_task") or ""),
            rationale=str(body.get("rationale") or ""),
            scope=str(body.get("scope") or ""),
            limitations=str(body.get("limitations") or ""),
            verification=str(body.get("verification") or ""),
        ))

    @router.post("/reuse/{relation_id}/{action}")
    async def r6_review_reuse(request: Request, relation_id: str, action: str):
        _role, principal = auth(request, "write")
        body = await request.json() if (await request.body()) else {}
        return _respond(r6.review_reuse(relation_id, action, principal, note=str(body.get("note") or "")))

    return router
