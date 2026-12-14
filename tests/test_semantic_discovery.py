import asyncio
from dataclasses import replace
import struct
from threading import Event
from time import monotonic, sleep

import httpx
import pytest
from fastapi.testclient import TestClient

from loomind_bench.config import AuthConfig, SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import principal_for_role
from loomind_bench.core.operations import OperationService
from loomind_bench.seed import seed_records
from loomind_bench.semantic.contracts import SemanticConfig
from loomind_bench.semantic.index import SemanticIndex
from loomind_bench.semantic.provider import Embeddings, SemanticUnavailable
from loomind_bench.semantic import updates
from loomind_bench.web.server import create_app


@pytest.fixture
def workspace(tmp_path):
    cfg = SiteConfig(config_file=str(tmp_path / "site.json"), db_path=str(tmp_path / "store.db"),
                     auth=AuthConfig(enabled=True, read_token="example-reader", write_token="example-writer"),
                     semantic_search=SemanticConfig(enabled=True, endpoint="http://127.0.0.1:9000/v1/embeddings",
                                                    model="test-model", dimensions=3,
                                                    resources=["ideas", "projects", "actions"]))
    db = LoomindDB(cfg.db_path, cfg)
    seed_records({
        "projects": [{"slug": "collector", "name": "Replay collector", "what": "telemetry replay"}],
        "ideas": [{"slug": "repro", "title": "Telemetry replay", "body": "Build deterministic replays."},
                  {"slug": "billing", "title": "Billing ledger", "body": "Compute totals in cents."}],
        "actions": [{"id": "action-a", "title": "Debug telemetry replay"}],
    }, db)
    return cfg, db, OperationService(db)


@pytest.fixture
def fake_embed(monkeypatch):
    seen = []

    def embed(self, texts):
        seen.extend(texts)
        return [struct.pack("<3f", *((1, 0, 0) if "replay" in text.casefold() else (0, 1, 0)))
                for text in texts]

    monkeypatch.setattr(Embeddings, "embed", embed)
    return seen


def test_derived_index_updates_filters_and_rebuilds(workspace, fake_embed):
    pytest.importorskip("sqlite_vec")
    cfg, db, service = workspace
    admin = principal_for_role("write", "open")
    reader = replace(principal_for_role("read", "bearer"), resource_grants=frozenset({"ideas"}))
    index = SemanticIndex(db)
    initial = index.sync(limit=2)
    assert initial["embedded"] == initial["remaining"] == 2
    assert index.sync()["embedded"] == 2
    assert index.sync()["embedded"] == 0

    payload = {"operation": "search", "data": {"query": "telemetry replay"}}
    found = service.execute("context", payload, reader)
    assert found["coverage"] == {"resources": ["ideas"], "available": 2, "indexed": 2, "incomplete": False}
    assert found["results"][0]["source"] == {"resource": "ideas", "id": "repro", "revision": 1}
    before = len(fake_embed)
    forbidden = service.execute("context", {"operation": "search", "data": {
        "query": "telemetry replay", "resources": ["projects"]}}, reader)
    assert forbidden["status"] == 403 and len(fake_embed) == before
    related = service.execute("context", {"operation": "similar", "data": {
        "source": {"resource": "ideas", "id": "repro"}, "resources": ["actions", "projects"]}}, admin)
    assert {item["source"]["id"] for item in related["results"]} == {"collector", "action-a"}
    assert len(fake_embed) == before  # similar reuses the source embedding

    before = len(fake_embed)
    assert service.execute("ideas", {"operation": "update", "id": "repro", "expected_revision": 1,
                                    "request_id": "r2-update", "data": {"title": "Corrected title"}}, admin)["ok"]
    assert len(fake_embed) == before  # business writes never embed
    invalid = service.execute("context", payload, reader)
    assert invalid["coverage"]["incomplete"]
    assert all(item["source"]["id"] != "repro" for item in invalid["results"])
    assert index.sync()["embedded"] == 1

    assert service.execute("ideas", {"operation": "update", "id": "repro", "expected_revision": 2,
                                    "request_id": "r2-stage", "data": {"stage": "方案"}}, admin)["ok"]
    unchanged_text = index.sync()
    assert unchanged_text["updated"] == 1 and unchanged_text["embedded"] == 0
    assert index.purge("ideas", "repro")["deleted"] == 1
    assert index.sync("ideas", "repro")["embedded"] == 1
    assert service.execute("ideas", {"operation": "archive", "id": "repro", "expected_revision": 3,
                                    "request_id": "r2-archive"}, admin)["ok"]
    assert service.execute("context", payload, reader)["coverage"]["available"] == 1
    cfg.semantic_search.model = "new-model"
    assert service.execute("context", payload, reader)["coverage"]["indexed"] == 0


