"""R6.2 acceptance tests (B01–B05): Mermaid/JSON roundtrip, invalid inputs, conflict races, prerequisites, manual patch."""
from __future__ import annotations

from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, DUAL_DISPLAY_MERMAID, build_r6_workspace
from loomind_bench.core.identity import Principal


def _agent(pid: str, label: str):
    return Principal(pid, "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", label)


def test_b01_mermaid_and_json_roundtrip_idempotent(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "b01")
    agent = _agent("agent:codex", "Codex")

    # Mermaid import without full fields => draft_incomplete, 6 tasks & 5 edges parsed
    m_res = r6.propose_workflow(
        "ink-frame", "dual-mermaid", agent, expected_revision=0, request_id="m-01",
        input_format="mermaid", diagram=DUAL_DISPLAY_MERMAID,
        task_fields={"F01": {"writes": ["repo:ink-frame/BLE/send.ts"]}, "F04": {"writes": ["repo:ink-frame/BLE/send.ts"]}},
    )
    assert m_res["ok"] is True
    assert m_res["status"] == "incomplete"
    assert m_res["summary"]["task_count"] == 6
    assert m_res["summary"]["edge_count"] == 5
    # Cannot approve incomplete draft
    assert r6.approve_draft(m_res["draft_id"], owner)["ok"] is False

    # Full JSON graph import => single call, idempotent on replay
    g_res = r6.propose_workflow(
        "ink-frame", "dual-display", agent, expected_revision=0, request_id="g-01",
        input_format="graph", graph=DUAL_DISPLAY_GRAPH,
        source_ref={"document_id": "plan-030", "version": 3},
    )
    assert g_res["ok"] is True and g_res["status"] == "pending"
    assert g_res["summary"]["task_count"] == 6
    assert g_res["summary"]["edge_count"] == 5
    assert g_res["summary"]["external_input_count"] == 1
    assert g_res["summary"]["potential_conflict_count"] == 1

    # Replay same request_id returns identical draft_id (duplicate=True)
    replay = r6.propose_workflow(
        "ink-frame", "dual-display", agent, expected_revision=0, request_id="g-01",
        input_format="graph", graph=DUAL_DISPLAY_GRAPH,
        source_ref={"document_id": "plan-030", "version": 3},
    )
    assert replay["ok"] and replay["duplicate"] is True and replay["draft_id"] == g_res["draft_id"]

    # Same request_id with DIFFERENT payload => 409 conflict
    conflict = r6.propose_workflow(
        "ink-frame", "dual-display", agent, expected_revision=0, request_id="g-01",
        input_format="graph", graph={**DUAL_DISPLAY_GRAPH, "title": "被篡改标题"},
    )
    assert conflict["ok"] is False and conflict["reason"] == "request_id_conflict"

    # Human approves draft -> revision 1 published -> export Mermaid & JSON match
    pub = r6.approve_draft(g_res["draft_id"], owner)
    assert pub["ok"] is True and pub["revision"] == 1
    got = r6.get_workflow("ink-frame", "dual-display", agent)
    assert got["ok"] and len(got["graph"]["tasks"]) == 6 and len(got["graph"]["edges"]) == 5
    assert "F01 --> F02" in got["mermaid"] and "F04 --> D01" in got["mermaid"]


