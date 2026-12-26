"""Account preferences, legacy project data and minute-level scheduling."""
import json

import pytest
from fastapi.testclient import TestClient

from examples.r6.r6_workspace import TOKENS, build_r6_workspace
from loomind_bench.web.server import create_app


@pytest.fixture
def projects(tmp_path):
    config, db, *_ = build_r6_workspace(tmp_path, with_auth=True)
    with TestClient(create_app(config, db=db), headers={"X-Loomind-CSRF":"1"}) as client:
        yield db, client


def login(client, key="workspace"):
    client.cookies.clear()
    assert client.post("/api/v1/login", json={"token": TOKENS[key]}).status_code == 200


path = "/api/v1/r5/projects/ink-frame"
prefs = "/api/v1/r5/project-preferences"


def test_project_preferences_are_personal_and_independent(projects):
    db, client = projects
    login(client)
    for field in ("tracking", "flagged"):
        assert client.put(prefs, json=dict(field=field, value=True, slug="ink-frame")).is_success
    assert client.put(prefs, json=dict(field="layout", value="list")).json()["layout"] == "list"
    assert not client.put(prefs, json=dict(field="tracking", value="yes", slug="ink-frame")).is_success
    assert not client.put(prefs, json=dict(field="flagged", value=True, slug="no-such-project")).is_success
    assert not client.put(prefs, json=dict(field="layout", value="no-such-layout")).is_success
    login(client, "owner")
    assert client.get(path).json()["preferences"] == {}
    login(client, "viewer")
    assert client.put(prefs, json=dict(field="layout", value="gallery")).status_code == 403
    login(client)
    payload = client.get(path).json()
    assert payload["preferences"]["tracking"] and payload["preferences"]["flagged"]
    assert not payload["active_claim"]
    assert client.put(prefs, json=dict(field="tracking", value=False, slug="ink-frame")).json()["flagged"]


def test_projects_hierarchy_and_deadline(projects):
    db, client = projects
    login(client)
    blocks = {"board":{"body":"layout"}, "plan":{"items":[{"title":"display"}]}, "firmware":"code"}
    with db._connect() as conn:
        child = conn.execute("select slug from projects where slug!='ink-frame' limit 1").fetchone()["slug"]
        conn.execute("update projects set parent='ink-frame' where slug=?", (child,))
        conn.execute("update projects set blocks_json=? where slug='ink-frame'",(json.dumps(blocks),))
    payload = client.get(path).json()
    data = client.get("/api/v1/pages/projects").json()["data"]
    assert child in [row["slug"] for row in data["children"]]
    assert child not in [row["slug"] for row in data["main"] + data["others"]]
    assert child in [row["slug"] for row in payload["children"]]
    assert client.get("/api/v1/r5/projects/"+child).json()["parent"]["slug"] == "ink-frame"
    assert payload["blocks"][0]["markdown"] == "layout"
    assert payload["blocks"][1]["items"][0]["label"] == "display"
    assert payload["blocks"][2]["markdown"] == "code"
    due = "2028-03-02T15:32+08:00"
    assert not client.post(path+"/reschedule", json={"due_delivery":due.replace("15:", "28:")}).is_success
    assert client.post(path+"/reschedule", json={"due_delivery":due}).is_success
    payload = client.get(path).json()
    assert payload["deliverables"][0]["due_delivery"] == due
    assert payload["project"]["deadline"] == due[:10]


def test_adhoc_deadline_preserves_incomplete_tasks_and_cleanup(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path)
    slug = "ink-frame"
    for task in ("TEMP1", "TEMP2"):
        assert svc.claim_task(slug, task, owner, instance_id="tmp", read_only=True)["ok"]
        assert svc.release_task(slug, task, owner, instance_id="tmp")["ok"]

    def patch(op, revision):
        return svc.patch_workflow(slug, "adhoc", [op], owner, expected_revision=revision, auto_approve=True)

    before = svc.get_workflow(slug, "adhoc", owner)["graph"]["tasks"]
    due = "2028-03-08T10:50+08:00"
    change = dict(op="update_task", id="TEMP1")
    assert not patch(dict(change, set=dict(due=due, title="changed")), 1)["ok"]
    assert patch(dict(change, set=dict(due=due)), 1)["ok"]
    after = svc.get_workflow(slug, "adhoc", owner)["graph"]["tasks"]
    assert after == [dict(item, due=due) if item["id"]=="TEMP1" else item for item in before]
    assert patch(dict(op="remove_task", id="TEMP1", expected_status="open"), 2)["ok"]
    assert svc.get_workflow(slug, "adhoc", owner)["graph"]["tasks"] == [before[1]]
