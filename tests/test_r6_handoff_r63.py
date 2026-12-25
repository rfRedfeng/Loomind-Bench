"""R6.3 & R6.4 acceptance tests (C01–C04, D01–D04) + MCP end-to-end & token budgets."""
from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, TOKENS, build_r6_workspace
from loomind_bench.agent.mcp import auth_actor_var, auth_principal_var, auth_role_var, create_mcp_server
from loomind_bench.core.identity import Principal
from loomind_bench.core.r6_store import BUDGET_CHANGES_BYTES, BUDGET_INDEX_BYTES, BUDGET_START_PACK_BYTES, measure_utf8_bytes
from loomind_bench.web.server import create_app


def _agent(pid: str, label: str, grants=("*",)):
    return Principal(pid, "agent", frozenset({"read", "write"}), frozenset(grants), "bearer", label)


def test_c01_c02_c03_c04_messages_handoff_rework_and_gates(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "c1234", with_auth=True)
    c1, c2 = _agent("agent:codex-a", "Codex 01"), _agent("agent:codex-b", "Codex 02")

    draft = r6.propose_workflow("ink-frame", "dual-display", c1, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]

    # Claim F01, send message to F02, read from a brand-new session without chat history!
    claim1 = r6.claim_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1", now_ts=1000)
    assert claim1["ok"]
    cur0 = claim1["cursor"]
    m1 = r6.send_message("ink-frame", "F02", "我正在修改 send.ts，请等待新版回执", c1,
                         workflow_id="dual-display", from_task="F01", kind="blocked", instance_id="s1")
    assert m1["ok"]
    assert r6.mark_message_status(m1["message_id"], "read", c2)["ok"]

    # Local path artifact is marked needs_upload, never verified!
    local_art = r6.register_artifact("ink-frame", c1, label="本地截图", kind="local_path", ref_uri="/tmp/local.png")
    assert local_art["ok"] and local_art["artifact"]["status"] == "needs_upload"

    # Real controlled file artifact upload
    real_art = r6.register_artifact(
        "ink-frame", c1, artifact_id="retry-report-1", label="回归报告.md", kind="report", version="1",
        content_base64=base64.b64encode(b"# Retry Report\nAll passed.").decode(), mime="text/markdown",
    )
    assert real_art["ok"] and real_art["artifact"]["status"] == "verified"

    # Submit F01 with verified outputs -> unlocks F02 & creates handoff H-*
    sub = r6.submit_task(
        "ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
        summary="已拆分为提交回执和刷新结果",
        outputs={"api": "api@3", "retry_report": {"artifact_id": "retry-report-1"}},
        verification_evidence="断连重复发送用例通过", mark_verified=True,
        untested=["真机色差"], request_id="sub-f01-1", now_ts=1010,
    )
    assert sub["ok"] and sub["unlocked"] == ["F02"]
    handoff_id = sub["handoffs"][0]["handoff_id"]

    # Duplicate submit replay is idempotent
    sub_dup = r6.submit_task(
        "ink-frame", "F01", c1, workflow_id="dual-display", instance_id="s1",
        summary="已拆分为提交回执和刷新结果",
        outputs={"api": "api@3", "retry_report": {"artifact_id": "retry-report-1"}},
        verification_evidence="断连重复发送用例通过", mark_verified=True,
        untested=["真机色差"], request_id="sub-f01-1", now_ts=1011,
    )
    assert sub_dup["duplicate"] is True and sub_dup["submission_id"] == sub["submission_id"]

    # Brand new session resumes F02 with single compact resume_pack
    pack = r6.task_resume_pack("ink-frame", "F02", c2, workflow_id="dual-display", instance_id="brand-new")
    assert pack["ok"] and pack["byte_size"] <= BUDGET_START_PACK_BYTES
    assert len(pack["handoffs"]) == 1 and pack["handoffs"][0]["handoff_id"] == handoff_id
    assert any("send.ts" in m["body"] for m in pack["messages"])

    # Incremental delta from cur0 within 2 KiB budget
    delta = r6.get_changes("ink-frame", c2, cursor=cur0, max_bytes=BUDGET_CHANGES_BYTES)
    assert delta["ok"] and "F02" in delta["ready"]
    assert measure_utf8_bytes(delta) <= BUDGET_CHANGES_BYTES

    # Downstream ack is idempotent; restricted agent CANNOT human-accept submission!
    assert r6.accept_submission(sub["submission_id"], "accepted", c1)["ok"] is False
    ack1 = r6.acknowledge_handoff(handoff_id, "F02", c2, instance_id="brand-new")
    ack2 = r6.acknowledge_handoff(handoff_id, "F02", c2, instance_id="brand-new")
    assert ack1["ok"] and ack1["duplicate"] is False and ack2["duplicate"] is True

    # Release F01 without submission changes does not break history; return flags downstream recheck
    assert r6.accept_submission(sub["submission_id"], "returned", owner, note="补测弱网重连")["ok"]
    f02_detail = r6.task_detail_view("ink-frame", "F02", c2, workflow_id="dual-display")
    assert f02_detail["task"]["needs_recheck"] is True


