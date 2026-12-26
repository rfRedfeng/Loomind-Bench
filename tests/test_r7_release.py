import asyncio
from examples.r6.r6_workspace import build_r6_workspace, DUAL_DISPLAY_GRAPH, DUAL_DISPLAY_ARCHITECTURE
from examples.r6.verify_dual_mcp import create_mcp_server, _call
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.r7_registration import delegate

P = "ink-frame"
W = "test-r7"
BOT = Principal("agent:codex-a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "Bot")
GRAPH = dict(DUAL_DISPLAY_GRAPH, architecture=DUAL_DISPLAY_ARCHITECTURE)
SPEC = {
    "id": "logs",
    "label": "联调",
    "purpose": "记录联调",
    "collection": {"id": "logs", "label": "记录", "fields": {"title": "text", "task_ref": "text"}},
    "views": [{"id": "log-table", "type": "RecordTable", "source": "logs", "actions": ["create", "update"]}],
}


def test_register_mcp_recovery(tmp_path):
    cfg, db, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    r5.set_scene("personal")

    def call(action, **kwargs):
        server = create_mcp_server(db, cfg, r5_store=r5, r6_store=svc)
        return asyncio.run(
            _call(server, BOT, "write", "loomind_register", dict(action=action, project_slug=P, **kwargs))
        )

    data = dict(
        workflow=dict(id=W, expected_revision=0, graph=GRAPH),
        app={"spec": SPEC},
        bindings=[
            dict(id="flow", workflow_id=W, type="WorkflowGraph"),
            dict(id="arch", workflow_id=W, type="ProjectArchitecture"),
            dict(id="logs", workflow_id=W, view_id="log-table", task_ref_field="task_ref"),
        ],
    )
    preview = call("preview", **data)
    assert preview["ok"], preview
    args = dict(registration_id=preview["registration_id"], request_id="new")
    pending = call("apply", **args)
    assert pending["state"] == "pending" and not pending["ok"], pending
    assert not svc.work_plan(P, owner)["workflows"]
    assert delegate(svc, P, owner, BOT.principal_id, True)["ok"]
    done = call("apply", **args)
    assert done["ok"] and done["state"] == "published", str(done)
    assert done == call("apply", **args) == call("status", registration_id=args["registration_id"])
    assert call("preview", request_id="new", workflow=data["workflow"])["reason"] == "request_id_conflict"
    discovered = call("discover")
    assert "logs" in discovered["panels"], discovered
    ops = OperationService(db)
    for tid, allowed in (("F01", True), ("XXX", False)):
        result = ops.execute(
            "dataset.logs", dict(operation="create", data=dict(title="检查", task_ref=tid), request_id=tid), BOT
        )
        assert result["ok"] == allowed, result
    assert discovered["panels"] != call("discover")["panels"]
    patch = [dict(op="update_requirement", feature_id="display", id="R2", set={"text": "需要回执"})]
    preview = call("preview", workflow=dict(id=W, expected_revision=1, changes=patch))
    assert preview["parts"]["workflow"]["approval"], preview
    assert call("apply", registration_id=preview["registration_id"], request_id="patch")["state"] == "pending"


def start(tmp_path):
    cfg, db, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    draft = svc.propose_workflow(P, W, owner, expected_revision=0, graph=GRAPH)
    assert svc.approve_draft(draft["draft_id"], owner)["ok"]
    return svc, owner


def test_review_and_atomic_takeover(tmp_path):
    svc, owner = start(tmp_path)
    args = dict(workflow_id=W, instance_id="a")
    run = svc.claim_task(P, "F01", BOT, **args)
    args.update(run_id=run["run_id"], lease_epoch=run["lease_epoch"])
    change = dict(
        action="record_change",
        text="输入已更换",
        impact="input",
        changed_by="用户",
        request_id="change",
        expected_revision=1,
    )
    event = svc.change_basis(P, W, "F01", BOT, **change)
    assert svc.change_basis(P, W, "F01", BOT, **change)["duplicate"]
    assert not svc.submit_task(P, "F01", BOT, summary="old", **args)["ok"]
    assert svc.preflight(P, "F01", BOT, workflow_id=W)["change_seq"] == event["seq"]
    assert svc.preflight(P, "F03", BOT, workflow_id=W)["state"] == "ready"
    assert not svc.claim_task(P, "F01", owner, workflow_id=W, takeover_run=run["run_id"], note="交接")["ok"]
    review = dict(
        action="recheck",
        text="已重读",
        expected_revision=1,
        change_seq=event["seq"],
        run_id=args["run_id"],
        lease_epoch=args["lease_epoch"],
        instance_id="a",
    )
    assert svc.change_basis(P, W, "F01", BOT, **review)["ok"]
    assert svc.claim_task(P, "F01", owner, workflow_id=W, takeover_run=run["run_id"], note="接手")["ok"]
    assert not svc.progress_task(P, "F01", "旧执行", BOT, **args)["ok"]


def test_multiple_gates_pagination_and_scope(tmp_path):
    svc, owner = start(tmp_path)
    assert svc.claim_task(P, "F03", BOT, workflow_id=W)["ok"]
    sub = svc.submit_task(
        P, "F03", BOT, workflow_id=W, summary="预览", outputs={"preview": "v1"}, release_after=True
    )
    receipt = svc.accept_submission(sub["submission_id"], "accepted", owner)
    assert receipt["handoff_available"] == ["V01"] and not receipt["unlocked"], receipt
    cursor = svc.directory(P, BOT)["cursor"]
    assert not svc.get_changes(P, owner, cursor=cursor)["ok"]
    with svc.db._connect() as conn:
        for i in range(205):
            svc._append_event(conn, P, W, "F03", "progress", str(i))
    for count, more in ((100, True), (100, True), (5, False)):
        delta = svc.get_changes(P, BOT, cursor=cursor, max_bytes=50000)
        assert len(delta["events"]) == count and delta["has_more"] == more
        cursor = delta["cursor"]
    assert svc.get_changes(P, BOT, cursor=cursor)["unchanged"]
    comp = svc.directory(P, BOT, workflow_id=W, component_id="BLE")
    link = next(r["link"] for r in comp["items"] if "link" in r)
    change = svc.patch_workflow(
        P, W, [dict(op="update_link", id=link["id"], set={"label": "接口"})], BOT, expected_revision=1
    )
    assert change["ok"], change


def test_binding_http_and_human_changes(tmp_path):
    from fastapi.testclient import TestClient
    from loomind_bench.web.server import create_app
    from loomind_bench.core.r7_registration import Registration
    from loomind_bench.core.builder import BuilderService
    from loomind_bench.core.page_store import PageStore

    cfg, db, _, svc, owner = build_r6_workspace(tmp_path)
    reg = Registration(svc, BuilderService(db, PageStore(db, tmp_path / "pages")), owner)
    view = reg.call(
        "preview",
        P,
        {"spec": SPEC},
        {"id": W, "graph": GRAPH},
        [
            dict(id="flow", workflow_id=W, type="WorkflowGraph"),
            dict(id="arch", workflow_id=W, type="ProjectArchitecture"),
        ],
        "",
        "",
    )
    done = reg.call("apply", P, {}, {}, [], view["registration_id"], "bind")
    assert done["ok"], done
    with TestClient(create_app(cfg, db)) as client:
        bindings = client.get("/api/v1/r6/bindings/logs").json()["bindings"]
        assert bindings[0]["workflow"]["revision"] == 1 and bindings[1]["panel"]["tasks"]
        ref = dict(workflow_id=W, expected_revision=1, instance_id="user-1")

        def send(endpoint, **kwargs):
            return client.post(
                f"/api/v1/r6/tasks/{P}/F01/{endpoint}", json={**ref, **kwargs}, headers={"X-Loomind-CSRF": "1"}
            )

        claim = send("claim").json()
        assert claim["claim_granted"]
        event = send("change", **{"text": "输入变化", "impact": "input", "action": "record_change"}).json()
        assert event["review_required"]
        detail = client.get(f"/api/v1/r6/tasks/{P}/F01?workflow_id={W}").json()
        assert detail["preflight"]["change_seq"] == event["seq"] and detail["can_work"]


def test_agent_compact_progress_and_replay(tmp_path):
    cfg, db, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=True)
    draft = svc.propose_workflow(P, W, owner, expected_revision=0, graph=GRAPH)
    assert svc.approve_draft(draft["draft_id"], owner)["ok"]
    server = create_mcp_server(db, cfg, r5_store=r5, r6_store=svc)
    args = dict(project_slug=P, workflow_id=W, task_id="F01", instance_id="worker")

    def call(action, **options):
        return asyncio.run(_call(server, BOT, "write", "loomind_work", dict(action=action, **args, **options)))

    claim = call("claim", expected_revision=1)
    options = dict(run_id=claim["run_id"], lease_epoch=claim["lease_epoch"], request_id="one",
                   text="复核回执", next_step="确认输出", compact=True)
    response = call("progress", **options)
    assert "run" not in response and response["status"] == "working"
    assert response["cursor"] == "c" + response["event"]
    replay = call("progress", **options)
    assert replay["duplicate"] and replay["cursor"] == response["cursor"]
    assert call("changes", cursor=response["cursor"])["unchanged"]
