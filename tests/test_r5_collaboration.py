"""R5 collaboration: identities, permissions, proposals, uploads and responses."""
from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from examples.r5.r5_workspace import TOKENS, build_workspace
from loomind_bench.web.server import create_app

CSRF = {"X-Loomind-CSRF": "1"}


def _app(tmp_path, *, with_auth=False):
    cfg = build_workspace(tmp_path / ("r5-auth" if with_auth else "r5-open"), port=0, with_auth=with_auth)
    return create_app(config=cfg)


def _login(app, token):
    client = TestClient(app, base_url="http://127.0.0.1")
    res = client.post("/api/v1/login", json={"token": token})
    assert res.status_code == 200, res.text
    return client


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _tiny_png(width=64, height=48):
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + bytes([8, 2, 0, 0, 0]) + b"\0\0\0\0")


def test_r5_scene_templates_and_personal_review_switch(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        home = client.get("/api/v1/r5/home").json()
        assert home["scene"]["id"] == "team"
        switched = client.post("/api/v1/r5/scene", json={"scene": "class"}, headers=CSRF)
        assert switched.status_code == 200
        assert switched.json()["scene"]["home_title"] == "班级总览"
        project = client.get("/api/v1/r5/projects/ink-frame").json()
        assert project["scene"]["nav_labels"]["evidence"] == "作业与成果"
        personal = client.post("/api/v1/r5/scene", json={"scene": "personal"}, headers=CSRF)
        assert personal.json()["scene"]["review_enabled"] is False
        doc = client.get("/api/v1/r5/documents/IF-07").json()
        assert doc["review_enabled"] is False
        blocked = client.post("/api/v1/r5/documents/IF-07/review", json={"action": "approve", "note": ""}, headers=CSRF)
        assert blocked.status_code == 422
        assert "未启用送审" in blocked.json()["detail"]
        client.post("/api/v1/r5/scene", json={"scene": "team"}, headers=CSRF)
        assert client.post("/api/v1/r5/documents/IF-07/review", json={"action": "approve", "note": "方向同意"}, headers=CSRF).status_code == 200


def test_r5_members_permissions_private_annotations_and_media_revocation(tmp_path):
    app = _app(tmp_path, with_auth=True)
    teacher = _login(app, TOKENS["teacher"])
    student_a = _login(app, TOKENS["student_a"])
    student_b = _login(app, TOKENS["student_b"])
    owner_admin = _login(app, TOKENS["owner"])

    # Private project is hidden from non-members everywhere, including media and legacy project APIs.
    assert student_b.get("/api/v1/r5/projects/ink-frame").status_code == 403
    assert "ink-frame" not in [p["slug"] for p in student_b.get("/api/v1/r5/home").json().get("projects", [])]
    assert student_b.get("/api/v1/r5/home").json()["featured"]["slug"] != "ink-frame"
    assert student_b.get("/api/v1/r5/media/target-v3.svg").status_code == 403
    legacy = [p["slug"] for p in student_b.get("/api/v1/projects").json()["projects"]]
    assert "ink-frame" not in legacy
    assert student_b.get("/api/v1/projects/ink-frame").status_code == 403
    # Legacy business pages/status/timeline projections are filtered by the same R5 visibility.
    page_projects = student_b.get("/api/v1/pages/projects").json()["data"]
    assert "ink-frame" not in [p["slug"] for p in page_projects["main"] + page_projects["others"]]
    status_view = student_b.get("/api/v1/status").json()
    assert "ink-frame" not in [p["slug"] for p in status_view.get("available", [])]
    assert "ink-frame" not in [i.get("slug") for i in student_b.get("/api/v1/timeline?days=30").json().get("items", [])]

    # Member editor can read/comment/edit but cannot review or accept.
    assert student_a.get("/api/v1/r5/projects/ink-frame").status_code == 200
    assert student_a.get("/api/v1/r5/media/target-v3.svg").status_code == 200
    doc = student_a.get("/api/v1/r5/documents/IF-07").json()
    assert doc["my_role"] == "editor" and doc["can_review"] is False
    quote = "请用同一组风景照、合影和名片，在两种屏幕上分别验证。"
    added = student_a.post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p7", "quote": quote, "comment": "公开批注", "intent": "question",
    }, headers=CSRF)
    assert added.status_code == 200, added.text
    private = student_a.post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p6", "quote": "自动延展底色只保留为后续想法",
        "comment": "只给老师看的私下评语", "visibility": "private",
    }, headers=CSRF)
    assert private.status_code == 200, private.text
    assert student_a.post("/api/v1/r5/documents/IF-07/review", json={"action": "approve", "note": "代签"}, headers=CSRF).status_code == 403
    ev = next(e for e in teacher.get("/api/v1/r5/projects/ink-frame").json()["evidence"] if e["kind"] == "actual")
    assert student_a.post(f"/api/v1/r5/evidence/{ev['id']}/acceptance", json={"decision": "accepted", "note": ""}, headers=CSRF).status_code == 403

    # Owner sees all annotations; adding a viewer member reveals only public annotations.
    teacher_doc = teacher.get("/api/v1/r5/documents/IF-07").json()
    assert len(teacher_doc["annotations"]) == 4
    members = teacher.get("/api/v1/r5/projects/ink-frame/members").json()["members"]
    assert {m["principal_id"] for m in members} == {"human:teacher", "human:student-a"}
    assert student_b.get("/api/v1/r5/projects/ink-frame/members").status_code == 403
    added_member = teacher.post("/api/v1/r5/projects/ink-frame/members", json={
        "principal_id": "human:student-b", "display_name": "学生乙", "role": "viewer",
    }, headers=CSRF)
    assert added_member.status_code == 200
    viewer_doc = student_b.get("/api/v1/r5/documents/IF-07").json()
    viewer_comments = [a["comment"] for a in viewer_doc["annotations"]]
    assert "公开批注" in viewer_comments
    assert "只给老师看的私下评语" not in viewer_comments
    assert viewer_doc["can_write"] is False and viewer_doc["can_review"] is False
    viewer_project = student_b.get("/api/v1/r5/projects/ink-frame").json()
    assert viewer_project["documents"][0]["annotation_count"] == 3
    teacher_project = teacher.get("/api/v1/r5/projects/ink-frame").json()
    assert teacher_project["documents"][0]["annotation_count"] == 4
    viewer_page = student_b.get("/api/v1/pages/projects").json()["data"]
    assert "ink-frame" in [p["slug"] for p in viewer_page["main"] + viewer_page["others"]]
    assert student_b.post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p7", "quote": quote, "comment": "越权",
    }, headers=CSRF).status_code == 403

    # Revoking student-b membership invalidates project, home list and cached media links immediately.
    removed = teacher.delete("/api/v1/r5/projects/ink-frame/members/human:student-b", headers=CSRF)
    assert removed.status_code == 200
    assert student_b.get("/api/v1/r5/projects/ink-frame").status_code == 403
    assert student_b.get("/api/v1/r5/documents/IF-07").status_code == 403
    assert student_b.get("/api/v1/r5/media/target-v3.svg").status_code == 403
    assert student_b.get("/api/v1/r5/media/actual-r1.svg").status_code == 403

    # Scoped agents follow project grants and never sign review/acceptance.
    editor_agent = _bearer(TOKENS["agent_editor"])
    reader_agent = _bearer(TOKENS["agent_reader"])
    outsider_agent = _bearer(TOKENS["agent_outsider"])
    assert TestClient(app).get("/api/v1/r5/projects/ink-frame", headers=editor_agent).status_code == 200
    assert TestClient(app).get("/api/v1/r5/projects/ink-frame", headers=reader_agent).status_code == 200
    assert TestClient(app).get("/api/v1/r5/projects/ink-frame", headers=outsider_agent).status_code == 403
    assert TestClient(app).get("/api/v1/r5/media/target-v3.svg", headers=outsider_agent).status_code == 403
    agent_comment = TestClient(app).post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p7", "quote": quote, "comment": "Agent 公开批注",
    }, headers=editor_agent)
    assert agent_comment.status_code == 200, agent_comment.text
    assert TestClient(app).post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p7", "quote": quote, "comment": "只读 Agent",
    }, headers=reader_agent).status_code == 403
    assert TestClient(app).post("/api/v1/r5/documents/IF-07/review", json={
        "action": "approve", "note": "Agent 代签",
    }, headers=editor_agent).status_code == 403
    assert TestClient(app).post(f"/api/v1/r5/evidence/{ev['id']}/acceptance", json={
        "decision": "accepted", "note": "",
    }, headers=editor_agent).status_code == 403

    # Owner/admin can review and manage; removing the last owner is rejected.
    assert teacher.post("/api/v1/r5/documents/IF-07/review", json={"action": "approve", "note": "方向同意"}, headers=CSRF).status_code == 200
    assert teacher.post(f"/api/v1/r5/evidence/{ev['id']}/acceptance", json={"decision": "accepted", "note": "实拍通过"}, headers=CSRF).status_code == 200
    last_owner = teacher.delete("/api/v1/r5/projects/ink-frame/members/human:teacher", headers=CSRF)
    assert last_owner.status_code == 422
    assert owner_admin.get("/api/v1/r5/projects/ink-frame").status_code == 200