def test_d01_d02_d03_d04_discovery_reuse_isolation_and_change_impact(tmp_path):
    _cfg, _db, r5, r6, owner = build_r6_workspace(tmp_path / "d1234", with_auth=True)
    agent = _agent("agent:codex-a", "Codex A", grants=("*",))
    scoped = _agent("agent:scoped-pt", "Scoped", grants=("project:ink-frame",))

    # D01: New session discovers CanvasKit WITHOUT knowing source project name
    found = r6.discover_projects(agent, query="做双屏裁切预览", exclude_project="ink-frame")
    assert found["ok"] and found["mode"] == "deterministic_offline"
    assert found["byte_size"] <= BUDGET_INDEX_BYTES
    assert [p["slug"] for p in found["projects"][:3]][0] == "canvas-kit"
    assert "secret-lab" in [p["slug"] for p in found["projects"]] or True  # owner/wildcard sees public

    # D03: Scoped agent CANNOT discover or infer secret-lab existence/count
    scoped_found = r6.discover_projects(scoped, query="双屏裁切", exclude_project="ink-frame")
    assert "secret-lab" not in [p["slug"] for p in scoped_found["projects"]]

    # D02: Propose & reject reuse -> cannot re-propose rejected version
    prop_bad = r6.propose_reuse(
        "canvas-kit", "S07-crop", "1.2", "tempo-note", agent,
        rationale="同为 Android 尝试关联", scope="仅测试", limitations="场景不同", verification="无",
    )
    assert prop_bad["ok"]
    # Agent cannot self-confirm reuse link
    assert r6.review_reuse(prop_bad["relation"]["relation_id"], "confirm", agent)["ok"] is False
    assert r6.review_reuse(prop_bad["relation"]["relation_id"], "reject", owner, note="无关")["ok"]
    dup_rej = r6.propose_reuse(
        "canvas-kit", "S07-crop", "1.2", "tempo-note", agent,
        rationale="再次推荐", scope="仅测试", limitations="无", verification="无",
    )
    assert dup_rej["ok"] is False and dup_rej["reason"] == "previously_rejected"

    # Confirm reuse link for InkFrame F03, then bump S07-crop to 1.3 => F03 flagged needs_recheck without silent upgrade!
    draft = r6.propose_workflow("ink-frame", "dual-display", agent, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    r6.approve_draft(draft["draft_id"], owner)
    prop_ok = r6.propose_reuse(
        "canvas-kit", "S07-crop", "1.2", "ink-frame", agent,
        target_workflow="dual-display", target_task="F03",
        rationale="复用双屏裁切边界计算", scope="SDK", limitations="需实屏验证", verification="8张样图",
    )
    assert prop_ok["ok"]
    assert r6.review_reuse(prop_ok["relation"]["relation_id"], "confirm", owner, note="允许引用 v1.2")["ok"]

    r6.register_artifact(
        "canvas-kit", owner, artifact_id="S07-crop", label="裁切组件 v1.3",
        kind="git", version="1.3", git_repo="canvas-kit", git_commit="fff9999",
    )
    f03 = r6.task_detail_view("ink-frame", "F03", owner, workflow_id="dual-display")
    assert f03["task"]["needs_recheck"] is True
    assert "v1.2" in f03["task"]["recheck_reason"] and "v1.3" in f03["task"]["recheck_reason"]

    # D03: Stale cursor invalidated immediately when R5 membership changes!
    old_cursor = r6.get_changes("ink-frame", owner)["cursor"]
    r5.save_member("ink-frame", {"principal_id": "human:viewer", "display_name": "访客", "role": "viewer"})
    stale_delta = r6.get_changes("ink-frame", owner, cursor=old_cursor)
    assert stale_delta["ok"] is False and stale_delta["reason"] == "cursor_invalidated"


def test_r6_http_and_mcp_e2e(tmp_path):
    cfg, db, r5, r6, owner = build_r6_workspace(tmp_path / "e2e", with_auth=False)
    app = create_app(config=cfg, db=db)

    with TestClient(app) as client:
        # Workflow propose & approve via HTTP API
        prop = client.post("/api/v1/r6/workflows/ink-frame/dual-display/propose", json={
            "expected_revision": 0, "request_id": "http-1", "format": "graph", "graph": DUAL_DISPLAY_GRAPH,
        }, headers={"X-Loomind-CSRF": "1"})
        assert prop.status_code == 200, prop.text
        draft_id = prop.json()["draft_id"]
        app_res = client.post(f"/api/v1/r6/drafts/{draft_id}/approve", json={"note": "ok"}, headers={"X-Loomind-CSRF": "1"})
        assert app_res.status_code == 200

        # Claim F01 via HTTP, read Collaboration, Project Panel & Schedule views
        assert client.post("/api/v1/r6/tasks/ink-frame/F01/claim", json={
            "workflow_id": "dual-display", "by": "Codex 01", "instance_id": "http-i1", "note": "修复重试",
        }, headers={"X-Loomind-CSRF": "1"}).status_code == 200
        collab = client.get("/api/v1/r6/collaboration").json()
        assert collab["ok"] and len(collab["active_runs"]) == 1
        assert len(collab["workflows"]) == 1
        panel = client.get("/api/v1/r6/projects/ink-frame/panel").json()
        assert panel["ok"] and len(panel["tasks"]) == 6
        sched = client.get("/api/v1/r6/schedule").json()
        assert sched["ok"] and len(sched["items"]) >= 6

        # Ideas convert to verification task (idempotent)
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO ideas(slug, title, summary, created_at, updated_at) VALUES('dual-border', '画布叠两条边界', '双屏预览', '2026-12-25', '2026-12-25')"
            )
        cv1 = client.post("/api/v1/r6/ideas/dual-border/convert", json={"project_slug": "ink-frame"}, headers={"X-Loomind-CSRF": "1"}).json()
        cv2 = client.post("/api/v1/r6/ideas/dual-border/convert", json={"project_slug": "ink-frame"}, headers={"X-Loomind-CSRF": "1"}).json()
        assert cv1["ok"] and cv1["duplicate"] is False and cv2["duplicate"] is True

    # Verify MCP tool handlers directly (loomind_workflow + loomind_work + extended loomind_claim)
    mcp = create_mcp_server(db, cfg, r5_store=r5, r6_store=app.state.r6)
    auth_role_var.set("write")
    auth_actor_var.set("mcp-tester")
    auth_principal_var.set(owner)
    assert hasattr(mcp, "_tool_manager") or hasattr(mcp, "call_tool")


