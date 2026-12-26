"""R6.1 acceptance tests (A01–A04): parallel/mutex, identity isolation, timing, heartbeat, legacy compat."""
from __future__ import annotations

from examples.r6.r6_workspace import build_r6_workspace
from loomind_bench.core.identity import Principal


def _agent(pid: str, label: str = "Codex", grants=("*",)):
    return Principal(pid, "agent", frozenset({"read", "write"}), frozenset(grants), "bearer", label)


def test_a01_parallel_and_bidirectional_mutex(tmp_path):
    _cfg, db, _r5, r6, owner = build_r6_workspace(tmp_path / "a01")
    a1 = _agent("agent:codex-1", "Codex")
    a2 = _agent("agent:codex-2", "Codex")

    # Same task: exactly one succeeds
    r1 = r6.claim_task("ink-frame", "F01", a1, instance_id="s1", writes=["repo:ink-frame/BLE/send.ts"], now_ts=1000)
    r2 = r6.claim_task("ink-frame", "F01", a2, instance_id="s2", writes=["repo:ink-frame/BLE/send.ts"], now_ts=1001)
    assert r1["ok"] is True and r1["claim_granted"] is True
    assert r2["ok"] is False and r2["state"] == "conflict" and r2["reason"] == "already_claimed"

    # Different non-overlapping task succeeds in parallel
    r3 = r6.claim_task("ink-frame", "F03", a2, instance_id="s2", writes=["repo:ink-frame/editor/preview/"], now_ts=1002)
    assert r3["ok"] is True and r3["claim_granted"] is True

    # Project-level exclusive claim MUST be rejected while task runs are active!
    proj_claim = db.claim("ink-frame", by="legacy", now_ts=1003, principal_id="agent:legacy")
    assert proj_claim["ok"] is False and proj_claim["reason"] == "task_claimed"

    # Release both tasks -> project claim now succeeds -> task claim is blocked by project claim
    assert r6.release_task("ink-frame", "F01", a1, instance_id="s1", now_ts=1010)["ok"] is True
    assert r6.release_task("ink-frame", "F03", a2, instance_id="s2", now_ts=1010)["ok"] is True
    proj_ok = db.claim("ink-frame", by="legacy", now_ts=1020, principal_id="agent:legacy")
    assert proj_ok["ok"] is True
    blocked_task = r6.claim_task("ink-frame", "F01", a1, instance_id="s1", writes=["repo:ink-frame/BLE/send.ts"], now_ts=1025)
    assert blocked_task["ok"] is False and blocked_task["reason"] == "project_claimed"

    # Admin override release requires reason
    db.release("ink-frame", by="legacy", force=True, now_ts=1030)
    r4 = r6.claim_task("ink-frame", "F01", a1, instance_id="s1", writes=["repo:ink-frame/BLE/send.ts"], now_ts=1040)
    assert r4["ok"] is True
    assert r6.release_task("ink-frame", "F01", owner, force=True, reason="", now_ts=1045)["ok"] is False
    assert r6.release_task("ink-frame", "F01", owner, force=True, reason="紧急接管", now_ts=1045)["ok"] is True


def test_a02_same_name_agents_isolated_and_project_brief_untouched(tmp_path):
    _cfg, db, _r5, r6, _owner = build_r6_workspace(tmp_path / "a02")
    # Same principal AND same display name `by="Codex"`, different instance IDs!
    shared = _agent("legacy:writer", "Codex")
    c1 = r6.claim_task("ink-frame", "F01", shared, instance_id="session-1", by="Codex", writes=["repo:ink-frame/BLE/send.ts"], now_ts=2000)
    c2 = r6.claim_task("ink-frame", "F03", shared, instance_id="session-2", by="Codex", writes=["repo:ink-frame/editor/preview/"], now_ts=2001)
    assert c1["ok"] and c2["ok"]

    # session-2 CANNOT mutate or release session-1's task!
    assert r6.progress_task("ink-frame", "F01", "冒充回报", shared, instance_id="session-2", by="Codex", now_ts=2010)["ok"] is False
    assert r6.release_task("ink-frame", "F01", shared, instance_id="session-2", by="Codex", now_ts=2010)["ok"] is False

    # Independent progress updates never overwrite project brief/doing/next
    p1 = r6.progress_task("ink-frame", "F01", "重构重试状态机", shared, instance_id="session-1", by="Codex", now_ts=2020)
    p2 = r6.progress_task("ink-frame", "F03", "对齐双屏安全框", shared, instance_id="session-2", by="Codex", now_ts=2025)
    assert p1["ok"] and p2["ok"]
    proj = db.get_project("ink-frame")
    assert proj["doing"] == "原始进度"
    assert proj["next"] == "原始下一步"
    assert proj["brief"] == "原始简报"

    # Both runs retain distinct actions in collaboration view
    view = r6.collaboration_view(shared, project_slug="ink-frame", now_ts=2030)
    actions = {r["task_id"]: r["current_action"] for r in view["active_runs"]}
    assert actions["F01"] == "重构重试状态机"
    assert actions["F03"] == "对齐双屏安全框"


