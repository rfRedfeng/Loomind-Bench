"""Synthetic records only. Authorization, pinning, recovery and MCP/HTTP parity."""
import base64
import json
from contextlib import contextmanager
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from examples.r6.r6_workspace import TOKENS, build_r6_workspace
from loomind_bench.core.identity import Principal, principal_for_token
from loomind_bench.core.operations import OperationService
from loomind_bench.core.r8_covers import attach_covers, cover_media
from loomind_bench.web.server import create_app


TEMPLATE = {"type": "template", "template": "eink-display", "color": "amber"}
ASSET = {"type": "asset", "asset_id": "art-01", "version": "1"}
P = "ink-frame"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.delenv("R8_DISABLE_COVERS", raising=False)
    cfg, db, r5, r6, owner = build_r6_workspace(tmp_path, with_auth=True)
    return OperationService(db), owner, r5, r6


def _png(color="red", size=(960, 480)):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def _encode(raw):
    return base64.b64encode(raw).decode()


def _ev(r5, owner, slug=P, kind="actual"):
    return r5.upload_evidence(slug, {
        "mime": "image/png", "data_base64": _encode(_png()), "label": "限权样机",
        "kind": kind, "version": "v1.0", "status": "已验收",
    }, owner)


def _update(cover, rev=1, key="update", slug=P, **fields):
    return dict(operation="update", slug=slug, expected_revision=rev, request_id=key,
                data={"cover": cover, **fields})


def _read(ops, user, slug=P, resource="projects"):
    return ops.execute(resource, dict(operation="read", id=slug, data={"view": "cover"}), user)["data"]


def test_template_discovery_create_noop_replay_and_rollback(lab, monkeypatch):
    ops, user, _, _ = lab
    for rid in ("ideas", "projects"):
        spec = ops.execute(rid, dict(operation="describe"), user)["resource"]
        assert "cover" in spec["recordSchema"]["properties"]
        assert "cover" in spec["operationSchemas"]["update"]["fields"]
        assert len(spec["cover"]["catalog"]["templates"]) == 8
        cached = ops.execute(rid, dict(operation="describe", data={"cover_catalog_version": "1"}), user)
        assert "catalog" not in cached["resource"]["cover"]
    create = dict(operation="create", request_id="new", data={
        "title": "图像边缘", "body": "正文不随紧凑读回返回", "cover": {"type": "template", "template": "eink-display"},
    })
    result = ops.execute("ideas", create, user)
    slug = result["id"]
    assert result["revision"] == 1 and result["data"]["cover"] == {**TEMPLATE, "version": "1"}
    assert ops.execute("ideas", create, user)["duplicate"]
    assert ops.execute("ideas", {**create, "data": {"title": "另一个"}}, user)["reason"] == "request_id_conflict"
    assert set(_read(ops, user, slug, "ideas")) == {"slug", "revision", "cover"}
    change = dict(operation="update", id=slug, expected_revision=1, request_id="same", data={"cover": TEMPLATE})
    assert not ops.execute("ideas", change, user)["changed"]
    monkeypatch.setenv("R8_DISABLE_COVERS", "1")
    assert "cover" not in ops.execute("ideas", dict(operation="describe"), user)["resource"]
    assert not ops.execute("ideas", {**change, "request_id": "stop"}, user)["ok"]
    edit = {**change, "request_id": "only-text", "data": {"body": "修改后的正文"}}
    updated = ops.execute("ideas", edit, user)
    assert updated["revision"] == 2 and "cover" not in updated["data"]
    monkeypatch.delenv("R8_DISABLE_COVERS")
    assert _read(ops, user, slug, "ideas")["cover"] == result["data"]["cover"]
    clear = {**change, "request_id": "clear", "data": {"cover": None}}
    assert ops.execute("ideas", clear, user)["reason"] == "revision_conflict"
    cleared = ops.execute("ideas", {**clear, "expected_revision": 2}, user)
    assert cleared["revision"] == 3 and cleared["data"]["cover"] is None
    assert cleared["data"]["body"] == "修改后的正文"
    assert ops.execute("ideas", create, user)["data"]["cover"] is None


