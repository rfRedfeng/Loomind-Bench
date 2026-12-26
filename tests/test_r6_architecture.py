"""Published design, executable gates and mutually compatible task selection."""
from copy import deepcopy

from examples.r6.r6_workspace import DUAL_DISPLAY_ARCHITECTURE, DUAL_DISPLAY_GRAPH, build_r6_workspace
from loomind_bench.core.identity import Principal


def test_feature_plan_and_component_graph(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    agent = Principal("agent:codex", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex")
    slug, wf = "ink-frame", "dual-display"
    design = deepcopy(DUAL_DISPLAY_ARCHITECTURE)
    design["features"][0]["requirements"].append({"id": "R4", "text": "主动取消", "tasks": []})
    graph = dict(DUAL_DISPLAY_GRAPH, architecture=design)
    draft = svc.propose_workflow(slug, wf, agent, expected_revision=0, graph=graph)
    assert draft["ok"], draft
    assert not svc.work_plan(slug, agent)["workflows"]
    assert not svc.approve_draft(draft["draft_id"], agent)["ok"]
    assert svc.approve_draft(draft["draft_id"], owner)["ok"]
    assert svc.project_architecture(slug, agent)["workflows"][0]["architecture"] == design
    assert svc.work_plan(slug, agent)["workflows"][0]["component_count"] == 4
    plan = svc.work_plan(slug, agent, workflow_id=wf, feature_id="display")
    assert plan["feature"] == design["features"][0] and plan["unassigned_requirements"] == ["R4"]
    assert plan["parallel_candidates"] == ["F01", "F03"]
    assert plan["alternatives"][0]["id"] == "F04" and plan["alternatives"][0]["with"] == "F01"
    gates = next(t for t in plan["tasks"] if t["id"] == "V01")["prerequisites"]
    assert [(g["from"], g["requires"], g["met"]) for g in gates] == [("F02", "verified", False), ("F03", "accepted", False)]
    assert not svc.claim_task(slug, "V01", agent, workflow_id=wf)["ok"]
    assert svc.claim_task(slug, "F01", agent, workflow_id=wf, instance_id="p1")["ok"]
    pack = svc.task_resume_pack(slug, "F01", agent, workflow_id=wf, instance_id="p1")
    assert pack["design"]["requirements"][0]["id"] == "R2"
    assert pack["task"]["outputs"] == ["api", "retry_report"]
    assert svc.work_plan(slug, agent, workflow_id=wf)["parallel_candidates"] == ["F03"]
    assert svc.claim_task(slug, "F04", agent, workflow_id=wf, instance_id="p2", writes=[])["reason"] == "scope_mismatch"
    assert svc.claim_task(slug, "F04", agent, workflow_id=wf, instance_id="p2")["reason"] == "scope_conflict"
    assert svc.claim_task(slug, "F03", agent, workflow_id=wf, instance_id="p3")["ok"]
    assert not svc.work_plan(slug, agent, workflow_id=wf, feature_id="absent")["ok"]
    scoped = Principal("agent:restricted", "agent", frozenset({"read"}), frozenset({"project:ink-frame"}), "bearer", "Scoped")
    assert not svc.work_plan("secret-lab", scoped)["ok"]

    bad = svc.patch_workflow(slug, wf, [{"op": "remove_task", "id": "F01"}], agent, expected_revision=1)
    assert bad["reason"] == "invalid_architecture"
    update = deepcopy(design)
    update["features"][0]["requirements"][1]["text"] = "回执需要完整时间戳"
    change = svc.patch_workflow(slug, wf, [{"op": "set_architecture", "architecture": update}], agent, expected_revision=1)
    assert change["ok"] and change["diff"]["impacted_runs"] == ["F01"]
    assert svc.approve_draft(change["draft_id"], owner)["ok"]
    stale = svc.claim_task(slug, "F04", agent, workflow_id=wf, expected_revision=1)
    assert stale["reason"] == "revision_conflict" and not stale["claim_granted"]
    running = svc.work_plan(slug, agent, workflow_id=wf, task_id="F01")["tasks"][0]
    assert running["state"] == "review" and running["run"]["input_changed"]
    assert svc.get_workflow(slug, wf, owner, revision=1)["graph"]["architecture"] == design
    assert svc.work_plan(slug, agent, workflow_id=wf, task_id="F01")["design"]["requirements"][0]["text"] == "回执需要完整时间戳"
    assert svc.submit_task(slug, "F01", agent, workflow_id=wf, instance_id="p1", summary="old")["reason"] == "input_changed_pause"


def test_overlap_and_shared_reads(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path)
    tasks = [{"id": name, "title": name, "reads": ["repo:app/api"], "writes": [], "acceptance": "checked"}
             for name in ["A", "B", "C"]]
    tasks[2].update(reads=[], writes=["repo:app/api/model.ts"])
    draft = svc.propose_workflow("ink-frame", "shared", owner, expected_revision=0, graph={"tasks": tasks, "edges": []})
    assert svc.approve_draft(draft["draft_id"], owner)["ok"]
    plan = svc.work_plan("ink-frame", owner, workflow_id="shared")
    assert plan["parallel_candidates"] == ["A", "B"]
    assert plan["alternatives"][0]["kind"] == "write_read"
    assert svc.project_architecture("ink-frame", owner)["workflows"][0]["architecture"] is None


def test_personal_workflow_approval_independent_from_document_review(tmp_path):
    _, _, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    r5.set_scene("personal")
    slug = "ink-frame"
    agent = Principal("agent:codex", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Codex")
    viewer = Principal("human:visitor", "human", frozenset({"read"}), frozenset({"*"}), "cookie", "Visitor")
    assert not r5.can(owner, slug, "review")
    draft = svc.propose_workflow(slug, "self", agent, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    did = draft["draft_id"]
    for p in (agent, viewer):
        assert not svc.collaboration_view(p, project_slug=slug)["drafts"][0]["can_approve"]
        assert svc.approve_draft(did, p)["reason"] == "human_approval_required"
        assert svc.reject_draft(did, p)["reason"] == "human_approval_required"
    assert svc.collaboration_view(owner, project_slug=slug)["drafts"][0]["can_approve"]
    assert svc.approve_draft(did, owner)["ok"]
    assert not svc.task_detail_view(slug, "F01", agent, workflow_id="self")["can_accept"]
    assert r5.get_scene_id() == "personal" and not r5.can(owner, slug, "review")