def test_provider_failure_does_not_break_base_reads_and_permission_recheck(workspace, fake_embed, monkeypatch):
    pytest.importorskip("sqlite_vec")
    _, db, service = workspace
    admin = principal_for_role("write", "open")
    SemanticIndex(db).sync()

    def unavailable(self, texts):
        raise SemanticUnavailable("embedding_unreachable")

    monkeypatch.setattr(Embeddings, "embed", unavailable)
    query = {"operation": "search", "data": {"query": "telemetry replay"}}
    assert service.execute("context", query, admin)["reason"] == "embedding_unreachable"
    assert service.execute("ideas", {"operation": "read", "id": "repro"}, admin)["ok"]

    db.config.semantic_search.enabled = False
    assert service.execute("context", query, admin)["reason"] == "semantic_disabled"
    assert service.execute("actions", {"operation": "read", "id": "action-a"}, admin)["ok"]


def test_changed_source_during_embedding_never_commits(workspace, monkeypatch):
    pytest.importorskip("sqlite_vec")
    _, db, service = workspace
    admin = principal_for_role("write", "open")

    def change(self, texts):
        assert service.execute("ideas", {"operation": "update", "id": "repro", "expected_revision": 1,
                                        "request_id": "during-embed", "data": {"title": "New source"}}, admin)["ok"]
        return [struct.pack("<3f", 1, 0, 0)]

    monkeypatch.setattr(Embeddings, "embed", change)
    assert SemanticIndex(db).sync("ideas", "repro") == {
        "updated": 0, "embedded": 1, "remaining": 1, "scope_truncated": False,
    }


def _eventually(read, expected):
    deadline = monotonic() + 8
    while True:
        actual = read()
        if actual == expected:
            return
        if monotonic() >= deadline:
            assert actual == expected
        sleep(0.02)


def _indexed_revision(db, record_id):
    with db._connect() as conn:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_vectors'").fetchone()
        if exists:
            row = conn.execute(
                "SELECT revision FROM semantic_vectors WHERE record_id=?",
                (record_id,),
            ).fetchone()
            return row[0] if row else None


