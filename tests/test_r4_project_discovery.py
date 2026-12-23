"""Regressions for rule maintenance and discovery response size observed in R4."""
from __future__ import annotations

from fastapi.testclient import TestClient

from examples.r4.r4_workspace import TOKENS, build_workspace, read_asset
from examples.r4.research_workspace import AGENT_TOKEN, PROJECT, RESOURCE, add_research_workspace
from loomind_bench.config import load_config
from loomind_bench.web.server import create_app

PRODUCT = "product-workspace"
PRODUCT_DATA = "dataset.product_items"
DISCOVER = "/api/v1/builder/discover"
PROJECT_OPERATIONS = "/api/v1/data/projects/operations"
CLAIM_OPERATIONS = "/api/v1/data/claims/operations"


def _discover(client, slug, *, token=None, view="project_compact", **query):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.get(DISCOVER, params={"view": view, "project_slug": slug, **query}, headers=headers)


def test_setup_preflight_matches_project_claim_requirement(tmp_path):
    build_workspace(tmp_path, apply_organization=False)
    cfg = load_config(str(tmp_path / "site.json"))
    client = TestClient(create_app(config=cfg))
    token = TOKENS["session_agent"]
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "operation": "organization_update", "slug": PRODUCT, "expected_revision": 1,
        "request_id": "r43-create-rules", "data": {"organization": read_asset("organization.json")},
    }

    # R4.1 reported can_update=True while the same principal got claim_required.
    legacy = _discover(client, PRODUCT, token=token, view="project").json()
    assert legacy["status"] == "organization_missing"
    assert legacy["setup"]["can_update"] is False
    assert legacy["setup"]["blocked_reason"] == "claim_permission_required"
    rejected = client.post(PROJECT_OPERATIONS, json=payload, headers=headers)
    assert rejected.status_code == 403 and rejected.json()["reason"] == "claim_required"

    cfg.auth.agents["session-agent"].resources.append("claims")
    needs_claim = _discover(client, PRODUCT, token=token).json()["setup"]
    assert needs_claim["can_update"] is False and needs_claim["blocked_reason"] == "claim_required"
    claim = client.post(CLAIM_OPERATIONS, headers=headers, json={
        "operation": "claim", "slug": PRODUCT, "expected_revision": 0, "request_id": "r43-claim",
    })
    assert claim.status_code == 200, claim.text
    allowed = _discover(client, PRODUCT, token=token).json()["setup"]
    assert allowed["can_update"] is True and allowed["blocked_reason"] is None
    assert allowed["expected_revision"] == 1
    saved = client.post(PROJECT_OPERATIONS, json=payload, headers=headers)
    assert saved.status_code == 200, saved.text

    known = _discover(client, PRODUCT, token=token).json()
    assert known["setup"]["can_update"] is True
    same = _discover(
        client, PRODUCT, token=token, known_revision=known["rules_version"],
        known_authorization=known["authorization_signature"],
    ).json()
    assert same["unchanged"] is True
    released = client.post(CLAIM_OPERATIONS, headers=headers, json={
        "operation": "release", "slug": PRODUCT, "expected_revision": claim.json()["revision"],
        "request_id": "r43-release",
    })
    assert released.status_code == 200, released.text
    after = _discover(
        client, PRODUCT, token=token, known_revision=known["rules_version"],
        known_authorization=known["authorization_signature"],
    ).json()
    assert after["unchanged"] is False
    assert after["setup"]["can_update"] is False and after["setup"]["blocked_reason"] == "claim_required"


def test_compact_project_rules_round_trip_without_repeating_area_metadata(tmp_path):
    build_workspace(tmp_path)
    add_research_workspace(tmp_path)
    cfg = load_config(str(tmp_path / "site.json"))
    client = TestClient(create_app(config=cfg))

    for slug, token, source, field in (
        (PRODUCT, TOKENS["session_agent"], PRODUCT_DATA, "title"),
        (PROJECT, AGENT_TOKEN, RESOURCE, "question"),
    ):
        legacy = _discover(client, slug, token=token, view="project")
        compact = _discover(client, slug, token=token)
        assert legacy.status_code == compact.status_code == 200
        full, result = legacy.json(), compact.json()
        assert full["areas"] == full["visible_areas"] == full["organization"]["areas"]
        assert len(compact.content) < len(legacy.content) / 2
        assert result["rules_version"] == full["rules_version"]
        area = result["organization"]["areas"][0]
        assert area["resource"] == source and area["match_by"] == [field]
        assert "sync" in result["area_access"][area["id"]]["operations"]
        assert result["feedback"]["agent_can_read"] is True
        assert result["setup"]["blocked_reason"] == "claim_permission_required"
        print(f"{slug}: {len(legacy.content)} -> {len(compact.content)} response bytes")

    old_access = _discover(client, PROJECT, token=AGENT_TOKEN).json()
    cfg.auth.agents["research-agent"].resources.remove(RESOURCE)
    revoked = _discover(
        client, PROJECT, token=AGENT_TOKEN, known_revision=old_access["rules_version"],
        known_authorization=old_access["authorization_signature"],
    ).json()
    assert revoked["unchanged"] is False and revoked["organization"]["areas"] == []
    assert revoked["area_access"] == {}
    assert revoked["setup"]["blocked_reason"] == "incomplete_visibility"
    assert RESOURCE not in str(revoked)
    denied = _discover(client, PRODUCT, token=AGENT_TOKEN)
    assert denied.status_code == 403

    assert client.post("/api/v1/login", json={"token": TOKENS["owner"]}).status_code == 200
    full = _discover(client, PROJECT, view="project").json()
    failed = client.post(PROJECT_OPERATIONS, headers={"X-Loomind-CSRF": "1"}, json={
        "operation": "organization_update", "slug": PROJECT, "expected_revision": full["project"]["revision"],
        "request_id": "r43-legacy-repro", "data": {"organization": full["organization"]},
    })
    assert failed.status_code == 422
    assert any(error["path"].endswith("/allowed_operations") for error in failed.json()["errors"])

    compact = _discover(client, PROJECT).json()
    assert compact["setup"]["can_update"] is True
    assert compact["area_access"]["experiments"]["available"] is True
    compact["organization"]["areas"][0]["purpose"] = "研究负责人从发现结果更新区域用途"
    updated = client.post(PROJECT_OPERATIONS, headers={"X-Loomind-CSRF": "1"}, json={
        "operation": "organization_update", "slug": PROJECT, "expected_revision": compact["setup"]["expected_revision"],
        "request_id": "r43-roundtrip", "data": {"organization": compact["organization"]},
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["rules_version"] == 2
    assert updated.json()["organization"]["areas"][0]["purpose"] == compact["organization"]["areas"][0]["purpose"]