def test_reschedule_inferred_delivery_and_clear_deadline(tmp_path):
    app = _app(tmp_path)
    with app.state.db._connect() as conn:
        conn.execute("INSERT INTO projects(slug, name, deadline, updated_at) "
                     "VALUES ('legacy', '旧项目', '2026-12-24', '2026-12-01')")
    url = "/api/v1/r5/projects/legacy"
    with TestClient(app) as client:
        inferred = client.get(url).json()["deliverables"][0]
        assert inferred["inferred"]
        body = {"deliverable_id": inferred["id"], "due_delivery": "2026-12-29T12:00:00+08:00",
                "due_review": "", "request_id": "legacy-first", "source": "改期测试"}

        def post(**overrides):
            return client.post(url + "/reschedule", json={**body, **overrides}, headers=CSRF)

        def schedule_dates():
            return [item["date"] for item in client.get("/api/v1/r6/schedule").json()["items"]
                    if item["project_slug"] == "legacy" and item["kind"] in ("delivery", "deadline")]

        assert post(deliverable_id="deadline-other").status_code == 404
        assert post(due_delivery="2026-02-30").status_code == 422
        saved = post()
        assert saved.status_code == 200, saved.text
        assert saved.json()["result"]["changed"] == {"due_delivery": body["due_delivery"]}
        assert post().json()["result"] == saved.json()["result"]
        project = client.get(url).json()
        assert project["project"]["deadline"] == "2026-12-29"
        delivery, = project["deliverables"]
        assert delivery["due_delivery"] == body["due_delivery"]
        change, = project["changes"]
        assert (change["old_value"], change["new_value"], change["source"]) == (
            "2026-12-24", body["due_delivery"], "改期测试")
        assert schedule_dates() == ["2026-12-29"]
        # A stale tab must not overwrite a real delivery created since it opened.
        assert post(request_id="legacy-stale", due_delivery="").status_code == 404
        assert post(request_id="legacy-clear", deliverable_id=delivery["id"], due_delivery="").is_success
        cleared = client.get(url).json()
        assert cleared["project"]["deadline"] == cleared["deliverables"][0]["due_delivery"] == ""
        assert schedule_dates() == []


