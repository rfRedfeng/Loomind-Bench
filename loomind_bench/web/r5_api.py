"""HTTP API for the R5 reading, evidence, review and collaboration views."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from loomind_bench.web.auth import check_csrf, extract_role_from_request, principal_from_request


def display_author(principal) -> str:
    if principal is None:
        return "本地用户"
    if principal.kind == "service":
        return "本地用户"
    return principal.actor_label or principal.principal_id


def create_r5_router(cfg, r5, r6=None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/r5")

    def auth(request: Request, min_role: str = "read"):
        role, src = extract_role_from_request(request, cfg)
        if role is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        if min_role == "write" and role != "write":
            raise HTTPException(status_code=403, detail="Write token required")
        principal = principal_from_request(request, cfg)
        check_csrf(request, src)
        return role, principal

    def fail(exc: Exception) -> HTTPException:
        if isinstance(exc, HTTPException):
            return exc
        if isinstance(exc, KeyError):
            return HTTPException(status_code=404, detail="记录不存在")
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=403, detail=str(exc) or "没有权限")
        if isinstance(exc, RuntimeError):
            text = str(exc)
            if text.startswith("name_conflict:"):
                slug = text.split(":", 1)[1]
                return HTTPException(status_code=409, detail=f"已有同名项目（{slug}），请确认是否更新现有项目")
            if text == "request_closed":
                return HTTPException(status_code=409, detail="指令已撤销或关闭")
            return HTTPException(status_code=409, detail="内容已被其他会话修改，请刷新后重试")
        return HTTPException(status_code=422, detail=str(exc) or "请求内容无效")

    def project_or_404(slug: str):
        project = r5.db.get_project(slug)
        if not project:
            raise HTTPException(status_code=404, detail="项目不存在")
        return project

    def require_project(principal, slug: str, action: str):
        project = project_or_404(slug)
        if not r5.can(principal, slug, action, project):
            if action == "read":
                raise HTTPException(status_code=403, detail="没有查看该项目的权限")
            raise HTTPException(status_code=403, detail="当前身份没有执行该操作的权限")
        return project

    def proposal_permission(proposal, principal, action: str = "edit") -> None:
        if proposal is None:
            raise HTTPException(status_code=404, detail="提案不存在")
        slug = proposal.get("project_slug") or ""
        if proposal.get("kind") == "create_project" and not slug:
            if principal.kind in {"service"} or principal.principal_id in {proposal.get("created_by")}:
                return
            if principal.kind == "human" and "write" in principal.permissions:
                return
            raise HTTPException(status_code=403, detail="没有处理该提案的权限")
        if not r5.can(principal, slug, "edit"):
            raise HTTPException(status_code=403, detail="没有编辑该项目的权限")

    # ── scene templates ──────────────────────────────────────────────────

    @router.get("/scene")
    async def r5_scene(request: Request):
        _role, principal = auth(request, "read")
        return {"scene": r5.get_scene(),
                "scenes": [{"id": t["id"], "label": t["label"]} for t in r5._templates["by_id"].values()],
                "can_manage_site": r5.can(principal, "", "create_project")}

    @router.post("/scene")
    async def r5_set_scene(request: Request):
        _role, principal = auth(request, "write")
        if not r5.can(principal, "", "create_project"):
            raise HTTPException(status_code=403, detail="没有切换工作区模板的权限")
        body = await request.json()
        try:
            scene = r5.set_scene(str((body or {}).get("scene") or ""))
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "scene": scene}

    # ── home / project ──────────────────────────────────────────────────

    @router.get("/home")
    async def r5_home(request: Request) -> Dict[str, Any]:
        _role, principal = auth(request, "read")
        payload = r5.home_payload(principal)
        if r6 is not None:
            try:
                collab = r6.collaboration_view(principal)
                if collab.get("ok"):
                    payload["collab_summary"] = {
                        "state_counts": collab.get("state_counts") or {},
                        "active_run_count": len(collab.get("active_runs") or []),
                        "conflict_count": len(collab.get("conflicts") or []),
                        "draft_count": len(collab.get("drafts") or []),
                        "handoff_available_count": sum(1 for h in (collab.get("handoffs") or []) if h.get("status") == "available"),
                        "conflicts": (collab.get("conflicts") or [])[:4],
                        "pending_submissions": [
                            {
                                "project_slug": t["project_slug"],
                                "project_name": t["project_name"],
                                "workflow_id": t["workflow_id"],
                                "task_id": t["task_id"],
                                "title": t["title"],
                            }
                            for t in (collab.get("tasks") or [])
                            if t.get("display_state") == "submitted"
                        ][:4],
                    }
                sched = r6.schedule_r6_view(principal)
                if sched.get("ok"):
                    today = sched.get("today") or payload.get("today") or ""
                    payload["upcoming_schedule"] = [
                        it for it in (sched.get("items") or [])
                        if (it.get("date") or "") >= today and it.get("status") != "cancelled"
                    ][:6]
            except Exception:
                pass
        return payload

    @router.get("/projects")
    async def r5_projects(request: Request) -> Dict[str, Any]:
        _role, principal = auth(request, "read")
        return {"projects": r5._project_cards(r5.db.list_projects(), principal)}

    @router.put("/project-preferences")
    async def project_preference(request: Request, body: Dict[str, Any]):
        _, principal = auth(request, "write")
        slug = body.get("slug", "")
        if not isinstance(slug, str):
            raise HTTPException(status_code=422, detail="项目标识无效")
        if slug:
            require_project(principal, slug, "read")
        try:
            return r5.db.set_project_preference(principal.principal_id, slug, body.get("field"), body.get("value"))
        except ValueError as exc:
            raise fail(exc) from exc

    @router.get("/projects/{slug}")
    async def r5_project(request: Request, slug: str) -> Dict[str, Any]:
        _role, principal = auth(request, "read")
        try:
            return r5.project_payload(slug, principal)
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/projects/{slug}/content")
    async def r5_save_content(request: Request, slug: str):
        _role, principal = auth(request, "write")
        project = require_project(principal, slug, "edit")
        body = await request.json()
        data = (body or {}).get("data")
        if not isinstance(data, dict):
            raise HTTPException(status_code=422, detail="data 必须是对象")
        expected = (body or {}).get("expected_revision")
        if expected is not None and type(expected) is not int:
            raise HTTPException(status_code=422, detail="expected_revision 必须是整数")
        try:
            saved = r5.save_content(slug, data, expected_revision=expected,
                                    request_id=str(body.get("request_id") or ""),
                                    actor=display_author(principal), source="面板编辑")
            return {"ok": True, "content": saved, "project": r5.project_payload(slug, principal)}
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/projects/{slug}/reschedule")
    async def r5_reschedule(request: Request, slug: str):
        _role, principal = auth(request, "write")
        require_project(principal, slug, "edit")
        body = await request.json()
        fields = {k: (body or {}).get(k) for k in ("due_review", "due_delivery", "owner", "deliverable_id") if k in (body or {})}
        if not fields:
            raise HTTPException(status_code=422, detail="请提供要调整的期限")
        try:
            response = r5.apply_project_update(
                slug, fields, principal,
                request_id=str((body or {}).get("request_id") or ""),
                source=str((body or {}).get("source") or "面板调整期限"),
            )
            return {**response, "project": r5.project_payload(slug, principal)}
        except Exception as exc:
            raise fail(exc) from exc

    @router.patch("/deliverables/{item_id}")
    async def r5_update_deliverable(request: Request, item_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_deliverables WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="交付项不存在")
        slug = row["project_slug"]
        require_project(principal, slug, "edit")
        body = await request.json()
        payload = dict(body or {})
        payload["id"] = item_id
        payload["project_slug"] = slug
        try:
            saved = r5.save_deliverable(payload, mode="update")
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "deliverable": saved}

    # ── evidence uploads, notes, acceptance ─────────────────────────────

    @router.post("/projects/{slug}/evidence")
    async def r5_upload_evidence(request: Request, slug: str):
        _role, principal = auth(request, "write")
        require_project(principal, slug, "edit")
        body = await request.json()
        try:
            saved = r5.upload_evidence(slug, body or {}, principal,
                                       request_id=str((body or {}).get("request_id") or ""))
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "evidence": saved, "project": r5.project_payload(slug, principal)}

    @router.patch("/evidence/{item_id}")
    async def r5_update_evidence(request: Request, item_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="成果版本不存在")
        require_project(principal, row["project_slug"], "edit")
        body = await request.json()
        try:
            saved = r5.update_evidence(item_id, body or {})
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "evidence": saved}

    @router.post("/evidence/{item_id}/acceptance")
    async def r5_accept_evidence(request: Request, item_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_evidence WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="成果版本不存在")
        require_project(principal, row["project_slug"], "accept")
        body = await request.json()
        try:
            saved = r5.accept_evidence(item_id, str((body or {}).get("decision") or ""),
                                       str((body or {}).get("note") or ""), display_author(principal))
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "evidence": saved}

    # ── project members ─────────────────────────────────────────────────

    @router.get("/projects/{slug}/members")
    async def r5_members(request: Request, slug: str):
        _role, principal = auth(request, "read")
        project = require_project(principal, slug, "manage")
        return {"members": r5.members(slug), "my_role": r5.role_for(principal, slug, project)}

    @router.post("/projects/{slug}/members")
    async def r5_save_member(request: Request, slug: str):
        _role, principal = auth(request, "write")
        require_project(principal, slug, "manage")
        body = await request.json()
        try:
            member = r5.save_member(slug, body or {})
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "member": member, "members": r5.members(slug)}

    @router.delete("/projects/{slug}/members/{principal_id}")
    async def r5_remove_member(request: Request, slug: str, principal_id: str):
        _role, principal = auth(request, "write")
        require_project(principal, slug, "manage")
        try:
            removed = r5.remove_member(slug, principal_id)
        except Exception as exc:
            raise fail(exc) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="成员不存在")
        return {"ok": True, "members": r5.members(slug)}

    # ── documents, annotations, review, versions ────────────────────────

    @router.get("/documents/{doc_id}")
    async def r5_document(request: Request, doc_id: str, version: Optional[int] = Query(default=None)):
        _role, principal = auth(request, "read")
        try:
            return r5.document_payload(doc_id, view_version=version, principal=principal)
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/documents/{doc_id}/annotations")
    async def r5_add_annotation(request: Request, doc_id: str):
        _role, principal = auth(request, "write")
        doc = r5.document_row(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="文稿不存在")
        require_project(principal, doc["project_slug"], "comment")
        body = await request.json()
        try:
            requested_version = (body or {}).get("version")
            if requested_version is not None and int(requested_version) != int(doc["current_version"]):
                raise HTTPException(status_code=422, detail="只能对当前稿添加批注")
            saved = r5.add_annotation(
                doc_id, body or {}, author_id=principal.principal_id,
                author_label=display_author(principal),
                request_id=str((body or {}).get("request_id") or ""),
            )
            return {"ok": True, "annotation": saved,
                    "document": r5.document_payload(doc_id, principal=principal)}
        except Exception as exc:
            raise fail(exc) from exc

    @router.delete("/documents/{doc_id}/annotations/{ann_id}")
    async def r5_delete_annotation(request: Request, doc_id: str, ann_id: str):
        _role, principal = auth(request, "write")
        doc = r5.document_row(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="文稿不存在")
        require_project(principal, doc["project_slug"], "comment")
        with r5.db._connect() as conn:
            row = conn.execute(
                "SELECT * FROM r5_doc_annotations WHERE id=? AND doc_id=? AND status='active'",
                (ann_id, doc_id),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="批注不存在或已撤回")
        if row["author_id"] != principal.principal_id and not r5.can(principal, doc["project_slug"], "manage"):
            raise HTTPException(status_code=403, detail="只能撤回自己写的批注")
        try:
            r5.delete_annotation(doc_id, ann_id)
            return {"ok": True, "document": r5.document_payload(doc_id, principal=principal)}
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/documents/{doc_id}/review")
    async def r5_review(request: Request, doc_id: str):
        _role, principal = auth(request, "write")
        doc = r5.document_row(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="文稿不存在")
        if not r5.get_scene().get("review_enabled", True):
            raise HTTPException(status_code=422, detail="当前场景未启用送审")
        require_project(principal, doc["project_slug"], "review")
        body = await request.json()
        expected = (body or {}).get("expected_version")
        if expected is not None and type(expected) is not int:
            raise HTTPException(status_code=422, detail="expected_version 必须是整数")
        try:
            r5.set_review(
                doc_id, str((body or {}).get("action") or ""), str((body or {}).get("note") or ""),
                display_author(principal), request_id=str((body or {}).get("request_id") or ""),
                principal_id=principal.principal_id, expected_version=expected,
            )
            payload = r5.document_payload(doc_id, principal=principal)
            return {"ok": True, "document": payload}
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/documents/{doc_id}/versions")
    async def r5_create_version(request: Request, doc_id: str):
        _role, principal = auth(request, "write")
        doc = r5.document_row(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="文稿不存在")
        require_project(principal, doc["project_slug"], "edit")
        body = await request.json()
        base = (body or {}).get("base_version")
        blocks = (body or {}).get("blocks")
        if type(base) is not int or not isinstance(blocks, list):
            raise HTTPException(status_code=422, detail="请提供 base_version 与 blocks")
        try:
            r5.create_version(
                doc_id, base_version=base, blocks=blocks,
                summary=str((body or {}).get("summary") or ""),
                responses=(body or {}).get("responses") if isinstance((body or {}).get("responses"), list) else [],
                author=display_author(principal),
                request_id=str((body or {}).get("request_id") or ""),
                principal_id=principal.principal_id,
            )
            return {"ok": True, "document": r5.document_payload(doc_id, principal=principal)}
        except Exception as exc:
            raise fail(exc) from exc

    # ── requests, agent proposals and confirmation ─────────────────────

    @router.get("/requests")
    async def r5_list_requests(request: Request, status: str = "", slug: str = ""):
        _role, principal = auth(request, "read")
        include_done = status in {"all", "processed", "withdrawn", "cancelled"}
        rows = r5.requests(slug=slug or None, include_done=include_done, principal=principal)
        if status and status != "all":
            rows = [row for row in rows if row.get("status") == status]
        return {"requests": rows}

    @router.post("/requests")
    async def r5_create_request(request: Request):
        _role, principal = auth(request, "write")
        body = await request.json()
        slug = str((body or {}).get("project_slug") or "")
        if slug:
            require_project(principal, slug, "edit")
        elif not r5._can_panel_request(principal):
            raise HTTPException(status_code=403, detail="当前身份不能提交面板指令")
        try:
            saved = r5.create_request(body or {}, author=display_author(principal),
                                      author_id=principal.principal_id)
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "request": saved}

    @router.post("/requests/{request_id}/claim")
    async def r5_claim_request(request: Request, request_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="指令不存在")
        if not r5.can_handle_request(principal, row):
            raise HTTPException(status_code=403, detail="没有领取该指令的权限")
        try:
            return {"ok": True, "request": r5.claim_request(request_id, principal)}
        except Exception as exc:
            raise fail(exc) from exc

    @router.post("/requests/{request_id}/proposal")
    async def r5_request_proposal(request: Request, request_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="指令不存在")
        if not r5.can_handle_request(principal, row):
            raise HTTPException(status_code=403, detail="当前身份不能提交提案")
        body = await request.json()
        payload = dict(body or {})
        payload["request_id"] = request_id
        payload.setdefault("project_slug", row["project_slug"] or "")
        try:
            return {"ok": True, "proposal": r5.create_proposal(payload, principal, source="agent")}
        except Exception as exc:
            raise fail(exc) from exc

    @router.delete("/requests/{request_id}")
    async def r5_withdraw_request(request: Request, request_id: str):
        _role, principal = auth(request, "write")
        with r5.db._connect() as conn:
            row = conn.execute("SELECT * FROM r5_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="指令不存在")
        author_id = row["author_id"] or ""
        if author_id and author_id != principal.principal_id:
            allowed = r5.can(principal, "", "create_project")
            if row["project_slug"]:
                allowed = allowed or r5.can(principal, row["project_slug"], "manage")
            if not allowed:
                raise HTTPException(status_code=403, detail="只能撤销自己提交的指令")
        try:
            withdrawn = r5.withdraw_request(request_id)
        except Exception as exc:
            raise fail(exc) from exc
        if not withdrawn:
            raise HTTPException(status_code=404, detail="待处理指令不存在")
        return {"ok": True, "request": withdrawn}

    @router.get("/proposals")
    async def r5_list_proposals(request: Request, status: str = "draft", project_slug: str = ""):
        _role, principal = auth(request, "read")
        if project_slug:
            require_project(principal, project_slug, "read")
        wanted = None if status == "all" else status
        return {"proposals": r5.project_proposals(principal, project_slug=project_slug or None, status=wanted)}

    @router.post("/proposals")
    async def r5_create_proposal(request: Request):
        _role, principal = auth(request, "write")
        body = await request.json()
        slug = str((body or {}).get("project_slug") or "")
        if slug:
            require_project(principal, slug, "edit")
        try:
            proposal = r5.create_proposal(body or {}, principal)
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "proposal": proposal}

    @router.patch("/proposals/{proposal_id}")
    async def r5_update_proposal(request: Request, proposal_id: str):
        _role, principal = auth(request, "write")
        proposal = r5.get_proposal(proposal_id)
        proposal_permission(proposal, principal)
        body = await request.json()
        expected = (body or {}).get("expected_revision")
        try:
            updated = r5.update_proposal(proposal_id, (body or {}).get("fields") or {},
                                         expected if type(expected) is int else None, principal)
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "proposal": updated}

    @router.post("/proposals/{proposal_id}/cancel")
    async def r5_cancel_proposal(request: Request, proposal_id: str):
        _role, principal = auth(request, "write")
        proposal = r5.get_proposal(proposal_id)
        proposal_permission(proposal, principal)
        try:
            cancelled = r5.cancel_proposal(proposal_id, principal)
        except Exception as exc:
            raise fail(exc) from exc
        return {"ok": True, "proposal": cancelled}

    @router.post("/proposals/{proposal_id}/confirm")
    async def r5_confirm_proposal(request: Request, proposal_id: str):
        _role, principal = auth(request, "write")
        body = await request.json()
        expected = (body or {}).get("expected_revision")
        try:
            response = r5.confirm_proposal(
                proposal_id, principal,
                fields=(body or {}).get("fields") if isinstance((body or {}).get("fields"), dict) else None,
                expected_revision=expected if type(expected) is int else None,
                request_id=str((body or {}).get("request_id") or ""),
            )
            slug = (response.get("result") or {}).get("project_slug") or ""
            if slug and r5.can(principal, slug, "read"):
                response["project"] = r5.project_payload(slug, principal)
            return response
        except Exception as exc:
            raise fail(exc) from exc

    # ── media ───────────────────────────────────────────────────────────

    @router.get("/media/{name}")
    async def r5_media(request: Request, name: str):
        _role, principal = auth(request, "read")
        path = r5.media_file(name)
        if path is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        owner = r5.media_owner(name)
        if not owner or not r5.can(principal, owner, "read"):
            raise HTTPException(status_code=403, detail="没有查看该文件的权限")
        suffix = path.suffix.lower()
        media_type = {
            ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
        }.get(suffix, "application/octet-stream")
        return FileResponse(str(path), media_type=media_type, headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        })

    return router