def test_live_mutations_refresh_without_waiting_for_embedding(workspace, fake_embed, monkeypatch):
    pytest.importorskip("sqlite_vec")
    cfg, db, service = workspace
    monkeypatch.setattr(updates, "IDLE_SECONDS", 0.02)
    outside_write = Event()
    release_provider = Event()
    embed = Embeddings.embed

    def delayed(self, texts):
        if any("Hold this replay" in text for text in texts):
            outside_write.set()
            assert release_provider.wait(timeout=10)
        return embed(self, texts)

    monkeypatch.setattr(Embeddings, "embed", delayed)
    path = "/api/v1/data/actions/operations"
    headers = {"Authorization": "Bearer example-writer"}
    with TestClient(create_app(cfg, db), headers=headers) as client:
        _eventually(lambda: _indexed_revision(db, "repro"), 1)
        created = client.post(path, json={
            "operation": "create", "request_id": "auto-create", "data": {"title": "Hold this replay"},
        })
        assert created.status_code == 200
        record_id = created.json()["id"]
        try:
            assert outside_write.wait(timeout=8)
            assert _indexed_revision(db, record_id) is None
            changed = client.post(path, json={
                "operation": "update", "id": record_id, "expected_revision": 1,
                "request_id": "auto-update", "data": {"title": "Corrected replay"},
            })
            assert changed.status_code == 200 and changed.json()["revision"] == 2
            assert _indexed_revision(db, record_id) is None
        finally:
            release_provider.set()
        _eventually(lambda: _indexed_revision(db, record_id), 2)

        admin = principal_for_role("write", "open")
        result = service.execute("context", {"operation": "similar", "data": {
            "source": {"resource": "actions", "id": record_id}, "resources": ["ideas"],
        }}, admin)
        assert result["results"][0]["source"]["id"] == "repro"
        before = len(fake_embed)
        done = client.post(path, json={
            "operation": "complete", "id": record_id, "expected_revision": 2,
            "request_id": "auto-complete",
        })
        assert done.status_code == 200
        _eventually(lambda: _indexed_revision(db, record_id), 3)
        assert len(fake_embed) == before
        archived = client.post(path, json={
            "operation": "archive", "id": record_id, "expected_revision": 3,
            "request_id": "auto-archive",
        })
        assert archived.status_code == 200
        _eventually(lambda: _indexed_revision(db, record_id), None)


def test_committed_mutations_survive_restart_and_deletes_clear_during_outage(workspace, fake_embed, monkeypatch):
    pytest.importorskip("sqlite_vec")
    cfg, db, service = workspace
    monkeypatch.setattr(updates, "IDLE_SECONDS", 0.02)
    failed = Event()
    embed = Embeddings.embed
    admin = principal_for_role("write", "open")
    with TestClient(create_app(cfg, db)):
        _eventually(lambda: _indexed_revision(db, "repro"), 1)
        _eventually(lambda: _indexed_revision(db, "action-a"), 1)

    def offline(self, texts):
        failed.set()
        raise SemanticUnavailable("embedding_unreachable")

    monkeypatch.setattr(Embeddings, "embed", offline)
    with TestClient(create_app(cfg, db)):
        assert service.execute("ideas", {
            "operation": "update", "id": "repro", "request_id": "auto-offline",
            "expected_revision": 1, "data": {"title": "Replay by temporal sequence"},
        }, admin)["ok"]
        assert failed.wait(timeout=8)
        with db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE actions SET id='rollback-only' WHERE id='action-a'")
            assert conn.execute("SELECT 1 FROM semantic_pending WHERE record_id='rollback-only'").fetchone()
            conn.execute("ROLLBACK")
            assert conn.execute("SELECT 1 FROM actions WHERE id='action-a'").fetchone()
            assert not conn.execute("SELECT 1 FROM semantic_pending WHERE record_id='rollback-only'").fetchone()
            conn.execute("DELETE FROM actions WHERE id='action-a'")
        _eventually(lambda: _indexed_revision(db, "action-a"), None)
        assert _indexed_revision(db, "repro") == 1
        assert service.execute("context", {"operation": "similar", "data": {
            "source": {"resource": "ideas", "id": "repro"},
        }}, admin)["reason"] == "source_not_indexed"
        with db._connect() as conn:
            assert conn.execute("SELECT 1 FROM semantic_pending WHERE record_id='repro'").fetchone()

    monkeypatch.setattr(Embeddings, "embed", embed)
    # The legacy import does not increment the project revision. Its changes
    # must still be picked up while the server is stopped.
    seed_records({"projects": [{"slug": "collector", "name": "A newer replay collector"}]}, db)
    with TestClient(create_app(cfg, db)):
        _eventually(lambda: _indexed_revision(db, "repro"), 2)
        _eventually(lambda: "A newer replay collector" in fake_embed, True)
        assert _indexed_revision(db, "action-a") is None