def test_a03_timing_active_vs_wait_and_heartbeat_unknown(tmp_path):
    _cfg, _db, _r5, r6, _owner = build_r6_workspace(tmp_path / "a03")
    a = _agent("agent:codex", "Codex")
    t0 = 10_000.0
    # Claim MUST stay in `claimed` state (not working!) with 0 active seconds until progress starts work
    claim = r6.claim_task("ink-frame", "F01", a, instance_id="i1", ttl_min=30, heartbeat_enabled=True, now_ts=t0)
    assert claim["ok"]
    assert claim["run"]["status"] == "claimed"
    assert claim["run"]["display_state"] == "claimed"
    assert claim["run"]["timing"]["active_seconds"] == 0
    epoch1 = claim["lease_epoch"]

    # Explicit start -> work 12 min -> wait_human 8 min -> work 5 min => active = 17 min (1020 s), wait = 8 min (480 s)
    assert r6.progress_task("ink-frame", "F01", "开始排查", a, instance_id="i1", state="working", now_ts=t0)["ok"]
    assert r6.renew_task("ink-frame", "F01", a, instance_id="i1", heartbeat=True, now_ts=t0 + 6 * 60)["ok"]
    assert r6.progress_task("ink-frame", "F01", "等待人工确认", a, instance_id="i1", state="waiting_human", now_ts=t0 + 12 * 60)["ok"]
    assert r6.progress_task("ink-frame", "F01", "继续编码", a, instance_id="i1", state="working", now_ts=t0 + 20 * 60)["ok"]
    snap = r6.progress_task("ink-frame", "F01", "阶段回报", a, instance_id="i1", now_ts=t0 + 25 * 60)
    timing = snap["run"]["timing"]
    assert timing["active_seconds"] == 17 * 60
    assert timing["waiting_human_seconds"] == 8 * 60
    assert timing["claimed_elapsed_seconds"] == 25 * 60

    # Miss 2 consecutive 5-min heartbeats (10 min silence) WITHOUT expiring 30-min lease => liveness="unknown", lock still held!
    r6.renew_task("ink-frame", "F01", a, instance_id="i1", ttl_min=30, heartbeat=True, now_ts=t0 + 25 * 60)
    view = r6.collaboration_view(a, project_slug="ink-frame", now_ts=t0 + 36 * 60)
    assert len(view["active_runs"]) == 1
    assert view["active_runs"][0]["liveness"] == "unknown"

    # Lease expires at t0 + 55 min -> another instance takes over with epoch 2 -> stale epoch 1 rejected!
    a2 = _agent("agent:codex-2", "Codex 2")
    takeover = r6.claim_task("ink-frame", "F01", a2, instance_id="i2", now_ts=t0 + 60 * 60)
    assert takeover["ok"] and takeover["lease_epoch"] == epoch1 + 1
    stale = r6.progress_task("ink-frame", "F01", "旧会话写入", a, instance_id="i1", lease_epoch=epoch1, now_ts=t0 + 61 * 60)
    assert stale["ok"] is False and stale["reason"] in {"stale_epoch", "held_by_other_instance"}


def test_a04_ambiguity_and_unauthorized_isolation(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "a04", with_auth=True)
    # Create same task_id in two different workflows -> disambiguation required
    a = _agent("agent:codex-a", "Codex A", grants=("*",))
    for wf_id in ("wf-a", "wf-b"):
        d = r6.propose_workflow("ink-frame", wf_id, a, expected_revision=0, graph={
            "schema_version": 1,
            "tasks": [{"id": "T01", "title": f"任务 {wf_id}", "writes": [f"repo:{wf_id}/a.ts"], "acceptance": "ok"}],
            "edges": [],
        })
        assert r6.approve_draft(d["draft_id"], owner)["ok"]
    assert r6.claim_task("ink-frame", "T01", a, workflow_id="wf-a", instance_id="s1", now_ts=3000)["ok"]
    assert r6.claim_task("ink-frame", "T01", a, workflow_id="wf-b", instance_id="s1", now_ts=3001)["ok"]
    amb = r6.preflight("ink-frame", "T01", a, now_ts=3002)
    assert amb["ok"] is False and amb["reason"] == "ambiguous_task" and len(amb["candidates"]) == 2

    # Scoped agent cannot read secret-lab or see its tasks
    scoped = _agent("agent:scoped-pt", "Scoped", grants=("project:ink-frame",))
    denied = r6.collaboration_view(scoped, project_slug="secret-lab")
    assert denied["ok"] is False and denied["status"] == 403
    all_view = r6.collaboration_view(scoped)
    assert "secret-lab" not in [p["slug"] for p in all_view["projects"]]