def test_b02_invalid_mermaid_and_cycles_rejected(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "b02")
    # Chained shorthand, self-loop, HTML, subgraph, dangling edge
    for bad_diagram in (
        'flowchart LR\n  A["a"]\n  B["b"]\n  C["c"]\n  A --> B --> C',
        'flowchart LR\n  A["a"]\n  A --> A',
        'flowchart LR\n  A["<script>x</script>"]',
        'flowchart LR\n  subgraph G\n    A["a"]\n  end',
        'flowchart LR\n  A["a"]\n  A --> NOPE',
    ):
        res = r6.validate_workflow("ink-frame", owner, input_format="mermaid", diagram=bad_diagram)
        assert res["ok"] is False and res["errors"], f"Should reject: {bad_diagram}"

    # Multi-node cycle in JSON graph
    cyc_graph = {
        "schema_version": 1,
        "tasks": [
            {"id": "A", "title": "A", "writes": ["repo:a"], "acceptance": "ok"},
            {"id": "B", "title": "B", "writes": ["repo:b"], "acceptance": "ok"},
        ],
        "edges": [{"from": "A", "to": "B"}, {"from": "B", "to": "A"}],
    }
    cyc_res = r6.validate_workflow("ink-frame", owner, input_format="graph", graph=cyc_graph)
    assert cyc_res["ok"] is False and any(e["code"] == "cycle_detected" for e in cyc_res["errors"])

    # Cannot submit both diagram and graph simultaneously
    both = r6.validate_workflow("ink-frame", owner, diagram=DUAL_DISPLAY_MERMAID, graph=DUAL_DISPLAY_GRAPH)
    assert both["ok"] is False and both["reason"] == "ambiguous_topology"

    # Unauthorized cross-project input reference blocked uniformly
    bad_ref = {
        "schema_version": 1,
        "tasks": [{"id": "X1", "title": "偷看", "writes": ["repo:x"], "acceptance": "ok",
                   "inputs": [{"project": "secret-lab", "artifact_id": "SEC-crop", "version": "0.1"}]}],
        "edges": [],
    }
    scoped = Principal("agent:s", "agent", frozenset({"read", "write"}), frozenset({"project:ink-frame"}), "bearer", "S")
    unauth = r6.validate_workflow("ink-frame", scoped, input_format="graph", graph=bad_ref)
    assert unauth["ok"] is False and unauth["reason"] == "unavailable_reference"


def test_b03_b04_b05_scope_conflict_prereqs_and_manual_f04_patch(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "b0345")
    c1, c2, c3, claude = _agent("agent:c1", "Codex 01"), _agent("agent:c2", "Codex 02"), _agent("agent:c3", "Codex 03"), _agent("agent:cc", "Claude Code")

    draft = r6.propose_workflow("ink-frame", "dual-display", c1, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]

    # Both F01 and F04 preflight as ready!
    assert r6.preflight("ink-frame", "F01", c1, workflow_id="dual-display")["state"] == "ready"
    assert r6.preflight("ink-frame", "F04", c3, workflow_id="dual-display")["state"] == "ready"
    # F02 waits on F01
    pf2 = r6.preflight("ink-frame", "F02", c2, workflow_id="dual-display")
    assert pf2["state"] == "waiting_dependency" and pf2["from"] == "F01"

    # F01 wins lock; F04 conflicts on send.ts; F03 succeeds in parallel!
    assert r6.claim_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="i1", now_ts=5000)["ok"]
    f04_try = r6.claim_task("ink-frame", "F04", c3, workflow_id="dual-display", instance_id="i3", now_ts=5001)
    assert f04_try["ok"] is False and f04_try["state"] == "conflict" and f04_try["held_by_task"] == "F01"
    assert r6.claim_task("ink-frame", "F03", claude, workflow_id="dual-display", instance_id="ic", now_ts=5002)["ok"]

    # Directory vs child file conflict check across another task/project
    dir_conflict = r6.claim_task("tempo-note", "P99", c3, instance_id="i3", writes=["repo:ink-frame/BLE/"], now_ts=5003)
    assert dir_conflict["ok"] is False and dir_conflict["state"] == "conflict"

    # B04: Submitting ONLY api (missing retry_report) and NOT verified does NOT unlock F02!
    sub_partial = r6.submit_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="i1",
                                 summary="先交接口", outputs={"api": "api@3"}, mark_verified=False, now_ts=5010)
    assert sub_partial["ok"] and sub_partial["unlocked"] == []
    assert r6.preflight("ink-frame", "F02", c2, workflow_id="dual-display")["state"] == "waiting_dependency"

    # B05: Human patches F04 to read-only review after F01 => preserves active F01 & F03 runs!
    patch = r6.patch_workflow(
        "ink-frame", "dual-display",
        [
            {"op": "update_task", "id": "F04", "set": {"title": "复核重复发送", "writes": [], "reads": ["repo:ink-frame/BLE/send.ts"], "read_only": True}},
            {"op": "add_edge", "from": "F01", "to": "F04", "requires": "verified", "outputs": ["retry_report"]},
        ],
        owner, expected_revision=1, auto_approve=True, review_note="改为 F01 完成后只读复核", now_ts=5015,
    )
    assert patch["ok"] and patch["revision"] == 2
    assert "F01" in patch["preserved_runs"] and "F03" in patch["preserved_runs"]
    assert r6.preflight("ink-frame", "F04", c3, workflow_id="dual-display")["state"] == "waiting_dependency"

    # Restricted agent CANNOT auto-approve workflow patch
    agent_patch = r6.patch_workflow(
        "ink-frame", "dual-display",
        [{"op": "update_task", "id": "F04", "set": {"title": "篡改"}}],
        c3, expected_revision=2, auto_approve=True,
    )
    assert agent_patch["ok"] is False and agent_patch["reason"] == "human_approval_required"