def test_disabled_component_stops_tracking_new_changes(workspace, fake_embed, monkeypatch):
    pytest.importorskip("sqlite_vec")
    cfg, db, service = workspace
    monkeypatch.setattr(updates, "IDLE_SECONDS", 0.02)
    with TestClient(create_app(cfg, db)):
        _eventually(lambda: _indexed_revision(db, "repro"), 1)
    cfg.semantic_search.enabled = False
    before = len(fake_embed)
    with TestClient(create_app(cfg, db)):
        assert service.execute("ideas", {
            "operation": "update", "id": "repro", "request_id": "while-disabled",
            "expected_revision": 1, "data": {"title": "Updated while disabled"},
        }, principal_for_role("write", "open"))["ok"]
        with db._connect() as conn:
            assert not conn.execute("SELECT 1 FROM semantic_pending").fetchone()
        assert len(fake_embed) == before and _indexed_revision(db, "repro") == 1
    cfg.semantic_search.enabled = True
    with TestClient(create_app(cfg, db)):
        _eventually(lambda: _indexed_revision(db, "repro"), 2)


def test_association_review_binds_to_source_revisions_and_needs_human_authority(workspace):
    _, db, service = workspace
    agent = principal_for_role("write", "bearer")
    human = principal_for_role("write", "cookie")
    limited = replace(agent, resource_grants=frozenset({"associations", "ideas"}))
    proposal = {"operation": "create", "request_id": "proposal-001", "data": {
        "source": {"resource": "ideas", "id": "repro", "revision": 1},
        "target": {"resource": "actions", "id": "action-a", "revision": 1},
        "rationale": "Replay may reproduce the failure.",
        "limitations": "Only if input order was saved.",
        "verification": "Replay a fixture and compare the two outputs.",
    }}
    created = service.execute("associations", proposal, agent)
    assert created["data"]["status"] == "candidate"
    assert service.execute("associations", proposal, agent)["duplicate"]
    assert service.execute("associations", proposal, limited)["status"] == 403
    record = {"operation": "read", "id": created["id"]}
    assert service.execute("associations", record, limited)["status"] == 404

    confirm = {"operation": "confirm", "id": created["id"], "expected_revision": 1,
               "request_id": "review-001", "data": {"note": "Approve an experiment, not the conclusion."}}
    assert service.execute("associations", confirm, agent)["reason"] == "human_confirmation_required"
    assert service.execute("associations", confirm, human)["data"]["status"] == "confirmed"
    assert service.execute("actions", {"operation": "update", "id": "action-a", "expected_revision": 1,
                                      "request_id": "change-source", "data": {"title": "Different problem"}}, agent)["ok"]
    outdated = service.execute("associations", record, human)["data"]
    assert outdated["freshness"] == outdated["status"] == "stale"
    assert outdated["previous_status"] == "confirmed"
    assert not service.execute("associations", {"operation": "read"}, human)["data"]["records"]
    assert service.execute("associations", confirm, human)["reason"] == "association_sources_changed"


def test_search_http_accepts_read_token_and_respects_existing_json_api(workspace, fake_embed):
    pytest.importorskip("sqlite_vec")
    cfg, db, _ = workspace
    SemanticIndex(db).sync()
    app = create_app(cfg, db)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            path = "/api/v1/data/context/operations"
            body = {"operation": "search", "data": {"query": "telemetry replay", "resources": ["ideas"]}}
            assert (await client.post(path, json=body)).status_code == 401
            read = {"Authorization": "Bearer example-reader"}
            found = await client.post(path, json=body, headers=read)
            assert found.status_code == 200
            assert found.json()["results"][0]["source"]["id"] == "repro"
            assert (await client.get("/api/v1/data/actions", headers=read)).status_code == 200

    asyncio.run(exercise())