def test_atomic_validation_and_claims(lab):
    ops, user, _, _ = lab
    actor = principal_for_token(TOKENS["agent_a"], ops.db.config)
    assert ops.execute("projects", _update(TEMPLATE), actor)["reason"] == "claim_required"
    assert ops.execute("claims", dict(operation="claim", slug=P, expected_revision=0, request_id="claim"), actor)["ok"]
    for bad in [False, "book", [], {"type": "url", "url": "//invalid"}, {**TEMPLATE, "tree": {}},
                {**TEMPLATE, "color": "url(a)"}, {**ASSET, "asset_id": "../x"}, {**ASSET, "version": 1},
                {**TEMPLATE, "template": "other"}, {"type": "evidence", "evidence_id": "missing"}]:
        assert not ops.execute("projects", _update(bad, name="不应写入"), actor)["ok"]
        res = ops.execute("ideas", dict(operation="create", request_id="fail",
                                        data={"title": "不应写入", "cover": bad}), user)
        assert not res["ok"]
    assert not ops.db.list_ideas() and ops.db.get_project(P)["name"] == "InkFrame"
    assert ops.execute("projects", _update(TEMPLATE), user)["reason"] == "held_by_other"
    saved = ops.execute("projects", _update(TEMPLATE), actor)
    assert saved["revision"] == 2 and saved["changed"]
    assert ops.execute("projects", _update(TEMPLATE, 2, "noop"), actor)["changed"] is False
    assert ops.execute("projects", _update(None, 1, "stale"), actor)["reason"] == "revision_conflict"
    assert _read(ops, user)["cover"] == saved["data"]["cover"]


def test_proposal_creation_requires_confirmation_and_only_accepts_templates(lab):
    ops, owner, r5, _ = lab
    actor = principal_for_token(TOKENS["agent_a"], ops.db.config)
    with pytest.raises(ValueError):
        r5.create_proposal({"fields": {"name": "测试", "cover": ASSET}}, actor)
    proposal = r5.create_proposal({"fields": {"name": "封面演示", "cover": TEMPLATE}}, actor)
    with pytest.raises(PermissionError):
        r5.confirm_proposal(proposal["id"], actor)
    with pytest.raises(ValueError):
        r5.confirm_proposal(proposal["id"], owner, fields={"cover": ASSET})
    assert all(p["name"] != "封面演示" for p in ops.db.list_projects())
    accepted = r5.confirm_proposal(proposal["id"], owner, request_id="confirm")
    assert r5.confirm_proposal(proposal["id"], owner, request_id="confirm") == accepted
    result = accepted["result"]
    assert result["revision"] == 1
    assert _read(ops, owner, result["project_slug"])["cover"] == {**TEMPLATE, "version": "1"}


def test_evidence_pin_acceptance_and_cross_project_rejection(lab):
    ops, owner, r5, _ = lab
    ev = _ev(r5, owner)
    ref = {"type": "evidence", "evidence_id": ev["id"]}
    assert _read(ops, owner)["cover"] is None
    assert not ops.execute("projects", _update(ref, slug="secret-lab"), owner)["ok"]
    assert not ops.execute("ideas", dict(operation="create", request_id="new",
                                          data={"title": "无项目", "cover": ref}), owner)["ok"]
    request = _update(ref)
    desc = ops.execute("projects", request, owner)["data"]["cover"]
    assert desc["kind"] == "actual" and desc["status"] == "待复核" and desc["acceptance"] == ""
    assert ev["id"] in desc["source_url"] and ev["image_path"] not in str(desc)
    target = _ev(r5, owner, kind="target")
    assert _read(ops, owner)["cover"] == desc
    r5.accept_evidence(ev["id"], "accepted", "通过", "owner")
    assert _read(ops, owner)["cover"]["status"] == "已验收"
    assert _read(ops, owner)["revision"] == 2
    assert "cover" not in ops.db.get_project(P)
    with ops.db._connect() as conn:
        receipt = conn.execute("SELECT result_json FROM operation_receipts WHERE request_id='update'").fetchone()[0]
        assert ev["id"] not in receipt and "限权样机" not in receipt
    (r5.media_dir / ev["image_path"]).write_bytes(_png("blue"))
    assert _read(ops, owner)["cover"] is None
    assert ops.execute("projects", request, owner)["data"]["cover"] is None
    replacement = {**ref, "evidence_id": target["id"]}
    changed = ops.execute("projects", _update(replacement, 2, "change"), owner)
    assert changed["data"]["cover"]["kind"] == "target"
    assert ops.execute("projects", _update(None, 3, "clear"), owner)["data"]["cover"] is None
    assert (r5.media_dir / target["image_path"]).exists()