def test_r62_concurrent_race_v01_dual_prereqs_and_f04_recovery(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "race")
    c1, c2, c3, claude = (
        _agent("agent:c1", "Codex 01"),
        _agent("agent:c2", "Codex 02"),
        _agent("agent:c3", "Codex 03"),
        _agent("agent:cc", "Claude Code"),
    )
    draft = r6.propose_workflow("ink-frame", "dual-display", c1, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]

    # Two threads race to claim F01 and F04 (both write repo:ink-frame/BLE/send.ts)
    def _try(task, agent, inst):
        return r6.claim_task("ink-frame", task, agent, workflow_id="dual-display", instance_id=inst)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_try, "F01", c1, "race-1")
        f2 = pool.submit(_try, "F04", c3, "race-2")
        res1, res2 = f1.result(), f2.result()
    granted = [r for r in (res1, res2) if r.get("ok") and r.get("claim_granted")]
    blocked = [r for r in (res1, res2) if not r.get("ok") and r.get("state") == "conflict"]
    assert len(granted) == 1 and len(blocked) == 1

    # Release winner and run full V01 dual-prereq gate: V01 needs F02(verified) AND F03(accepted)
    winner = granted[0]
    winner_agent = c1 if winner["run"]["task_id"] == "F01" else c3
    winner_inst = winner["run"]["instance_id"]
    if winner["run"]["task_id"] == "F04":
        r6.release_task("ink-frame", "F04", winner_agent, workflow_id="dual-display", instance_id=winner_inst)
        assert r6.claim_task("ink-frame", "F01", c1, workflow_id="dual-display", instance_id="i1")["ok"]
        f01_inst = "i1"
    else:
        assert r6.preflight("ink-frame", "F04", c3, workflow_id="dual-display")["state"] == "conflict"
        f01_inst = winner_inst

    # Without patching F04, releasing F01 restores F04 to ready WITHOUT altering F04 definition
    sub_f01 = r6.submit_task(
        "ink-frame", "F01", c1, workflow_id="dual-display", instance_id=f01_inst,
        summary="接口和回归完成", outputs={"api": "api@1", "retry_report": "rep@1"},
        verification_evidence="passed", mark_verified=True, release_after=True,
    )
    assert sub_f01["ok"]
    f04_pf = r6.preflight("ink-frame", "F04", c3, workflow_id="dual-display")
    assert f04_pf["state"] == "ready" and f04_pf["read_only"] is False

    # Claim & verify F02, claim & submit/verify F03 (NOT yet accepted by human!)
    assert r6.claim_task("ink-frame", "F02", c2, workflow_id="dual-display", instance_id="i2")["ok"]
    r6.submit_task(
        "ink-frame", "F02", c2, workflow_id="dual-display", instance_id="i2",
        summary="Android 已接入", outputs={"android_build": "apk@1"},
        verification_evidence="ok", mark_verified=True, release_after=True,
    )
    assert r6.claim_task("ink-frame", "F03", claude, workflow_id="dual-display", instance_id="ic")["ok"]
    f03_sub = r6.submit_task(
        "ink-frame", "F03", claude, workflow_id="dual-display", instance_id="ic",
        summary="预览完成", outputs={"preview": "prev@1"},
        verification_evidence="8 samples checked", mark_verified=True, release_after=True,
    )
    # V01 must still wait because F03 requires human acceptance!
    v01_wait = r6.preflight("ink-frame", "V01", c1, workflow_id="dual-display")
    assert v01_wait["state"] == "waiting_dependency"

    # Human accepts F03 -> V01 is now ready
    assert r6.accept_submission(f03_sub["submission_id"], "accepted", owner, note="构图确认")["ok"]
    assert r6.preflight("ink-frame", "V01", c1, workflow_id="dual-display")["state"] == "ready"