def test_external_embedding_is_never_used_without_explicit_authorization(workspace, fake_embed):
    cfg, db, service = workspace
    cfg.semantic_search.endpoint = "https://embedding.example.org/v1/embeddings"
    reader = principal_for_role("read", "bearer")
    assert service.execute("context", {"operation": "search", "data": {"query": "one"}}, reader)["reason"] == (
        "embedding_destination_not_allowed")
    assert not fake_embed
    assert service.execute("ideas", {"operation": "read"}, reader)["ok"]


def test_association_review_requires_signed_user_session_and_csrf(workspace):
    cfg, db, service = workspace
    cfg.auth.user_token = "example-human"
    app = create_app(cfg, db)
    proposed = service.execute("associations", {"operation": "create", "request_id": "web-proposal", "data": {
        "source": {"resource": "ideas", "id": "repro", "revision": 1},
        "target": {"resource": "actions", "id": "action-a", "revision": 1},
        "rationale": "Replay can help explain a failure.",
        "limitations": "The fixture must include the original input order.",
        "verification": "Run two replays and compare output.",
    }}, principal_for_role("write", "bearer"))
    assert proposed["ok"]

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            confirm_payload = {
                "operation": "confirm",
                "id": proposed["id"],
                "expected_revision": 1,
                "request_id": "web-review",
                "data": {"note": "Approve a fixture experiment."},
            }
            # Bearer AI token cannot confirm associations.
            bearer_resp = await client.post(
                "/api/v1/data/associations/operations",
                headers={"Authorization": f"Bearer {cfg.auth.write_token}"},
                json=confirm_payload,
            )
            assert bearer_resp.status_code == 403

            # Human browser login via /api/v1/login issues signed session cookie.
            login = await client.post("/api/v1/login", json={"token": cfg.auth.user_token})
            assert login.status_code == 200

            # Cookie mutation without CSRF header is rejected.
            no_csrf = await client.post(
                "/api/v1/data/associations/operations",
                headers={"Origin": "http://localhost"},
                json=confirm_payload,
            )
            assert no_csrf.status_code == 403

            # Cookie mutation with X-Loomind-CSRF + matching Origin succeeds.
            confirmed = await client.post(
                "/api/v1/data/associations/operations",
                headers={"Origin": "http://localhost", "X-Loomind-CSRF": "1"},
                json=confirm_payload,
            )
            assert confirmed.status_code == 200
            assert confirmed.json()["ok"] is True

            listing = await client.get(
                "/api/v1/data/associations",
                headers={"Authorization": f"Bearer {cfg.auth.read_token}"},
            )
            assert listing.status_code == 200
            assert any(item["id"] == proposed["id"] and item["status"] == "confirmed"
                       for item in listing.json()["data"]["records"])

    asyncio.run(exercise())



def test_missing_optional_extension_keeps_workspace_running(workspace, monkeypatch, fake_embed):
    import sys

    _, db, service = workspace
    monkeypatch.setitem(sys.modules, "sqlite_vec", None)
    admin = principal_for_role("write", "open")
    find = service.execute("context", {"operation": "search", "data": {"query": "replay"}}, admin)
    assert find["reason"] == "vector_extension_unavailable"
    assert not fake_embed
    assert service.execute("projects", {"operation": "read", "id": "collector"}, admin)["ok"]
    with db._connect() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_vectors'").fetchone()



def test_embedding_adapter_rejects_reported_model_mismatch(workspace, monkeypatch):
    from io import BytesIO
    from loomind_bench.semantic import provider

    cfg, _, _ = workspace

    class FixtureTransport:
        def open(self, request, timeout):
            return BytesIO(b'{"model":"different-model","data":[{"index":0,"embedding":[1,0,0]}]}')

    monkeypatch.setattr(provider, "build_opener", lambda *_handlers: FixtureTransport())
    with pytest.raises(SemanticUnavailable, match="embedding_invalid_response"):
        Embeddings(cfg.semantic_search).embed(["synthetic sample"])