def test_r61_bump_auth_version_with_r5_members(tmp_path):
    _cfg, _db, r5, r6, _owner = build_r6_workspace(tmp_path / "bump")
    r5.save_member("ink-frame", {"principal_id": "human:viewer", "display_name": "访客", "role": "viewer"})
    v1 = r6.auth_version()
    assert "-" in v1
    v2 = r6.bump_auth_version()
    assert "-" in v2
    assert v2.split("-", 1)[0] == str(int(v1.split("-", 1)[0]) + 1)
    assert v1 != v2


def test_r61_unmonitored_timing_never_fabricates_active_hours(tmp_path):
    _cfg, _db, _r5, r6, _owner = build_r6_workspace(tmp_path / "unmon")
    a = _agent("agent:codex", "Codex")
    t0 = 20_000.0
    claim = r6.claim_task("ink-frame", "F01", a, instance_id="i1", ttl_min=30, heartbeat_enabled=False, now_ts=t0)
    assert claim["ok"]
    assert claim["run"]["display_state"] == "claimed"
    assert claim["run"]["liveness"] == "claimed"
    assert claim["run"]["timing"]["active_seconds"] == 0
    snap = r6.progress_task("ink-frame", "F01", "整理边界条件", a, instance_id="i1", now_ts=t0 + 18 * 60)
    timing = snap["run"]["timing"]
    assert timing["heartbeat_enabled"] is False
    assert timing["active_seconds"] == 0
    assert timing["active_display"] == "未启用心跳"
    assert timing["claimed_elapsed_seconds"] == 18 * 60
    assert timing["claimed_display"] == "已领取 18 分"
    assert timing["display_state"] == "unknown"
    assert timing["liveness"] == "unmonitored"


def test_r61_restart_persistence_and_status_readback(tmp_path):
    import asyncio
    import json
    import time
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.r5_store import R5Store
    from loomind_bench.core.r6_collab import R6Service
    from loomind_bench.agent.mcp import auth_actor_var, auth_principal_var, auth_role_var, create_mcp_server

    out_dir = tmp_path / "restart"
    cfg, db, r5, r6, owner = build_r6_workspace(out_dir, with_auth=True)
    a1 = _agent("agent:codex-1", "Codex 01")
    a2 = _agent("agent:codex-2", "Codex 02")
    t0 = time.time()

    c1 = r6.claim_task("ink-frame", "F01", a1, instance_id="s1", writes=["repo:ink-frame/BLE/send.ts"],
                       note="重构重试", heartbeat_enabled=True, ttl_min=60, now_ts=t0)
    assert c1["ok"]
    r6.progress_task("ink-frame", "F01", "正在跑重试用例", a1, instance_id="s1", now_ts=t0 + 1)

    # Simulate service restart with fresh DB / R5 / R6 instances pointing to same SQLite
    db2 = LoomindDB(cfg.resolved_db_path(), cfg)
    r5_2 = R5Store(db2, out_dir)
    r6_2 = R6Service(db2, out_dir, r5_store=r5_2)

    # Mutex survives restart
    blocked = r6_2.claim_task("ink-frame", "F01", a2, instance_id="s2", writes=["repo:ink-frame/BLE/send.ts"], now_ts=t0 + 2)
    assert blocked["ok"] is False and blocked["reason"] == "already_claimed"

    # Project-level next change does not alter task-level action in loomind_status
    with db2._connect() as conn:
        conn.execute("UPDATE projects SET next='项目级新下一步' WHERE slug='ink-frame'")

    mcp = create_mcp_server(db2, cfg, r5_store=r5_2, r6_store=r6_2)


    async def _call_status():
        res = await mcp.call_tool("loomind_status", {})
        if isinstance(res, tuple):
            return res[1]
        if hasattr(res, "content") and res.content:
            return json.loads(res.content[0].text)
        if hasattr(res, "structured_content") and res.structured_content is not None:
            sc = res.structured_content
            return sc.get("result", sc) if isinstance(sc, dict) else sc
        return res

    async def isolated_status():
        auth_role_var.set("read")
        auth_actor_var.set("owner")
        auth_principal_var.set(owner)
        return await _call_status()

    status = asyncio.run(isolated_status())
    if isinstance(status, list) and status and hasattr(status[0], "text"):
        status = json.loads(status[0].text)
    # FastMCP may wrap a structured return value in a result envelope.
    status = status.get("result", status)
    task_claims = [c for c in status.get("claimed", []) if c.get("task") == "F01"]
    assert len(task_claims) == 1
    assert task_claims[0]["action"] == "正在跑重试用例"
    assert task_claims[0]["slug"] == "ink-frame"
    assert task_claims[0]["by"] == "Codex 01"