def test_r5_agent_request_proposals_and_reschedule(tmp_path):
    app = _app(tmp_path, with_auth=True)
    teacher = _login(app, TOKENS["teacher"])
    agent = _bearer(TOKENS["agent_builder"])
    outsider = _bearer(TOKENS["agent_outsider"])
    raw = TestClient(app)

    # Panel instruction is durable while the agent is offline.
    created = teacher.post("/api/v1/r5/requests", json={
        "kind": "create_panel", "message": "建一个 InkFrame 双屏适配面板，林溪负责，12月25日12点交付双屏素材",
    }, headers=CSRF)
    assert created.status_code == 200, created.text
    request_id = created.json()["request"]["id"]
    assert created.json()["request"]["status"] == "pending"
    assert raw.get("/api/v1/r5/requests?status=pending", headers=agent).status_code == 200
    assert any(r["id"] == request_id for r in raw.get("/api/v1/r5/requests?status=pending", headers=agent).json()["requests"])
    assert raw.post(f"/api/v1/r5/requests/{request_id}/claim", headers=outsider).status_code == 403
    claimed = raw.post(f"/api/v1/r5/requests/{request_id}/claim", headers=agent)
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["request"]["status"] == "claimed"
    # Second agent cannot claim the same request.
    assert raw.post(f"/api/v1/r5/requests/{request_id}/claim", headers=_bearer(TOKENS["agent_builder_2"])).status_code == 409

    # Agent returns a structured proposal (same shape as the panel proposal).
    proposal = raw.post(f"/api/v1/r5/requests/{request_id}/proposal", json={
        "kind": "create_project",
        "fields": {
            "name": "InkFrame 双屏适配", "owner": "林溪", "deliverable_title": "双屏素材",
            "due_delivery": "2026-12-25T12:00:00+08:00", "due_review": "",
            "overview_md": "验证同一构图在不同尺寸彩色墨水屏上的呈现。",
            "brief_md": "按用户原话记录：12 月 25 日 12 点交付双屏素材。",
        },
        "sources": [{"type": "message", "excerpt": "12月25日12点交付双屏素材"}],
        "missing": [],
    }, headers=agent)
    assert proposal.status_code == 200, proposal.text
    proposal_id = proposal.json()["proposal"]["id"]
    assert proposal.json()["proposal"]["status"] == "draft"

    # Agent cannot confirm a new project on behalf of the human.
    assert raw.post(f"/api/v1/r5/proposals/{proposal_id}/confirm", json={"request_id": "agent-confirm"}, headers=agent).status_code == 403
    confirmed = teacher.post(f"/api/v1/r5/proposals/{proposal_id}/confirm", json={
        "request_id": "confirm-create-1",
    }, headers=CSRF)
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()["result"]
    slug = result["project_slug"]
    assert result["due_delivery"] == "2026-12-25T12:00:00+08:00"
    project = teacher.get(f"/api/v1/r5/projects/{slug}").json()
    assert project["content"]["owner"] == "林溪"
    assert project["documents"] == []
    assert project["deliverables"][0]["title"] == "双屏素材"
    assert project["deliverables"][0]["due_delivery"] == "2026-12-25T12:00:00+08:00"
    assert project["my_role"] == "owner"
    assert teacher.get("/api/v1/r5/requests?status=all").json()["requests"][0]["status"] == "processed"
    # Confirming the same request again is idempotent; the project and record are not duplicated.
    replay = teacher.post(f"/api/v1/r5/proposals/{proposal_id}/confirm", json={"request_id": "confirm-create-1"}, headers=CSRF)
    assert replay.status_code == 200 and replay.json()["result"]["project_slug"] == slug
    names = [p["name"] for p in teacher.get("/api/v1/r5/projects").json()["projects"]]
    assert names.count("InkFrame 双屏适配") == 1
    # Same-name conflict is reported for a fresh proposal.
    dup = raw.post("/api/v1/r5/proposals", json={"kind": "create_project", "fields": {"name": "InkFrame 双屏适配"}}, headers=agent)
    assert dup.status_code == 200, dup.text
    dup_confirm = teacher.post(f"/api/v1/r5/proposals/{dup.json()['proposal']['id']}/confirm", json={"request_id": "confirm-dup"}, headers=CSRF)
    assert dup_confirm.status_code == 409

    # Existing project reschedule from a sentence: only the delivery deadline changes; review date and overview stay.
    before = teacher.get("/api/v1/r5/projects/ink-frame").json()
    review_before = before["deliverables"][0]["due_review"]
    overview_rev = before["content"]["overview"]["revision"]
    brief_rev = before["content"]["brief"]["revision"]
    req2 = teacher.post("/api/v1/r5/requests", json={
        "kind": "project_command", "project_slug": "ink-frame", "message": "改到 25 日 12 点交，审阅照旧",
    }, headers=CSRF)
    assert req2.status_code == 200, req2.text
    req2_id = req2.json()["request"]["id"]
    drafted = raw.post(f"/api/v1/r5/requests/{req2_id}/proposal", headers=agent, json={
        "kind": "update_project", "project_slug": "ink-frame",
        "fields": {"due_delivery": "2026-12-25T12:00:00+08:00"},
    })
    assert drafted.status_code == 200, drafted.text
    draft = drafted.json()["proposal"]
    assert draft["kind"] == "update_project"
    assert draft["project_slug"] == "ink-frame"
    assert draft["fields"]["due_delivery"] == "2026-12-25T12:00:00+08:00"
    assert "due_review" not in draft["fields"]
    upd = teacher.post(f"/api/v1/r5/proposals/{draft['id']}/confirm", json={"request_id": "confirm-reschedule-1"}, headers=CSRF)
    assert upd.status_code == 200, upd.text
    after = teacher.get("/api/v1/r5/projects/ink-frame").json()
    assert after["deliverables"][0]["due_delivery"] == "2026-12-25T12:00:00+08:00"
    assert after["deliverables"][0]["due_review"] == review_before
    assert after["content"]["overview"]["revision"] == overview_rev
    assert after["content"]["brief"]["revision"] == brief_rev
    assert after["content"]["brief"]["needs_review"] is True
    assert after["deliverables"][0]["id"] == before["deliverables"][0]["id"]
    assert after["project"]["name"] == before["project"]["name"]
    assert any(c["field"] == "due_delivery" for c in after["changes"])
    replay2 = teacher.post(f"/api/v1/r5/proposals/{draft['id']}/confirm", json={"request_id": "confirm-reschedule-1"}, headers=CSRF)
    assert replay2.status_code == 200
    after_replay = teacher.get("/api/v1/r5/projects/ink-frame").json()
    assert after_replay["deliverables"][0]["due_delivery"] == "2026-12-25T12:00:00+08:00"
    # Panel reschedule endpoint records the same traceable change.
    direct = teacher.post("/api/v1/r5/projects/ink-frame/reschedule", json={
        "due_review": "2026-12-24T17:00:00+08:00", "source": "用户当面改期", "request_id": "direct-reschedule-1",
    }, headers=CSRF)
    assert direct.status_code == 200, direct.text
    assert direct.json()["project"]["deliverables"][0]["due_review"] == "2026-12-24T17:00:00+08:00"
    assert direct.json()["project"]["deliverables"][0]["due_delivery"] == "2026-12-25T12:00:00+08:00"
    # Teacher cannot edit ink-frame? teacher is owner member -> allowed. Outsider agent cannot.
    assert raw.post("/api/v1/r5/projects/ink-frame/reschedule", json={"due_delivery": "2026-12-26T12:00:00+08:00"}, headers=outsider).status_code == 403

    # External Agent handles a project-scoped reschedule request, but the human still confirms it.
    req3 = teacher.post("/api/v1/r5/requests", json={
        "kind": "project_command", "project_slug": "ink-frame", "message": "改到 27 日 18 点交",
    }, headers=CSRF)
    assert req3.status_code == 200, req3.text
    req3_id = req3.json()["request"]["id"]
    assert raw.post(f"/api/v1/r5/requests/{req3_id}/claim", headers=agent).status_code == 200
    agent_proposal = raw.post(f"/api/v1/r5/requests/{req3_id}/proposal", json={
        "kind": "update_project", "project_slug": "ink-frame",
        "fields": {"due_delivery": "2026-12-27T18:00:00+08:00"},
        "sources": [{"type": "message", "excerpt": "改到 27 日 18 点交"}],
    }, headers=agent)
    assert agent_proposal.status_code == 200, agent_proposal.text
    agent_pid = agent_proposal.json()["proposal"]["id"]
    assert raw.post(f"/api/v1/r5/proposals/{agent_pid}/confirm", json={"request_id": "agent-resched-confirm"}, headers=agent).status_code == 403
    confirmed3 = teacher.post(f"/api/v1/r5/proposals/{agent_pid}/confirm", json={"request_id": "confirm-agent-reschedule"}, headers=CSRF)
    assert confirmed3.status_code == 200, confirmed3.text
    assert teacher.get("/api/v1/r5/projects/ink-frame").json()["deliverables"][0]["due_delivery"] == "2026-12-27T18:00:00+08:00"


