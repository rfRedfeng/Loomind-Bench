"""Regression coverage for heartbeat gaps, scoped deltas and controlled downloads."""
import base64
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, build_r6_workspace
from loomind_bench.core.identity import Principal
from loomind_bench.web.server import create_app

P, W = "ink-frame", "dual-display"
BOT = Principal("agent:codex-a", "agent", frozenset({"read", "write"}), frozenset({"*"}), "bearer", "QA")


def setup_service(tmp_path, auth=True):
    cfg, db, r5, svc, owner = build_r6_workspace(tmp_path, with_auth=auth)
    draft = svc.propose_workflow(P, W, owner, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert svc.approve_draft(draft["draft_id"], owner)["ok"]
    return cfg, db, r5, svc, owner


@pytest.mark.parametrize("resume", ["renew", "progress", "claim"])
def test_late_heartbeat_never_recovers_offline_time(tmp_path, resume):
    _, _, _, s, _ = setup_service(tmp_path)
    args = dict(instance_id="heartbeat", workflow_id=W)
    assert s.claim_task(P, "F01", BOT, **args, heartbeat_enabled=True, now_ts=1000)["ok"]
    assert s.progress_task(P, "F01", "start", BOT, **args, now_ts=1010)["ok"]

    def timing(ts):
        return s.task_detail_view(P, "F01", BOT, workflow_id=W, now_ts=ts)["runs"][0]["timing"]

    assert timing(1609)["active_seconds"] == 599
    assert timing(1610)["state_reason"] == "stale_heartbeat"
    assert timing(1910)["active_seconds"] == 600
    assert timing(1910)["offline_seconds"] == 300
    if resume == "renew":
        result = s.renew_task(P, "F01", BOT, **args, heartbeat=True, now_ts=1910)
    elif resume == "claim":
        result = s.claim_task(P, "F01", BOT, **args, heartbeat_enabled=True, now_ts=1910)
    else:
        result = s.progress_task(P, "F01", "back", BOT, **args, now_ts=1910)
    assert result["ok"] and timing(1910)["liveness"] == "live"
    assert timing(1970)["active_seconds"] == 660
    assert timing(1970)["offline_seconds"] == 300
    assert s.release_task(P, "F01", BOT, **args, now_ts=2700)["ok"]
    assert timing(3100)["active_seconds"] == 1200
    assert timing(3100)["offline_seconds"] == 490


def test_enabling_heartbeat_does_not_backfill_unmonitored_work(tmp_path):
    _, _, _, s, _ = setup_service(tmp_path)
    args = dict(instance_id="i", workflow_id=W)
    assert s.claim_task(P, "F01", BOT, **args, heartbeat_enabled=False, now_ts=1000)["ok"]
    for ts, state in ((1010, "working"), (1060, "paused"), (1130, "working")):
        assert s.progress_task(P, "F01", state, BOT, **args, state=state, now_ts=ts)["ok"]
    before = s.collaboration_view(BOT, project_slug=P, now_ts=2030)["active_runs"][0]
    assert before["liveness"] == "unmonitored" and before["display_state"] == "unknown"
    assert before["timing"]["active_seconds"] == 0
    assert s.renew_task(P, "F01", BOT, **args, now_ts=2030)["ok"]
    t = s.collaboration_view(BOT, project_slug=P, now_ts=2090)["active_runs"][0]["timing"]
    assert t["active_seconds"] == 60 and t["paused_seconds"] == 70
    assert s.progress_task(P, "F01", "wait", BOT, **args, state="waiting_human", now_ts=2800)["ok"]
    t = s.collaboration_view(BOT, project_slug=P, now_ts=2900)["active_runs"][0]["timing"]
    assert t["waiting_human_seconds"] == 100 and t["active_seconds"] == 600
    assert t["liveness"] == "waiting_human"


def test_expiry_stops_at_heartbeat_cutoff(tmp_path):
    _, _, _, s, _ = setup_service(tmp_path)
    assert s.claim_task(P, "F01", BOT, workflow_id=W, ttl_min=30, heartbeat_enabled=True, now_ts=1000)["ok"]
    assert s.progress_task(P, "F01", "start", BOT, workflow_id=W, now_ts=1010)["ok"]
    assert not s.collaboration_view(BOT, project_slug=P, now_ts=4000)["active_runs"]
    t = s.task_detail_view(P, "F01", BOT, workflow_id=W, now_ts=4000)["runs"][0]["timing"]
    assert t["active_seconds"] == 600 and t["liveness"] == "expired"


def test_resume_directory_and_deltas_share_the_requested_scope(tmp_path):
    _, _, r5, s, owner = setup_service(tmp_path)
    task = dict(workflow_id=W, task_id="F01")
    cur = s.task_resume_pack(P, "F01", BOT, workflow_id=W)["cursor"]
    wf = s.directory(P, BOT, workflow_id=W)["cursor"]
    assert s.get_changes(P, BOT, **task, cursor=cur)["unchanged"]
    assert s.get_changes(P, BOT, task_id="F01", cursor=cur)["unchanged"]
    for change in ({}, {"workflow_id": W}, {"workflow_id": W, "task_id": "F03"}):
        assert s.get_changes(P, BOT, cursor=cur, **change)["reason"] == "cursor_invalidated"
    assert s.get_changes(P, owner, **task, cursor=cur)["status"] == 409
    for t in ("F03", "F01"):
        assert s.claim_task(P, t, BOT, workflow_id=W)["ok"]
    page = s.get_changes(P, BOT, cursor=cur, **task)
    assert [e["task"] for e in page["events"]] == ["F01"]
    assert s.get_changes(P, BOT, **task, cursor=page["cursor"])["unchanged"]
    assert [e["task"] for e in s.get_changes(P, BOT, workflow_id=W, cursor=wf)["events"]] == ["F03", "F01"]
    r5.save_member(P, {"principal_id": "human:guest", "display_name": "访客", "role": "viewer"})
    assert s.get_changes(P, BOT, cursor=page["cursor"], **task)["reason"] == "cursor_invalidated"


def test_task_downloads_legacy_mime_versions_revocation_and_output_refs(tmp_path):
    cfg, db, _, s, owner = setup_service(tmp_path, auth=False)
    content = "# 技术报告".encode()
    args = dict(kind="report", label="复验.md", workflow_id=W, task_id="F01",
                artifact_id="report-one", content_base64=base64.b64encode(content).decode())
    art = s.register_artifact(P, BOT, **args)["artifact"]
    assert art["mime"] == "text/markdown"
    assert not s.register_artifact("canvas-kit", owner, **args)["ok"]
    with db._connect() as conn:
        conn.execute("UPDATE r6_artifacts SET mime='' WHERE artifact_id='report-one'")
    assert s.claim_task(P, "F01", BOT, workflow_id=W)["ok"]
    sub = s.submit_task(P, "F01", BOT, workflow_id=W, summary="report",
                        outputs={"api": "https://example.invalid", "retry_report": {"artifact_id": "report-one"}},
                        artifacts=[{"artifact_id": "report-one", "version": "1"}])
    assert sub["ok"]
    with TestClient(create_app(config=cfg, db=db)) as c:
        def files():
            return c.get(f"/api/v1/r6/tasks/{P}/F01?workflow_id={W}").json()["submissions"][0]["downloads"]
        assert [a["filename"] for a in files()] == ["复验.md"]
        path = art["ref_uri"] + "?version=1"
        r = c.get(path)
        assert r.content == content and r.headers["content-type"].startswith("text/markdown")
        assert "复验.md" in unquote(r.headers["content-disposition"])
        assert "no-store" in r.headers["cache-control"]
        with db._connect() as conn:
            conn.execute("UPDATE r6_submissions SET artifacts_json='[]' WHERE submission_id=?", (sub["submission_id"],))
        assert len(files()) == 1
        assert s.register_artifact(P, BOT, version="2", **args)["ok"]
        assert c.get(path).status_code == 409
        assert s.revoke_artifact(P, "report-one", owner)["ok"]
        assert not files() and c.get(art["ref_uri"]).status_code == 404


def test_submit_after_gap_and_revoke_handoff(tmp_path):
    _, _, _, s, owner = setup_service(tmp_path)
    args = dict(workflow_id=W, instance_id="r")
    assert s.claim_task(P, "F01", BOT, **args, heartbeat_enabled=True, now_ts=1000)["ok"]
    assert s.progress_task(P, "F01", "start", BOT, **args, now_ts=1010)["ok"]
    sub = s.submit_task(P, "F01", BOT, **args, summary="report", outputs={"api": "a", "retry_report": "b"},
                        mark_verified=True, verification_evidence="ok", release_after=True, now_ts=2050)
    assert sub["ok"] and sub["handoffs"]
    run = s.task_detail_view(P, "F01", BOT, workflow_id=W, now_ts=2400)["runs"][0]
    assert run["timing"]["active_seconds"] == 600 and run["timing"]["offline_seconds"] == 440
    assert not s.collaboration_view(BOT, project_slug=P, now_ts=2400)["active_runs"]
    handoff = sub["handoffs"][0]
    assert s.accept_submission(sub["submission_id"], "returned", owner, note="retest")["ok"]
    assert not s.acknowledge_handoff(handoff["handoff_id"], handoff["to_task"], BOT)["ok"]
