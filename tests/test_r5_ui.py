"""R5 UI data contract and interaction tests (example workspace + legacy fallback)."""
from __future__ import annotations

import json
import sqlite3

from fastapi.testclient import TestClient

from examples.r5.r5_workspace import build_workspace
from loomind_bench.config import load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.r5_store import R5Store, _add_days, _today_str
from loomind_bench.web.server import create_app


def _example_client(tmp_path):
    cfg = build_workspace(tmp_path / "r5-example", port=0)
    app = create_app(config=cfg)
    return TestClient(app), cfg


def test_r5_pages_expose_structured_example_data(tmp_path):
    client, _cfg = _example_client(tmp_path)
    with client:
        home = client.get("/api/v1/r5/home").json()
        assert home["featured"]["slug"] == "ink-frame"
        assert home["featured"]["badge"] == "第 2 稿待审阅 · 2 条批注"
        assert home["featured"]["owner"] == "林溪"
        assert home["featured"]["doc"]["id"] == "IF-07"
        assert home["timeline"]["start_date"] == _add_days(_today_str(), -1)
        assert home["timeline"]["end_date"] == _add_days(_today_str(), 6)
        assert isinstance(home["requests"], list)

        project = client.get("/api/v1/r5/projects/ink-frame").json()
        assert project["content"]["owner"] == "林溪"
        assert project["content"]["overview"]["legacy"] is False
        assert project["content"]["brief"]["legacy"] is False
        assert project["content"]["weekly"]["period_start"] == "2026-12-21"
        assert [e["label"] for e in project["evidence"]] == ["设计 V1", "目标 V3", "样机 R1"]
        assert all(e["image_url"].startswith("/api/v1/r5/media/") for e in project["evidence"])
        assert project["documents"][0]["id"] == "IF-07"
        assert project["documents"][0]["annotation_count"] == 2
        assert project["documents"][0]["word_count"] == 607
        assert project["can_write"] is True

        doc = client.get("/api/v1/r5/documents/IF-07").json()
        assert doc["doc"]["version"] == 2
        assert doc["doc"]["review_due"] == "2026-12-23T17:00:00+08:00"
        assert [b["number"] for b in doc["blocks"] if b["kind"] == "paragraph"] == [1, 2, 3, 4, 5, 6, 7]
        assert set(doc["version_blocks"]) == {"1", "2"}
        assert len(doc["annotations"]) == 2
        assert doc["review"]["status"] == "pending"
        assert doc["versions"][0]["return_reason"] == ""

        media = client.get("/api/v1/r5/media/target-v3.svg")
        assert media.status_code == 200
        assert media.headers["content-type"].startswith("image/svg+xml")
        assert client.get("/api/v1/r5/media/../site.json").status_code == 404