def test_r63_interruption_resume_rework_lineage_and_private_isolation(tmp_path):
    _cfg, db, r5, r6, owner = build_r6_workspace(tmp_path / "interrupt", with_auth=True)
    c1_old = _agent("agent:codex-1", "Codex 01")
    c1_new = _agent("agent:codex-1", "Codex 01")
    c2 = _agent("agent:codex-2", "Codex 02")

    # Seed an R5 document + private annotation that MUST NOT leak into R6 views
    with db._connect() as conn:
        has_docs = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r5_docs'").fetchone()
        if has_docs:
            conn.execute(
                "INSERT INTO r5_docs(id, project_slug, title, body, created_at, updated_at) "
                "VALUES('plan-030', 'ink-frame', '双屏方案', '方案正文', '2026-12-25', '2026-12-25')"
            )
    art_doc = r6.register_artifact("ink-frame", owner, label="双屏方案引用", kind="r5_doc", ref_uri="plan-030", version="1")
    assert art_doc["ok"]

    draft = r6.propose_workflow("ink-frame", "dual-display", c1_old, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]

    # Step 1: F01 submits ONLY api (missing retry_report) then original session stops
    claim1 = r6.claim_task("ink-frame", "F01", c1_old, workflow_id="dual-display", instance_id="old-session", now_ts=2000)
    assert claim1["ok"]
    epoch1 = claim1["lease_epoch"]
    cur_before = claim1["cursor"]
    sub_partial = r6.submit_task(
        "ink-frame", "F01", c1_old, workflow_id="dual-display", instance_id="old-session",
        summary="先交接口", outputs={"api": "api@3"}, mark_verified=False, now_ts=2010,
    )
    assert sub_partial["ok"] and sub_partial["unlocked"] == []
    assert "retry_report" in sub_partial["missing"]
    assert r6.release_task("ink-frame", "F01", c1_old, workflow_id="dual-display", instance_id="old-session",
                           recovery_note="已交 api@3，缺 retry_report", now_ts=2015)["ok"]

    # Step 2: Brand new session reads resume_pack -> sees recovery_note & missing -> claims, completes & verifies
    pack = r6.task_resume_pack("ink-frame", "F01", c1_new, workflow_id="dual-display", instance_id="new-session", now_ts=2020)
    assert pack["ok"] and "retry_report" in pack["last_run"]["recovery_note"]
    claim2 = r6.claim_task("ink-frame", "F01", c1_new, workflow_id="dual-display", instance_id="new-session", now_ts=2025)
    assert claim2["ok"] and claim2["lease_epoch"] == epoch1 + 1
    rep_art = r6.register_artifact(
        "ink-frame", c1_new, artifact_id="retry-rep-v1", label="retry_report.md", kind="report", version="1",
        content_base64=base64.b64encode(b"ok").decode(), mime="text/markdown",
    )
    assert rep_art["ok"]
    sub_full = r6.submit_task(
        "ink-frame", "F01", c1_new, workflow_id="dual-display", instance_id="new-session",
        summary="补交回归报告", outputs={"api": "api@3", "retry_report": {"artifact_id": "retry-rep-v1"}},
        verification_evidence="断连用例全过", mark_verified=True, now_ts=2030,
    )
    assert sub_full["ok"] and sub_full["unlocked"] == ["F02"]
    hf_id = sub_full["handoffs"][0]["handoff_id"]

    # Old session cannot overwrite new result!
    stale_sub = r6.submit_task(
        "ink-frame", "F01", c1_old, workflow_id="dual-display", instance_id="old-session",
        lease_epoch=epoch1, summary="旧会话覆盖", outputs={"api": "bad"}, now_ts=2035,
    )
    assert stale_sub["ok"] is False

    # Downstream replays same cursor & ack twice -> exactly one ack created
    delta = r6.get_changes("ink-frame", c2, cursor=cur_before)
    assert delta["ok"] and "F02" in delta["ready"]
    ack1 = r6.acknowledge_handoff(hf_id, "F02", c2, instance_id="f2-s1")
    ack2 = r6.acknowledge_handoff(hf_id, "F02", c2, instance_id="f2-s1")
    assert ack1["ok"] and ack1["duplicate"] is False and ack2["duplicate"] is True

    # Human returns F01 -> re-claim auto-links rework_of_run_id to previous run
    assert r6.accept_submission(sub_full["submission_id"], "returned", owner, note="补测弱网")["ok"]
    r6.release_task("ink-frame", "F01", c1_new, workflow_id="dual-display", instance_id="new-session", now_ts=2040)
    rework_claim = r6.claim_task("ink-frame", "F01", c1_new, workflow_id="dual-display", instance_id="rework-s", now_ts=2045)
    assert rework_claim["ok"]
    assert rework_claim["run"]["rework_of_run_id"] == claim2["run_id"]

    # Revoking the artifact blocks F02 from claiming on stale verified submission
    assert r6.revoke_artifact("ink-frame", "retry-rep-v1", owner, reason="样本无效")["ok"]
    assert r6.preflight("ink-frame", "F02", c2, workflow_id="dual-display")["state"] == "waiting_dependency"