def test_asset_verified_version_digest_and_revocation(lab):
    ops, owner, r5, r6 = lab
    def register(version, raw):
        return r6.register_artifact(P, owner, label="illustration", kind="file", version=version,
                                    artifact_id="art-01", content_base64=_encode(raw), mime="image/png")
    art = register("1", _png())
    assert art["ok"]
    assert not ops.execute("projects", _update({**ASSET, "version": "2"}), owner)["ok"]
    saved = ops.execute("projects", _update(ASSET), owner)
    assert saved["data"]["cover"]["status"] == "已登记"
    assert not r5.evidence(P)
    assert register("2", _png("blue"))["ok"]
    assert _read(ops, owner)["cover"] is None
    version2 = {**ASSET, "version": "2"}
    assert ops.execute("projects", _update(version2, 2, "replace"), owner)["ok"]
    assert r6.revoke_artifact(P, "art-01", owner)["ok"]
    assert _read(ops, owner)["cover"] is None
    assert not ops.execute("projects", _update(version2, 3, "retry"), owner)["ok"]


def test_alias_ownership_no_metadata_or_bytes_on_permission_loss(lab):
    ops, owner, r5, r6 = lab
    ev = _ev(r5, owner, "secret-lab")
    def alias(slug, key):
        return r6.register_artifact(slug, owner, label="alias", kind="r5_media", version="1",
                                    artifact_id=key, ref_uri=ev["image_url"])
    assert alias(P, "wrong")["ok"]
    assert not ops.execute("projects", _update({**ASSET, "asset_id": "wrong"}), owner)["ok"]
    assert alias("secret-lab", "art-01")["ok"]
    viewer = Principal("human:guest", "human", frozenset({"read", "write"}), frozenset({"*"}), "cookie")
    r5.save_member("secret-lab", {"principal_id": viewer.principal_id, "role": "viewer"})
    request = dict(operation="create", request_id="new", data={
        "title": "关联想法", "cover": ASSET, "project_slug": "secret-lab",
    })
    result = ops.execute("ideas", request, viewer)
    slug = result["id"]
    cover = result["data"]["cover"]
    assert cover["kind"] == "actual"
    key = cover["thumbnail_url"].split("/")[-2]
    assert cover_media(ops.db, viewer, "ideas", slug, key, "image")[0] == _png()
    r5.remove_member("secret-lab", viewer.principal_id)
    replay = ops.execute("ideas", request, viewer)
    assert replay["duplicate"] and replay["data"]["cover"] is None
    assert "限权样机" not in str(ops.execute("ideas", {"operation": "read"}, viewer))
    assert not cover_media(ops.db, viewer, "ideas", slug, key, "thumbnail")
    assert _read(ops, owner, slug, "ideas")["cover"] == cover
    relink = dict(operation="update", id=slug, expected_revision=1, request_id="relink", data={"project_slug": P})
    assert ops.execute("ideas", relink, owner)["data"]["cover"] is None
    assert not cover_media(ops.db, owner, "ideas", slug, key, "image")