def test_r5_annotation_review_and_version_flow(tmp_path):
    client, cfg = _example_client(tmp_path)
    with client:
        bad = client.post("/api/v1/r5/documents/IF-07/annotations", json={
            "paragraph_id": "p4", "quote": "屏幕", "comment": "无法唯一定位",
        })
        assert bad.status_code == 422

        saved = client.post("/api/v1/r5/documents/IF-07/annotations", json={
            "paragraph_id": "p7",
            "quote": "请用同一组风景照、合影和名片，在两种屏幕上分别验证。",
            "comment": "补一张极窄竖图，记录左右留白宽度。",
            "intent": "request_change",
            "request_id": "r5-test-ann-1",
        })
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert len(body["document"]["annotations"]) == 3
        ann = body["annotation"]
        assert ann["start_offset"] == 0 and ann["end_offset"] == len(ann["quote"])
        # Request replay does not create a second annotation.
        replay = client.post("/api/v1/r5/documents/IF-07/annotations", json={
            "paragraph_id": "p7",
            "quote": "请用同一组风景照、合影和名片，在两种屏幕上分别验证。",
            "comment": "补一张极窄竖图，记录左右留白宽度。",
            "intent": "request_change",
            "request_id": "r5-test-ann-1",
        })
        assert replay.status_code == 200
        assert len(replay.json()["document"]["annotations"]) == 3

        no_note = client.post("/api/v1/r5/documents/IF-07/review", json={"action": "return", "note": ""})
        assert no_note.status_code == 422
        returned = client.post("/api/v1/r5/documents/IF-07/review", json={
            "action": "return", "note": "请补实拍后提交新稿。", "request_id": "r5-test-return",
        })
        assert returned.status_code == 200, returned.text
        returned_doc = returned.json()["document"]
        assert returned_doc["review"]["status"] == "returned"
        assert returned_doc["versions"][1]["return_reason"] == "请补实拍后提交新稿。"

        blocks = [{
            "id": b["id"], "kind": b["kind"],
            "text": b["text"] + ("（已补实拍约束）" if b["id"] == "p6" else ""),
        } for b in returned_doc["version_blocks"]["2"]]
        created = client.post("/api/v1/r5/documents/IF-07/versions", json={
            "base_version": 2, "blocks": blocks, "summary": "补齐实拍约束",
            "request_id": "r5-test-v3",
        })
        assert created.status_code == 200, created.text
        v3 = created.json()["document"]
        assert v3["doc"]["version"] == 3
        assert v3["review"]["status"] == "pending"
        assert v3["versions"][1]["annotation_count"] == 3 or v3["versions"][1]["annotation_count"] == 2
        assert "第 2 稿" in [v["label"] for v in v3["versions"]]
        # Old version keeps its original text, annotations and return reason.
        old = client.get("/api/v1/r5/documents/IF-07?version=2").json()
        p6 = next(b for b in old["blocks"] if b["id"] == "p6")
        assert "已补实拍约束" not in p6["text"]
        assert len(old["annotations"]) == 3
        assert old["versions"][1]["return_reason"] == "请补实拍后提交新稿。"

        approved = client.post("/api/v1/r5/documents/IF-07/review", json={
            "action": "approve", "note": "方向同意，待实拍验收。", "request_id": "r5-test-approve",
        })
        assert approved.status_code == 200
        assert approved.json()["document"]["review"]["status"] == "approved"
        project = client.get("/api/v1/r5/projects/ink-frame").json()
        actual = next(e for e in project["evidence"] if e["kind"] == "actual")
        assert actual["acceptance"] == ""  # direction approval never approves evidence

        accepted = client.post(f"/api/v1/r5/evidence/{actual['id']}/acceptance", json={
            "decision": "accepted", "note": "两种屏幕实拍通过。",
        })
        assert accepted.status_code == 200
        assert accepted.json()["evidence"]["acceptance"] == "accepted"

        unsupported = client.post("/api/v1/r5/documents/IF-07/versions", json={
            "base_version": 2, "blocks": blocks, "request_id": "r5-test-stale",
        })
        assert unsupported.status_code == 409


def test_r5_requests_are_durable_until_withdrawn(tmp_path):
    client, _cfg = _example_client(tmp_path)
    with client:
        created = client.post("/api/v1/r5/requests", json={
            "kind": "create_panel", "message": "按截止日列出本周要交的成果",
        })
        assert created.status_code == 200
        req = created.json()["request"]
        assert req["status"] == "pending"
        home = client.get("/api/v1/r5/home").json()
        assert any(r["id"] == req["id"] for r in home["requests"])
        withdrawn = client.delete(f"/api/v1/r5/requests/{req['id']}")
        assert withdrawn.status_code == 200
        assert withdrawn.json()["request"]["status"] == "withdrawn"
        assert not any(r["id"] == req["id"] for r in client.get("/api/v1/r5/home").json()["requests"])


def test_r5_legacy_project_falls_back_and_labels_old_brief(tmp_path):
    site = {"site_title": "Old", "owner": "tester", "db_path": str(tmp_path / "old.sqlite"),
            "host": "127.0.0.1", "port": 8199, "base_url": "http://127.0.0.1:8199",
            "modules": {}, "auth": {"enabled": False}}
    (tmp_path / "site.json").write_text(json.dumps(site), encoding="utf-8")
    cfg = load_config(str(tmp_path / "site.json"))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "INSERT INTO projects (slug,name,status,what,goal,brief,doing,next,deadline,updated_at,revision) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,1)",
            ("old-proj", "旧项目", "进行", "旧简介同时包含背景和进展", "长期目标与范围",
             "旧简介同时包含背景和进展", "正在整理旧简介", "拆分概述与简报", "2026-12-31",
             "2026-12-22T10:00:00+08:00"),
        )
    r5 = R5Store(db, tmp_path)
    project = r5.project_payload("old-proj")
    assert project["content"]["overview"]["legacy"] is True
    assert project["content"]["brief"]["legacy"] is True
    assert project["content"]["weekly"] is None
    assert project["evidence"] == []
    assert project["documents"] == []
    assert project["deliverables"][0]["inferred"] is True
    home = r5.home_payload()
    assert home["featured"]["slug"] == "old-proj"
    assert home["featured"]["brief_legacy"] is True


def test_r5_warm_theme_is_default(tmp_path):
    from loomind_bench.page_system.theme_store import builtins, read_appearance, validate_package

    names = [p["id"] for p in builtins()]
    assert names[0] == "warm"
    appearance = read_appearance(tmp_path / "theme.json")
    assert appearance["active"] == "warm"
    validate_package(appearance["packages"][0])