def test_r5_evidence_upload_versions_and_acceptance_isolation(tmp_path):
    app = _app(tmp_path, with_auth=True)
    teacher = _login(app, TOKENS["teacher"])
    student_a = _login(app, TOKENS["student_a"])
    doc_before = teacher.get("/api/v1/r5/projects/ink-frame").json()
    old_actual = next(e for e in doc_before["evidence"] if e["kind"] == "actual")
    # Accept old R1 first; a replacement R2 must not inherit that acceptance.
    accepted = teacher.post(f"/api/v1/r5/evidence/{old_actual['id']}/acceptance", json={"decision": "accepted", "note": "R1 通过"}, headers=CSRF)
    assert accepted.status_code == 200

    encoded = base64.b64encode(_tiny_png()).decode()
    uploaded = teacher.post("/api/v1/r5/projects/ink-frame/evidence", json={
        "filename": "r2.png", "mime": "image/png", "data_base64": encoded,
        "label": "样机 R2", "kind": "actual", "version": "2", "caption": "12/24 · 新样机",
        "request_id": "upload-r2",
    }, headers=CSRF)
    assert uploaded.status_code == 200, uploaded.text
    r2 = uploaded.json()["evidence"]
    assert r2["label"] == "样机 R2" and r2["acceptance"] == ""
    assert r2["image_url"].startswith("/api/v1/r5/media/")
    media = teacher.get(r2["image_url"])
    assert media.status_code == 200 and media.headers["content-type"] == "image/png"
    project = teacher.get("/api/v1/r5/projects/ink-frame").json()
    labels = [e["label"] for e in project["evidence"]]
    assert "样机 R2" in labels and "样机 R1" in labels
    r1_after = next(e for e in project["evidence"] if e["id"] == old_actual["id"])
    assert r1_after["acceptance"] == "accepted"
    # Replay does not create another version.
    replay = teacher.post("/api/v1/r5/projects/ink-frame/evidence", json={
        "filename": "r2.png", "mime": "image/png", "data_base64": encoded,
        "label": "样机 R2", "kind": "actual", "version": "2", "request_id": "upload-r2",
    }, headers=CSRF)
    assert replay.status_code == 200 and replay.json()["evidence"]["id"] == r2["id"]
    count_after = len(teacher.get("/api/v1/r5/projects/ink-frame").json()["evidence"])
    assert count_after == len(doc_before["evidence"]) + 1

    # Editor can upload but cannot accept; invalid uploads leave existing versions untouched.
    png_b64 = base64.b64encode(_tiny_png(80, 60)).decode()
    editor_upload = student_a.post("/api/v1/r5/projects/ink-frame/evidence", json={
        "mime": "image/png", "data_base64": png_b64, "label": "学生提交", "kind": "actual",
    }, headers=CSRF)
    assert editor_upload.status_code == 200
    assert student_a.post(f"/api/v1/r5/evidence/{r2['id']}/acceptance", json={"decision": "accepted", "note": ""}, headers=CSRF).status_code == 403
    for bad in (
        {"mime": "text/plain", "data_base64": base64.b64encode(b"hello").decode(), "label": "坏文件"},
        {"mime": "image/svg+xml", "data_base64": base64.b64encode(b'<svg viewBox="0 0 100 100"><script>alert(1)</script></svg>').decode(), "label": "脚本 SVG"},
        {"mime": "image/png", "data_base64": base64.b64encode(b"not-a-png").decode(), "label": "假 PNG"},
        {"mime": "image/png", "data_base64": base64.b64encode(_tiny_png(8, 8)).decode(), "label": "过小图片"},
    ):
        res = teacher.post("/api/v1/r5/projects/ink-frame/evidence", json=bad, headers=CSRF)
        assert res.status_code == 422, (bad["label"], res.text)
    assert len(teacher.get("/api/v1/r5/projects/ink-frame").json()["evidence"]) == count_after + 1