def test_invalid_rasters_and_unsafe_references(lab):
    ops, owner, _, r6 = lab
    for i, (raw, mime) in enumerate([
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml"),
        (_png(), "image/jpeg"), (_png()[:48], "image/png"),
        (_png(size=(8193, 32)), "image/png"), (_png(size=(1, 1)), "image/png"),
    ]):
        key = f"art-{i}"
        assert r6.register_artifact(P, owner, label="图", kind="file", version="1",
                                    artifact_id=key, content_base64=_encode(raw), mime=mime)["ok"]
        result = ops.execute("projects", _update({**ASSET, "asset_id": key}), owner)
        assert result["reason"] == "cover_unavailable", result
    assert _read(ops, owner)["revision"] == 1


def test_batch_hides_unknown_or_unprivileged_sources(lab, monkeypatch):
    ops, owner, r5, _ = lab
    ev = _ev(r5, owner)
    for i in range(20):
        data = {"title": f"阅读{i}", "project_slug": P, "cover": {"type": "evidence", "evidence_id": ev["id"]}}
        assert ops.execute("ideas", dict(operation="create", request_id=f"new-{i}", data=data), owner)["ok"]
    records = ops.db.list_ideas()
    assert len(records) == 20 and all("cover" not in r for r in records)
    limited = Principal("agent:ideas", "agent", frozenset({"read"}), frozenset({"ideas"}), "bearer")
    attach_covers(ops.db, limited, "ideas", records)
    assert all(r["cover"] is None for r in records)
    statements = []
    connect = ops.db._connect

    @contextmanager
    def tracked():
        with connect() as conn:
            conn.set_trace_callback(statements.append)
            yield conn
    from loomind_bench.core import r8_covers
    resolutions = []
    resolve = r8_covers._resolve

    def counted(*args):
        resolutions.append(1)
        return resolve(*args)

    monkeypatch.setattr(r8_covers, "_resolve", counted)
    monkeypatch.setattr(ops.db, "_connect", tracked)
    attach_covers(ops.db, owner, "ideas", records)
    assert all(r["cover"]["label"] == "限权样机" for r in records)
    assert len(statements) < 10 and len(resolutions) == 1