def test_r6_six_states_and_human_feedback_resume_pack(tmp_path):
    """Verify strict 6-state lifecycle (open/claimed/working/unknown/submitted/accepted) and human feedback in resume_pack."""
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "six")
    a = _agent("agent:codex", "Codex")
    t0 = 30_000.0

    # Propose & approve a workflow containing F01 so it starts in `open`
    d = r6.propose_workflow("ink-frame", "six-state-wf", a, expected_revision=0, graph={
        "schema_version": 1,
        "title": "六态测试工作流",
        "tasks": [{"id": "F01", "title": "回执重试", "writes": ["repo:ink-frame/BLE/send.ts"], "acceptance": "通过测试"}],
        "edges": [],
    })
    assert r6.approve_draft(d["draft_id"], owner)["ok"]

    # 1. open
    v0 = r6.collaboration_view(a, project_slug="ink-frame", now_ts=t0)
    t_f01 = next(t for t in v0["tasks"] if t["task_id"] == "F01")
    assert t_f01["display_state"] == "open"
    assert v0["state_counts"]["open"] >= 1

    # 2. claimed (must NOT equal working!)
    c = r6.claim_task("ink-frame", "F01", a, instance_id="s1", heartbeat_enabled=True, ttl_min=60, now_ts=t0)
    assert c["ok"] and c["run"]["display_state"] == "claimed"
    v1 = r6.collaboration_view(a, project_slug="ink-frame", now_ts=t0 + 60)
    t_f01 = next(t for t in v1["tasks"] if t["task_id"] == "F01")
    assert t_f01["display_state"] == "claimed"
    assert t_f01["active_run"]["timing"]["active_seconds"] == 0

    # 3. working (after progress)
    p = r6.progress_task("ink-frame", "F01", "开始修改回执", a, instance_id="s1", now_ts=t0 + 120)
    assert p["ok"] and p["run"]["display_state"] == "working"

    # 4. unknown (stale heartbeat)
    v2 = r6.collaboration_view(a, project_slug="ink-frame", now_ts=t0 + 120 + 700)
    t_f01 = next(t for t in v2["tasks"] if t["task_id"] == "F01")
    assert t_f01["display_state"] == "unknown"

    # Human leaves feedback -> must appear in resume_pack!
    msg = r6.send_message("ink-frame", "F01", "请补充断连重连测试证据", owner, kind="info")
    assert msg["ok"]
    pack = r6.task_resume_pack("ink-frame", "F01", a, instance_id="s1", now_ts=t0 + 180)
    assert pack["ok"]
    assert any(m["body"] == "请补充断连重连测试证据" for m in pack["human_feedback"]["unread_messages"])

    # Agent acknowledges message -> no longer unread
    assert r6.mark_message_status(msg["message_id"], "read", a)["ok"]
    pack2 = r6.task_resume_pack("ink-frame", "F01", a, instance_id="s1", now_ts=t0 + 190)
    assert all(m["id"] != msg["message_id"] for m in pack2["human_feedback"]["unread_messages"])

    # 5. submitted (release_after=True so task shows submitted cleanly)
    sub = r6.submit_task("ink-frame", "F01", a, instance_id="s1", summary="完成回执重试修复",
                         verification_evidence="pytest passed", release_after=True, now_ts=t0 + 200)
    assert sub["ok"]
    v3 = r6.collaboration_view(owner, project_slug="ink-frame", now_ts=t0 + 210)
    t_f01 = next(t for t in v3["tasks"] if t["task_id"] == "F01")
    assert t_f01["display_state"] == "submitted"

    # 6. accepted
    acc = r6.accept_submission(sub["submission_id"], "accepted", owner, note="验收通过", now_ts=t0 + 220)
    assert acc["ok"]
    v4 = r6.collaboration_view(owner, project_slug="ink-frame", now_ts=t0 + 230)
    t_f01 = next(t for t in v4["tasks"] if t["task_id"] == "F01")
    assert t_f01["display_state"] == "accepted"