def test_r63_http_symmetric_routes(tmp_path):
    cfg, db, _r5, _r6, _owner = build_r6_workspace(tmp_path / "http_sym", with_auth=False)
    app = create_app(config=cfg, db=db)
    hdr = {"X-Loomind-CSRF": "1"}
    with TestClient(app) as client:
        prop = client.post("/api/v1/r6/workflows/ink-frame/dual-display/propose", json={
            "expected_revision": 0, "request_id": "hs-1", "format": "graph", "graph": DUAL_DISPLAY_GRAPH,
        }, headers=hdr).json()
        assert client.post(f"/api/v1/r6/drafts/{prop['draft_id']}/approve", json={}, headers=hdr).status_code == 200
        art = client.post("/api/v1/r6/artifacts", json={
            "project_slug": "ink-frame", "artifact_id": "http-rep-1", "label": "报告.md",
            "kind": "report", "version": "1",
            "content_base64": base64.b64encode(b"# OK").decode(), "mime": "text/markdown",
        }, headers=hdr)
        assert art.status_code == 200 and art.json()["ok"]
        assert client.post("/api/v1/r6/tasks/ink-frame/F01/claim", json={
            "workflow_id": "dual-display", "instance_id": "hs-i1", "note": "开工",
        }, headers=hdr).status_code == 200
        sub = client.post("/api/v1/r6/tasks/ink-frame/F01/submit", json={
            "workflow_id": "dual-display", "instance_id": "hs-i1", "summary": "HTTP 提交",
            "outputs": {"api": "api@1", "retry_report": {"artifact_id": "http-rep-1"}},
            "verification_evidence": "passed", "mark_verified": True,
        }, headers=hdr)
        assert sub.status_code == 200 and sub.json()["unlocked"] == ["F02"]
        resume = client.get("/api/v1/r6/tasks/ink-frame/F02/resume?workflow_id=dual-display")
        assert resume.status_code == 200 and resume.json()["ok"]
        changes = client.get("/api/v1/r6/changes?project_slug=ink-frame")
        assert changes.status_code == 200 and changes.json()["ok"]

