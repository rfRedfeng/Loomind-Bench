"""R3 A1 tests: generic CapabilityProvider contract, synthetic non-git/non-usage provider, zero-leakage, cache isolation, and fault isolation."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.providers import (
    API_VERSION,
    CapabilityProviderRegistry,
    ProviderContext,
    ProviderError,
    default_provider_registry,
)
from tests.r2_fixtures import FROZEN_NOW_TS
from tests.r3_fixtures import build_r3_workspace_alpha


class SyntheticTelemetryProvider:
    """Synthetic trusted provider (neither Git nor Usage) proving zero static whitelist coupling."""

    plugin_id = "acme.telemetry"
    api_version = API_VERSION
    owned_resources = frozenset({"telemetry.acme"})

    def __init__(self) -> None:
        self.list_calls = 0

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        self.list_calls += 1
        decl = {
            "capability_id": f"{self.plugin_id}:projection:daily_builds",
            "plugin_id": self.plugin_id,
            "kind": "projection",
            "local_id": "daily_builds",
            "source_instance_id": "acme-ci",
            "resource_id": "telemetry.acme",
            "api_version": self.api_version,
            "version": "1.0.0",
            "label": "Acme 今日构建成功数",
            "content_summary": "合成只读投影：按环境返回今日构建成功次数。",
            "object_type": "metric_projection",
            "fields": [{"id": "value", "type": "number", "unit": "builds"}],
            "field_roles": {"value": "value"},
            "unit": "builds",
            "time_window": "today",
            "scope": "workspace",
            "inputs": {"env": "string"},
            "outputs": {"type": "scalar_metric", "unit": "builds"},
            "binding_type": "read_only_projection",
            "supported_actions": ["describe", "read"],
            "entrypoints": {
                "read": {
                    "tool": "loomind_data",
                    "resource_id": "telemetry.acme",
                    "operation": "read",
                    "data": {"local_id": "daily_builds"},
                }
            },
            "recommended_components": [
                {
                    "component": "Metric",
                    "displayable": True,
                    "interactive": False,
                    "binding_status": "supported",
                    "required_actions": ["read"],
                }
            ],
            "metadata_trust": "data_only",
        }
        return [
            {
                "declaration": decl,
                "availability": {"status": "ready", "reason": "ok", "data_available": True},
                "resource_id": "telemetry.acme",
                "write_actions": frozenset(),
            }
        ], []

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        if local_id != "daily_builds":
            raise ProviderError("capability_not_found", 404, capability_id=f"{self.plugin_id}:projection:{local_id}")
        opts = dict(params or {})
        env_name = str(opts.get("env") or "prod")
        if env_name not in ("prod", "staging"):
            raise ProviderError("validation_failed", 422, field="env", message=f"未知环境: {env_name!r}")
        return {"env": env_name}

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        val = 14 if clean["env"] == "prod" else 6
        return {
            "status": "ready",
            "reason": "ok",
            "data_available": True,
            "value": val,
            "unit": "builds",
            "time_window": "today",
            "env": clean["env"],
        }

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        return {
            "capability_id": f"{self.plugin_id}:projection:{local_id}",
            "api_version": self.api_version,
            "env": clean["env"],
        }


class CrashingProvider:
    """Synthetic broken provider used to verify fault isolation & diagnostic privacy."""

    plugin_id = "broken.provider"
    api_version = API_VERSION

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        raise RuntimeError("CANARY_SECRET_PROVIDER_CRASH")

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        raise ProviderError("provider_unavailable", 503)

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        raise ProviderError("provider_unavailable", 503)

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        raise ProviderError("provider_unavailable", 503)


def _unwrap_mcp(result: Any) -> Dict[str, Any]:
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def test_a1_synthetic_provider_registration_discovery_and_read_across_http_mcp(tmp_path: Path):
    synth = SyntheticTelemetryProvider()
    registry = default_provider_registry([synth])
    env = build_r3_workspace_alpha(tmp_path, provider_registry=registry, publish_legacy_r2=False)
    reader = Principal(
        principal_id="agent:telemetry_ro",
        kind="agent",
        permissions=frozenset({"read"}),
        resource_grants=frozenset({"telemetry.acme", "dataset.daily_tasks"}),
        source="bearer",
    )

    # 1. Discover via Builder catalog & detail without editing any static whitelist
    cat = env.builder.discover(reader, view="catalog", plugin_id="acme.telemetry", now_ts=FROZEN_NOW_TS)
    assert cat["ok"] is True
    assert cat["returned_count"] == 1
    cap = cat["capabilities"][0]
    assert cap["capability_id"] == "acme.telemetry:projection:daily_builds"
    assert cap["unit"] == "builds"
    detail = env.builder.discover(reader, view="detail", capability_id="acme.telemetry:projection:daily_builds", now_ts=FROZEN_NOW_TS)
    assert detail["ok"] is True
    assert detail["capability"]["declaration"]["label"] == "Acme 今日构建成功数"

    # 2. OperationService describe + read + param validation + write rejection
    ops = OperationService(env.db, env.pages, provider_registry=registry)
    desc = ops.execute("telemetry.acme", {"operation": "describe"}, reader)
    assert desc["ok"] is True
    assert desc["resource"]["plugin_id"] == "acme.telemetry"
    read_prod = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds", "params": {"env": "prod"}}}, reader)
    assert read_prod["ok"] is True
    assert read_prod["data"]["value"] == 14
    read_staging = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds", "params": {"env": "staging"}}}, reader)
    assert read_staging["data"]["value"] == 6
    bad_param = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds", "params": {"env": "invalid"}}}, reader)
    assert bad_param["ok"] is False and bad_param["status"] == 422
    write_rej = ops.execute("telemetry.acme", {"operation": "create", "data": {}}, reader)
    assert write_rej["ok"] is False and write_rej["status"] == 422

    # 3. HTTP & MCP consistency using the same registered provider
    async def _http_and_mcp():
        transport = httpx.ASGITransport(app=env.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            headers = {"Authorization": f"Bearer {env.tokens['read']}"}
            h_disc = await client.get("/api/v1/builder/discover?plugin_id=acme.telemetry", headers=headers)
            assert h_disc.status_code == 200
            assert h_disc.json()["capabilities"][0]["capability_id"] == "acme.telemetry:projection:daily_builds"

            h_read = await client.get(
                '/api/v1/data/telemetry.acme?local_id=daily_builds&params={"env":"staging"}',
                headers=headers,
            )
            assert h_read.status_code == 200
            assert h_read.json()["data"]["value"] == 6

        tok = auth_principal_var.set(reader)
        try:
            m_disc = _unwrap_mcp(await env.mcp.call_tool("loomind_app", {"action": "discover", "plugin_id": "acme.telemetry"}))
            assert m_disc["capabilities"][0]["capability_id"] == "acme.telemetry:projection:daily_builds"
            m_read = _unwrap_mcp(await env.mcp.call_tool("loomind_data", {
                "resource_id": "telemetry.acme",
                "operation": "read",
                "data": {"local_id": "daily_builds", "params": {"env": "prod"}},
            }))
            assert m_read["data"]["value"] == 14
        finally:
            auth_principal_var.reset(tok)

    asyncio.run(_http_and_mcp())


def test_a1_zero_leakage_revocation_and_cache_isolation(tmp_path: Path):
    synth = SyntheticTelemetryProvider()
    registry = default_provider_registry([synth, CrashingProvider()])
    env = build_r3_workspace_alpha(tmp_path, provider_registry=registry, publish_legacy_r2=False)

    authorized = Principal(
        principal_id="agent:scoped",
        kind="agent",
        permissions=frozenset({"read"}),
        resource_grants=frozenset({"telemetry.acme", "dataset.daily_tasks"}),
        source="bearer",
    )
    unauthorized = Principal(
        principal_id="agent:scoped",
        kind="agent",
        permissions=frozenset({"read"}),
        resource_grants=frozenset({"dataset.daily_tasks"}),
        source="bearer",
    )
    write_only = Principal(
        principal_id="agent:wo",
        kind="agent",
        permissions=frozenset({"write_only"}),
        resource_grants=frozenset({"telemetry.acme"}),
        source="bearer",
    )

    # First call populates auth-scoped cache; second call hits cache
    cat1 = env.builder.discover(authorized, view="catalog", now_ts=FROZEN_NOW_TS)
    calls_after_first = synth.list_calls
    cat2 = env.builder.discover(authorized, view="catalog", now_ts=FROZEN_NOW_TS)
    assert synth.list_calls == calls_after_first
    assert any(c["capability_id"] == "acme.telemetry:projection:daily_builds" for c in cat1["capabilities"])
    assert cat1 == cat2
    # Scoped principal must NOT infer CrashingProvider via diagnostics_count
    assert cat1["diagnostics_count"] == 0

    # Revoking telemetry.acme on same principal_id immediately bypasses cache & hides capability
    cat_revoked = env.builder.discover(unauthorized, view="catalog", now_ts=FROZEN_NOW_TS)
    assert not any(c["capability_id"] == "acme.telemetry:projection:daily_builds" for c in cat_revoked["capabilities"])
    assert "acme.telemetry" not in str(cat_revoked)
    assert "CANARY_SECRET_PROVIDER_CRASH" not in str(cat_revoked)

    from loomind_bench.core.builder import BuilderError
    with pytest.raises(BuilderError) as det_exc:
        env.builder.discover(unauthorized, view="detail", capability_id="acme.telemetry:projection:daily_builds", now_ts=FROZEN_NOW_TS)
    assert det_exc.value.status == 404

    with pytest.raises(BuilderError) as wo_exc:
        env.builder.discover(write_only, view="catalog", now_ts=FROZEN_NOW_TS)
    assert wo_exc.value.status == 403

    ops = OperationService(env.db, env.pages, provider_registry=registry)
    unauth_read = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds"}}, unauthorized)
    assert unauth_read["ok"] is False and unauth_read["status"] == 403


def test_a1_duplicate_version_fault_isolation_disable_recovery_and_uninstall(tmp_path: Path):
    synth = SyntheticTelemetryProvider()
    registry = default_provider_registry([synth, CrashingProvider()])

    # Duplicate plugin_id rejected
    with pytest.raises(ProviderError) as dup_exc:
        registry.register(SyntheticTelemetryProvider())
    assert dup_exc.value.reason == "duplicate_plugin_id" and dup_exc.value.status == 409

    # Incompatible api_version rejected
    bad_ver = SyntheticTelemetryProvider()
    bad_ver.plugin_id = "acme.v2"
    bad_ver.api_version = "2"
    with pytest.raises(ProviderError) as ver_exc:
        registry.register(bad_ver)
    assert ver_exc.value.reason == "incompatible_api_version" and ver_exc.value.status == 422

    env = build_r3_workspace_alpha(tmp_path, provider_registry=registry, publish_legacy_r2=False)
    reader = Principal(
        principal_id="agent:r3_reader",
        kind="agent",
        permissions=frozenset({"read"}),
        resource_grants=frozenset({"telemetry.acme", "dataset.daily_tasks", "usage"}),
        source="bearer",
    )
    ops = OperationService(env.db, env.pages, provider_registry=registry)

    # CrashingProvider does not block valid providers
    cat_ok = env.builder.discover(reader, view="catalog", now_ts=FROZEN_NOW_TS)
    assert any(c["capability_id"] == "acme.telemetry:projection:daily_builds" for c in cat_ok["capabilities"])
    assert any(c["capability_id"] == "usage:projection:today_tokens" for c in cat_ok["capabilities"])

    # Disable acme.telemetry -> degrades cleanly, sibling sources stay ready; enable -> recovers
    registry.disable("acme.telemetry")
    cat_dis = env.builder.discover(reader, view="catalog", plugin_id="acme.telemetry", now_ts=FROZEN_NOW_TS)
    assert cat_dis["capabilities"][0]["availability"]["status"] == "capability_unavailable"
    assert cat_dis["capabilities"][0]["availability"]["reason"] == "disabled"
    read_dis = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds"}}, reader)
    assert read_dis["ok"] is True and read_dis["data"]["status"] == "capability_unavailable"
    usage_ok = env.builder.discover(reader, view="catalog", plugin_id="usage", now_ts=FROZEN_NOW_TS)
    assert usage_ok["capabilities"][0]["availability"]["status"] == "ready"

    registry.enable("acme.telemetry")
    read_rec = ops.execute("telemetry.acme", {"operation": "read", "data": {"local_id": "daily_builds"}}, reader)
    assert read_rec["ok"] is True and read_rec["data"]["value"] == 14

    # Unregister (uninstall) removes provider without touching sibling sources
    assert registry.unregister("acme.telemetry") is True
    missing = ops.execute("telemetry.acme", {"operation": "read"}, reader)
    assert missing["ok"] is False and missing["status"] == 404
    assert env.builder.discover(reader, view="catalog", plugin_id="usage", now_ts=FROZEN_NOW_TS)["returned_count"] == 3