def test_r62_limits_merge_risk_and_reschedule_keeps_original_due(tmp_path):
    _cfg, _db, _r5, r6, owner = build_r6_workspace(tmp_path / "limits")
    a = _agent("agent:a", "A")

    # 101 nodes exceeds MAX_NODES=100
    too_many = {
        "schema_version": 1,
        "tasks": [{"id": f"T{i:03d}", "title": f"t{i}", "writes": [f"repo:x/{i}"], "acceptance": "ok"} for i in range(101)],
        "edges": [],
    }
    res_nodes = r6.validate_workflow("ink-frame", a, input_format="graph", graph=too_many)
    assert res_nodes["ok"] is False and res_nodes["reason"] == "too_many_nodes"
    assert res_nodes["actual_count"] == 101 and res_nodes["limit"] == 100

    # >256 KiB Mermaid exceeds MAX_INPUT_BYTES
    huge_diagram = 'flowchart LR\n  A["' + ("x" * (260 * 1024)) + '"]'
    res_size = r6.validate_workflow("ink-frame", a, input_format="mermaid", diagram=huge_diagram)
    assert res_size["ok"] is False and res_size["reason"] == "input_too_large"
    assert res_size["actual_bytes"] > res_size["limit"]

    # Different branches on same repo/path emit non-blocking merge_risk warning
    branch_graph = {
        "schema_version": 1,
        "tasks": [
            {"id": "B1", "title": "分支A", "writes": ["repo:ink-frame@feat-a/BLE/send.ts"], "acceptance": "ok", "due": "2026-12-23T15:00:00+08:00"},
            {"id": "B2", "title": "分支B", "writes": ["repo:ink-frame@feat-b/BLE/send.ts"], "acceptance": "ok", "due": "2026-12-24T15:00:00+08:00"},
        ],
        "edges": [{"from": "B1", "to": "B2", "requires": "verified", "outputs": []}],
    }
    # Use parallel (no edge) for merge_risk warning check
    branch_parallel = {**branch_graph, "edges": []}
    mr_val = r6.validate_workflow("ink-frame", a, input_format="graph", graph=branch_parallel)
    assert mr_val["ok"] is True
    assert mr_val["potential_conflicts"] == []
    assert any(w.get("code") == "merge_risk" for w in mr_val["warnings"])

    # Manual reschedule keeps original_due and does NOT auto-shift downstream
    draft = r6.propose_workflow("ink-frame", "sched-wf", a, expected_revision=0, graph=branch_graph)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]
    patch = r6.patch_workflow(
        "ink-frame", "sched-wf",
        [{"op": "update_task", "id": "B1", "set": {"due": "2026-12-25T15:00:00+08:00"}}],
        owner, expected_revision=1, auto_approve=True, review_note="延期两天",
    )
    assert patch["ok"]
    assert any(w.get("code") == "reverse_deadline" for w in patch["warnings"])
    b1 = r6.task_detail_view("ink-frame", "B1", owner, workflow_id="sched-wf")["task"]
    b2 = r6.task_detail_view("ink-frame", "B2", owner, workflow_id="sched-wf")["task"]
    assert b1["due"] == "2026-12-25T15:00:00+08:00"
    assert b1["original_due"] == "2026-12-23T15:00:00+08:00"
    assert b2["due"] == "2026-12-24T15:00:00+08:00"