def test_mcp_bearer_and_http_reauthorize_every_image(lab, monkeypatch):
    ops, owner, _, r6 = lab
    app = create_app(ops.db.config, db=ops.db)
    proto = app.state.mcp_info.get("latest_protocol_version", "2025-06-18")
    with TestClient(app) as client:
        def headers(agent):
            return {"Authorization": "Bearer " + TOKENS[agent]}

        def call(agent, args, tool="loomind_data"):
            args = {"resource_id": "ideas", **args} if tool == "loomind_data" else args
            response = client.post("/mcp", headers={
                **headers(agent), "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": proto, "Mcp-Method": "tools/call", "Mcp-Name": tool,
            }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": tool, "arguments": args,
                "_meta": {"io.modelcontextprotocol/protocolVersion": proto,
                          "io.modelcontextprotocol/clientCapabilities": {}},
            }})
            assert response.status_code == 200, response.text
            result = response.json()["result"]
            assert not result.get("isError"), result
            print("R8 MCP JSON bytes", tool, args.get("operation", args.get("action")), len(response.request.content), len(response.content))
            output = result.get("structuredContent") or json.loads(result["content"][0]["text"])
            return output.get("result", output)

        upload = client.post(f"/api/v1/r5/projects/{P}/evidence", headers=headers("agent_a"), json={
            "label": "实拍图", "mime": "image/png", "data_base64": _encode(_png()), "kind": "actual", "version": "1",
        })
        assert upload.status_code == 200
        print("R8 R5 JSON bytes", len(upload.request.content), len(upload.content))
        ev = upload.json()["evidence"]
        create = dict(operation="create", request_id="mcp-idea", data={
            "title": "双客户端", "project_slug": P, "cover": {"type": "evidence", "evidence_id": ev["id"]},
        })
        first = call("agent_a", create)
        assert first["ok"] and call("agent_a", create)["duplicate"]
        replay = client.post("/api/v1/data/ideas/operations", headers=headers("agent_a"), json=create)
        assert replay.json()["duplicate"] and replay.json()["id"] == first["id"]
        slug = first["id"]
        read = dict(operation="read", id=slug, data={"view": "cover"})
        second = call("agent_b", read)
        cover = second["data"]["cover"]
        assert first["data"]["cover"] == cover
        assert client.get(cover["url"]).status_code == 401
        assert client.get(cover["thumbnail_url"], headers=headers("agent_restricted")).status_code == 404
        image = client.get(cover["url"], headers=headers("agent_b"))
        assert image.status_code == 200 and image.content == _png()
        thumbnail = client.get(cover["thumbnail_url"], headers=headers("agent_b"))
        assert "no-store" in thumbnail.headers["cache-control"]
        assert thumbnail.headers["x-content-type-options"] == "nosniff"
        assert Image.open(BytesIO(thumbnail.content)).size == (640, 320)
        print("R8 image and thumbnail bytes", len(image.content), len(thumbnail.content))
        monkeypatch.setenv("R8_DISABLE_COVERS", "1")
        assert client.get(cover["url"], headers=headers("agent_b")).status_code == 404
        monkeypatch.delenv("R8_DISABLE_COVERS")
        cleared = client.post("/api/v1/data/ideas/operations", headers=headers("agent_b"), json={
            "operation": "update", "id": slug, "request_id": "clear", "expected_revision": 1, "data": {"cover": None},
        })
        assert cleared.json()["data"]["cover"] is None
        retry = dict(operation="update", id=slug, request_id="clear", expected_revision=1, data={"cover": None})
        assert call("agent_b", retry)["duplicate"]
        assert call("agent_b", {**retry, "data": {}})["reason"] == "request_id_conflict"
        assert call("agent_a", read)["data"]["cover"] is None
        assert client.get(cover["url"], headers=headers("agent_a")).status_code == 404

        uploaded = call("agent_b", {
            "action": "register_artifact", "project_slug": P, "artifact_kind": "file", "artifact_label": "自制封面",
            "artifact_version": "1", "artifact_mime": "image/png", "content_base64": _encode(_png()),
        }, "loomind_work")
        assert uploaded["ok"] and call("agent_a", read)["data"]["cover"] is None
        asset = {**ASSET, "asset_id": uploaded["artifact"]["artifact_id"]}
        updated = call("agent_b", dict(operation="update", request_id="attach", id=slug,
                                       expected_revision=2, data={"cover": asset}))
        link = updated["data"]["cover"]["source_url"]
        download = client.get(link, headers=headers("agent_a"))
        assert download.content == _png() and "attachment" in download.headers["content-disposition"]
        denied = call("agent_b", dict(action="revoke_artifact", project_slug=P,
                                      source_artifact_id=asset["asset_id"]), "loomind_work")
        assert denied["reason"] == "forbidden"
        assert r6.revoke_artifact(P, asset["asset_id"], owner)["ok"]
        assert client.get(link, headers=headers("agent_a")).status_code == 404


def test_static_snapshot_omits_protected_covers_and_reopen_preserves_records(lab, tmp_path):
    from loomind_bench.core.db import LoomindDB
    from loomind_bench.core.page_store import PageStore
    from loomind_bench.page_system.workspace import static_build

    ops, owner, r5, _ = lab
    ev = _ev(r5, owner)
    ref = {"type": "evidence", "evidence_id": ev["id"]}
    assert ops.execute("projects", _update(ref), owner)["ok"]
    created = ops.execute("ideas", dict(operation="create", request_id="new", data={
        "title": "导出想法", "project_slug": P, "cover": ref,
    }), owner)
    assert created["ok"]
    reopened = LoomindDB(ops.db.db_path, ops.db.config)
    assert _read(OperationService(reopened), owner)["cover"]["evidence_id"] == ev["id"]
    pages = PageStore(reopened, tmp_path / "pages")
    snapshots = {page: {"__snapshot__": True, "data": pages.read_data(page)["data"]}
                 for page in ("projects", "ideas")}
    out = tmp_path / "static"
    static_build(tmp_path, out, list(snapshots), snapshots=snapshots)
    for file in (out / "workspace").rglob("*.json"):
        text = file.read_text(encoding="utf-8")
        assert ev["id"] not in text and ev["label"] not in text and "/api/v1/r8/covers/" not in text