def test_r5_version_responses_and_stale_review_conflict(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        returned = client.post("/api/v1/r5/documents/IF-07/review", json={"action": "return", "note": "请逐条回应批注"}, headers=CSRF)
        assert returned.status_code == 200
        doc = returned.json()["document"]
        anns = doc["annotations"]
        responses = [
            {"annotation_id": a["id"], "status": "accepted", "note": "已回应"} for a in anns if a["version"] == 2
        ]
        assert len(responses) == 2
        blocks = [{"id": b["id"], "kind": b["kind"], "text": b["text"] + ("（已修订）" if b["id"] == "p6" else "")} for b in doc["version_blocks"]["2"]]
        created = client.post("/api/v1/r5/documents/IF-07/versions", json={
            "base_version": 2, "blocks": blocks, "summary": "逐条回应并补充实拍约束",
            "responses": responses, "request_id": "v3-responses",
        }, headers=CSRF)
        assert created.status_code == 200, created.text
        v3 = created.json()["document"]
        assert v3["doc"]["version"] == 3
        v3_summary = next(v for v in v3["versions"] if v["version"] == 3)
        assert len(v3_summary["responses"]) == 2
        assert v3_summary["responses"][0]["status"] == "accepted"
        # Old version annotations and wording stay intact.
        old = client.get("/api/v1/r5/documents/IF-07?version=2").json()
        assert len(old["annotations"]) == 2
        assert "已修订" not in next(b for b in old["blocks"] if b["id"] == "p6")["text"]
        # Stale review submission for the old version conflicts instead of silently overwriting.
        stale = client.post("/api/v1/r5/documents/IF-07/review", json={
            "action": "approve", "note": "旧稿结论", "expected_version": 2,
        }, headers=CSRF)
        assert stale.status_code == 409
        fresh = client.post("/api/v1/r5/documents/IF-07/review", json={
            "action": "approve", "note": "新稿方向同意", "expected_version": 3,
        }, headers=CSRF)
        assert fresh.status_code == 200


def test_r5_member_role_validation_and_api_permissions(tmp_path):
    app = _app(tmp_path, with_auth=True)
    teacher = _login(app, TOKENS["teacher"])
    student_a = _login(app, TOKENS["student_a"])
    assert student_a.post("/api/v1/r5/projects/ink-frame/members", json={
        "principal_id": "human:student-b", "role": "viewer",
    }, headers=CSRF).status_code == 403
    bad_role = teacher.post("/api/v1/r5/projects/ink-frame/members", json={
        "principal_id": "human:student-b", "role": "superuser",
    }, headers=CSRF)
    assert bad_role.status_code == 422
    read_token = _bearer(TOKENS["read"])
    assert TestClient(app).post("/api/v1/r5/documents/IF-07/annotations", json={
        "paragraph_id": "p7", "quote": "请用同一组风景照、合影和名片，在两种屏幕上分别验证。", "comment": "只读令牌",
    }, headers=read_token).status_code == 403

