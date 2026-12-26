"""The same workflow input drives previews, MCP proposals and actual collaboration."""
import asyncio
import json
from pathlib import Path

from examples.r6.r6_workspace import build_r6_workspace
from examples.r6.verify_dual_mcp import _call, create_mcp_server
from loomind_bench.core.identity import Principal


SLUG = "ink-frame"
PLAN = {
    "title": "交付",
    "tasks": [
        {"id": "A", "title": "接口", "outputs": ["api"], "acceptance": "通过", "writes": ["repo:demo/api"]},
        {"id": "B", "title": "联调", "acceptance": "通过", "writes": ["repo:demo/ui"]},
    ],
    "edges": [{"from": "A", "to": "B", "requires": "verified", "outputs": ["api"]}],
}


def test_preview_is_read_only_and_rejects_invalid_activity(tmp_path):
    _, _, _, service, owner = build_r6_workspace(tmp_path)
    activity = [{"task": "A", "state": "running", "action": "调试", "minutes": 3, "by": "Team"}]
    graph = dict(PLAN, activity=activity)
    before = service.collaboration_view(owner, project_slug=SLUG)
    result = service.preview_workflow(SLUG, owner, graph=graph, changes=[
        {"op": "activity", "task": "A", "minutes": 7, "action": "回归"},
    ])
    assert result["graph"]["activity"][0]["minutes"] == 7 and activity[0]["minutes"] == 3
    assert result["unmet_edges"] == 1
    for state, keys, expected in [("verified", [], False), ("submitted", ["api"], False),
                                  ("accepted", ["api"], False), ("verified", ["api"], True)]:
        preview = service.preview_workflow(SLUG, owner, graph=graph, changes=[
            {"op": "activity", "task": "A", "state": state, "outputs": keys},
        ])
        assert preview["gates"][0]["met"] == expected
    for change in [
        {"op": "activity", "task": "B", "state": "running", "by": "bot", "action": "test"},
        {"op": "activity", "task": "A", "minutes": -1},
        {"op": "add_edge", "from": "B", "to": "A"},
        {"op": "add_edge", "from": "B", "to": "missing"},
        {"op": "add_task", "id": "A", "title": "重复"},
    ]:
        assert not service.preview_workflow(SLUG, owner, graph=graph, changes=[change])["ok"]
    after = service.collaboration_view(owner, project_slug=SLUG)
    for key in ("drafts", "workflows", "active_runs", "recent_events"):
        assert before[key] == after[key]
    limited = Principal("agent:p", "agent", frozenset({"read"}), frozenset({"project:elsewhere"}), "bearer", "bot")
    assert not service.preview_workflow(SLUG, limited, graph=graph)["ok"]


def test_mcp_incremental_preview_and_live_gates(tmp_path):
    cfg, db, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    server = create_mcp_server(db, cfg, r5_store=r5, r6_store=svc)
    agent = Principal("agent:renderer", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Renderer")
    ref = {"project_slug": SLUG, "workflow_id": "demo"}
    async def story():
        check = await _call(server, agent, "read", "loomind_workflow", {"action": "preview", **ref, "graph": PLAN})
        assert check["ok"] and check["preview_only"] and "graph" not in check
        draft = await _call(server, agent, "write", "loomind_workflow", {"action": "propose", **ref, "graph": PLAN})
        assert svc.approve_draft(draft["draft_id"], owner)["ok"]
        patch = [{"op": "add_task", "id": "C", "title": "复查"}, {"op": "add_edge", "from": "B", "to": "C"}]
        args = {"action": "preview", **ref, "changes": patch}
        stale = await _call(server, agent, "read", "loomind_workflow", {**args, "expected_revision": 0})
        assert stale["reason"] == "revision_conflict"
        delta = await _call(server, agent, "read", "loomind_workflow", {**args, "expected_revision": 1})
        assert delta["summary"]["task_count"] == 3
        assert not svc.get_workflow(SLUG, "demo", owner)["drafts"]
        claim = await _call(server, agent, "write", "loomind_work", {
            **ref, "action": "claim", "task_id": "A", "instance_id": "ui", "heartbeat_enabled": True,
        })
        assert claim["ok"]
        run = {**ref, "instance_id": "ui", "run_id": claim["run_id"], "lease_epoch": claim["lease_epoch"], "task_id": "A"}
        progress = await _call(server, agent, "write", "loomind_work", {
            **run, "action": "progress", "state": "working", "text": "核对接口字段",
        })
        assert progress["ok"]
        tasks = svc.collaboration_view(owner, project_slug=SLUG)["workflows"][0]["tasks"]
        assert len(tasks) == 2 and tasks[0]["active_run"]["current_action"] == "核对接口字段"
        assert tasks[0]["outputs"] == ["api"]
        assert tasks[1]["preflight"]["prerequisites"][0]["met"] is False
        assert (await _call(server, agent, "write", "loomind_work", {
            **run, "action": "submit", "summary": "完成", "outputs": {"api": "v1"},
            "mark_verified": True, "verification_evidence": "接口回归通过",
        }))["ok"]
        ready = svc.preflight(SLUG, "B", owner, workflow_id="demo")
        gate = svc.collaboration_view(owner, project_slug=SLUG)["workflows"][0]["tasks"][1]["preflight"]
        assert gate["prerequisites"] == ready["prerequisites"] and gate["prerequisites"][0]["met"]
        assert gate["inputs"] == ready["inputs"] == [{"key": "api", "ref": "v1"}]
    asyncio.run(story())


def test_registered_snapshot_gates(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path)
    path = Path(__file__).resolve().parents[1] / "docs/acceptance/r7/registration/workflow-v1.json"
    graph = json.loads(path.read_text(encoding="utf8"))
    result = svc.preview_workflow(SLUG, owner, graph=graph)
    assert result["summary"]["task_count"] == 23
    assert len(result["gates"]) == result["unmet_edges"] == 34
    assert len([g for g in result["gates"] if g["from"] == "G1"]) == 7
    assert {(g["from"], g["to"]) for g in result["gates"]} == {(g["from"], g["to"]) for g in graph["edges"]}
