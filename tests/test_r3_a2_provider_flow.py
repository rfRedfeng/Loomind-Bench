"""R3 A2 tests: generic provider bindings, Usage migration, single-metric reads, preview/rollback contracts."""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.builder import BuilderError
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.providers import API_VERSION, ProviderContext, ProviderError, default_provider_registry
from loomind_bench.sdk import Client
from tests.r2_fixtures import FROZEN_DATE, FROZEN_NOW_ISO, FROZEN_NOW_TS, FROZEN_PREV_DATE
from tests.r3_fixtures import build_r3_workspace_alpha


class AcmeProvider:
    plugin_id = "acme.telemetry"
    api_version = API_VERSION
    owned_resources = frozenset({"telemetry.acme"})

    def __init__(self) -> None:
        self.values = {"prod": 14, "staging": 6}
        self.marker = "v1"
        self.contract_version = "1.0.0"

    def _decl(self) -> Dict[str, Any]:
        return {
            "capability_id": "acme.telemetry:projection:daily_builds",
            "plugin_id": self.plugin_id,
            "kind": "projection",
            "local_id": "daily_builds",
            "source_instance_id": "acme-ci",
            "resource_id": "telemetry.acme",
            "api_version": self.api_version,
            "version": self.contract_version,
            "label": "Acme 今日构建成功数",
            "content_summary": "合成只读投影：按环境返回今日构建成功次数。",
            "object_type": "metric_projection",
            "fields": [{"id": "value", "type": "number", "unit": "builds"}],
            "field_roles": {"value": "value"},
            "unit": "builds",
            "time_window": "today",
            "scope": "workspace",
            "source_label": "Acme CI",
            "inputs": {"env": "string"},
            "outputs": {"type": "scalar_metric", "unit": "builds", "time_window": "today"},
            "binding_type": "read_only_projection",
            "supported_actions": ["describe", "read"],
            "entrypoints": {"read": {"tool": "loomind_data", "resource_id": "telemetry.acme", "operation": "read", "data": {"local_id": "daily_builds"}}},
            "recommended_components": [{"component": "Metric", "displayable": True, "interactive": False, "binding_status": "supported", "required_actions": ["read"]}],
            "metadata_trust": "data_only",
        }

    def list_capabilities(self, ctx: ProviderContext):
        return [{"declaration": self._decl(), "availability": {"status": "ready", "reason": "ok", "data_available": True}, "resource_id": "telemetry.acme", "write_actions": frozenset()}], []

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        if local_id != "daily_builds":
            raise ProviderError("capability_not_found", 404, capability_id=f"{self.plugin_id}:projection:{local_id}")
        if params is None:
            return {}
        if not isinstance(params, dict):
            raise ProviderError("validation_failed", 422, field="params", message="params 必须是对象")
        unknown = sorted(set(params) - {"env"})
        if unknown:
            raise ProviderError("validation_failed", 422, fields=unknown, message=f"未知参数 {unknown}")
        env = params.get("env", "prod")
        if env not in ("prod", "staging"):
            raise ProviderError("validation_failed", 422, field="params.env", message=f"未知环境: {env!r}")
        return {"env": env}

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        return {
            "capability_id": f"{self.plugin_id}:projection:{local_id}",
            "api_version": self.api_version,
            "version": self.contract_version,
            "unit": "builds",
            "time_window": "today",
            "scope": "workspace",
            "timezone": "Asia/Shanghai",
            "marker": self.marker,
            "env": clean["env"],
        }

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        return {
            "status": "ready",
            "reason": "ok",
            "data_available": True,
            "value": self.values[clean["env"]],
            "value_is_zero": False,
            "unit": "builds",
            "time_window": "today",
            "scope": "workspace",
            "timezone": "Asia/Shanghai",
            "date": FROZEN_DATE,
            "updated_at": FROZEN_NOW_ISO,
            "env": clean["env"],
        }


def _acme_env(tmp_path: Path, provider: AcmeProvider):
    registry = default_provider_registry([provider])
    return build_r3_workspace_alpha(tmp_path, provider_registry=registry, publish_legacy_r2=False)


def _acme_reader() -> Principal:
    return Principal("agent:acme-reader", "agent", frozenset({"read"}), frozenset({"telemetry.acme", "dataset.daily_tasks"}), "bearer")


ACME_SPEC = {
    "id": "builds-app",
    "label": "构建指标",
    "route": "/builds-app",
    "purpose": "任务与构建成功率",
    "views": [
        {"id": "open-tasks", "type": "TaskList", "heading": "待办", "source": "dataset.daily_tasks", "actions": ["update"]},
        {"id": "builds-prod", "type": "Metric", "heading": "生产构建", "source": "telemetry.acme", "local_id": "daily_builds", "params": {"env": "prod"}, "actions": ["read"]},
        {"id": "builds-staging", "type": "Metric", "heading": "预发构建", "capability_id": "acme.telemetry:projection:daily_builds", "params": {"env": "staging"}, "actions": ["read"]},
    ],
    "pin_to_overview": ["builds-prod"],
}


def test_a2_generic_provider_preview_publish_viewref_and_contracts(tmp_path: Path):
    provider = AcmeProvider()
    env = _acme_env(tmp_path, provider)
    writer = env.principals["write"]
    reader = _acme_reader()

    preview = env.builder.preview(ACME_SPEC, writer)
    assert preview["ok"] is True
    assert preview["overview_diff"] == ["pin_to_overview:builds-prod->ref_builds_app_builds_prod"]
    assert "acme.telemetry:projection:daily_builds" in preview["datasets_reused"]
    assert "telemetry.acme:read" in preview["permissions_required"]
    caps = {c["view_id"]: c for c in preview["reused_capabilities"]}
    assert set(caps) == {"builds-prod", "builds-staging"}
    assert caps["builds-prod"]["unit"] == "builds"
    assert caps["builds-prod"]["time_window"] == "today"
    assert caps["builds-prod"]["scope"] == "workspace"
    assert caps["builds-prod"]["timezone"] == "Asia/Shanghai"
    assert caps["builds-prod"]["params"] == {"env": "prod"}
    assert caps["builds-staging"]["params"] == {"env": "staging"}
    assert caps["builds-prod"]["allowed_actions"] == ["describe", "read"]
    assert preview["writes"] == [{"view_id": "open-tasks", "source": "dataset.daily_tasks", "actions": ["update"]}]
    assert not (env.pages.pages_dir / "builds-app").exists()

    # Realtime value changes never change the stable contract digest.
    provider.values["prod"] = 21
    pub = env.builder.publish(preview["plan_id"], "a2-acme-pub-1", writer)
    assert pub["ok"] is True
    assert set(pub["affected_pages"]) == {"builds-app", "overview"}

    app_doc = json.loads((env.pages.pages_dir / "builds-app" / "app.json").read_text(encoding="utf-8"))
    views = {v["id"]: v for v in app_doc["views"]}
    assert views["builds-prod"]["source_kind"] == "provider"
    assert views["builds-prod"]["capability_id"] == "acme.telemetry:projection:daily_builds"
    assert views["builds-prod"]["params"] == {"env": "prod"}
    assert views["builds-prod"]["card_def"] == "acme.telemetry:Metric:daily_builds"
    page_doc = json.loads((env.pages.pages_dir / "builds-app" / "page.json").read_text(encoding="utf-8"))
    comps = {c["id"]: c["props"] for c in page_doc["components"]}
    assert comps["builds-prod"]["providerResource"] == "telemetry.acme"
    assert comps["builds-prod"]["capabilityId"] == "acme.telemetry:projection:daily_builds"
    assert comps["builds-prod"]["localId"] == "daily_builds"
    assert comps["builds-prod"]["params"] == {"env": "prod"}
    assert comps["builds-prod"]["sourceLabel"] == "Acme CI"
    assert "projection" not in comps["builds-prod"]

    vprod = env.builder.resolve_view_ref("builds-app", "builds-prod", reader, now_ts=FROZEN_NOW_TS)
    assert vprod["metric"]["value"] == 21
    assert vprod["metric"]["unit"] == "builds"
    assert vprod["metric"]["time_window"] == "today"
    assert vprod["metric"]["status"] == "ready"
    assert vprod["capability_id"] == "acme.telemetry:projection:daily_builds"
    vstaging = env.builder.resolve_view_ref("builds-app", "builds-staging", reader, now_ts=FROZEN_NOW_TS)
    assert vstaging["metric"]["value"] == 6
    assert vstaging["params"] == {"env": "staging"}
    disc = env.builder.discover(reader, app_id="builds-app", now_ts=FROZEN_NOW_TS)
    assert {v["id"]: v["compatibility"] for v in disc["views"]}["builds-prod"] == "compatible"

    # Unsupported component / write action / revoked principal are rejected.
    def _fresh(base: Dict[str, Any], new_id: str) -> Dict[str, Any]:
        return {**base, "id": new_id, "route": "/" + new_id}
    with pytest.raises(BuilderError) as bad_comp:
        env.builder.preview(_fresh({**ACME_SPEC, "views": [{"id": "b", "type": "TaskList", "capability_id": "acme.telemetry:projection:daily_builds"}]}, "bad-comp"), writer)
    assert bad_comp.value.reason == "incompatible_component" and bad_comp.value.status == 422
    with pytest.raises(BuilderError) as bad_action:
        env.builder.preview(_fresh({**ACME_SPEC, "views": [{"id": "b", "type": "Metric", "capability_id": "acme.telemetry:projection:daily_builds", "actions": ["update"]}]}, "bad-act"), writer)
    assert bad_action.value.reason == "invalid_action" and bad_action.value.status == 422
    with pytest.raises(BuilderError) as bad_params:
        env.builder.preview(_fresh({**ACME_SPEC, "views": [{"id": "b", "type": "Metric", "capability_id": "acme.telemetry:projection:daily_builds", "params": {"env": "qa"}}]}, "bad-param"), writer)
    assert bad_params.value.status == 422
    with pytest.raises(BuilderError) as forbidden:
        env.builder.preview(_fresh(ACME_SPEC, "no-acme"), Principal("agent:no-acme", "agent", frozenset({"read"}), frozenset({"dataset.daily_tasks"}), "bearer"))
    assert forbidden.value.reason == "forbidden" and forbidden.value.status == 403

    # Publish rechecks the provider contract; changing marker/version between preview and publish fails atomically.
    plan_c = env.builder.preview(_fresh(ACME_SPEC, "builds-c"), writer)
    provider.marker = "v2"
    with pytest.raises(BuilderError) as conflict:
        env.builder.publish(plan_c["plan_id"], "a2-acme-conflict", writer)
    assert conflict.value.status == 409
    assert not (env.pages.pages_dir / "builds-c").exists()
    provider.marker = "v1"
    # Changing the declaration contract version after publish gives incompatible_version, never silent rebind.
    provider.contract_version = "2.0.0"
    with pytest.raises(BuilderError) as ver_exc:
        env.builder.resolve_view_ref("builds-app", "builds-prod", reader, now_ts=FROZEN_NOW_TS)
    assert ver_exc.value.status == 409
    assert ver_exc.value.details.get("preserved_source") == "telemetry.acme"
    provider.contract_version = "1.0.0"
    # Unregistering removes the provider without rebinding to another source.
    env.builder.provider_registry.unregister("acme.telemetry")
    with pytest.raises(BuilderError) as gone:
        env.builder.resolve_view_ref("builds-app", "builds-prod", reader, now_ts=FROZEN_NOW_TS)
    assert gone.value.reason == "source_unavailable" and gone.value.status == 404
    assert gone.value.details.get("preserved_source") == "telemetry.acme"


def _frozen_usage_patches():
    return (
        patch("loomind_bench.core.business_ops.observability.time.time", return_value=FROZEN_NOW_TS),
        patch("loomind_bench.core.connections.time.time", return_value=FROZEN_NOW_TS),
    )


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def test_a2_usage_single_metric_reads_and_legacy_compat(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=True)
    reader = env.principals["agent_ro"]
    ops = OperationService(env.db, env.pages)
    p1, p2 = _frozen_usage_patches()
    with p1, p2:
        # One read returns only the requested metric, not the full snapshot/history.
        today = ops.execute("usage", {"operation": "read", "data": {"capability_id": "usage:projection:today_tokens"}}, reader)
        assert today["ok"] is True
        assert today["capability_id"] == "usage:projection:today_tokens"
        assert today["local_id"] == "today_tokens"
        assert today["data"]["value"] == 1200
        assert today["data"]["unit"] == "tokens"
        assert today["data"]["time_window"] == "today"
        assert today["data"]["scope"] == "workspace"
        assert "projections" not in today["data"] and "raw" not in today["data"]
        total = ops.execute("usage", {"operation": "read", "data": {"local_id": "total_tokens"}}, reader)
        assert total["data"]["value"] == 2000 and total["data"]["time_window"] == "cumulative"
        bad_window = ops.execute("usage", {"operation": "read", "data": {"local_id": "today_tokens", "params": {"window": "cumulative"}}}, reader)
        assert bad_window["ok"] is False and bad_window["status"] == 422
        unknown = ops.execute("usage", {"operation": "read", "data": {"local_id": "does_not_exist"}}, reader)
        assert unknown["ok"] is False and unknown["status"] == 404
        denied = ops.execute("usage", {"operation": "read", "data": {"capability_id": "usage:projection:today_tokens"}},
                             Principal("agent:no-usage", "agent", frozenset({"read"}), frozenset({"dataset.daily_tasks"}), "bearer"))
        assert denied["ok"] is False and denied["status"] == 403
        # Legacy whole-snapshot read remains compatible for old clients.
        legacy = ops.execute("usage", {"operation": "read"}, reader)
        assert legacy["data"]["projections"]["today_tokens"]["value"] == 1200

        # HTTP single metric vs legacy endpoint.
        async def http_exercise():
            headers = {"Authorization": "Bearer " + env.tokens["agent_ro"]}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
                single = await client.get("/api/v1/data/usage", params={"capability_id": "usage:projection:today_tokens"}, headers=headers)
                assert single.status_code == 200
                single_data = single.json()["data"]
                assert single_data["value"] == 1200 and "projections" not in single_data
                old = await client.get("/api/v1/data/usage", headers=headers)
                assert old.status_code == 200 and old.json()["data"]["projections"]["today_tokens"]["value"] == 1200
                bad = await client.get("/api/v1/data/usage", params={"local_id": "today_tokens", "params": json.dumps({"window": "cumulative"})}, headers=headers)
                assert bad.status_code == 422
                unauth = await client.get("/api/v1/data/usage", params={"capability_id": "usage:projection:today_tokens"})
                assert unauth.status_code == 401
        asyncio.run(http_exercise())

        # MCP top-level capability selector and data selector.
        tok = auth_principal_var.set(reader)
        try:
            m1 = _unwrap_mcp(asyncio.run(env.mcp.call_tool("loomind_data", {"resource_id": "usage", "operation": "read", "capability_id": "usage:projection:today_tokens"})))
            m2 = _unwrap_mcp(asyncio.run(env.mcp.call_tool("loomind_data", {"resource_id": "usage", "operation": "read", "data": {"local_id": "today_tokens"}})))
        finally:
            auth_principal_var.reset(tok)
        assert m1["data"]["value"] == 1200 and "projections" not in m1["data"]
        assert m2["data"]["value"] == 1200

        # SDK query parity.
        def _sdk_urlopen(req, timeout=15.0):
            async def _send():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as c:
                    return await c.request(req.get_method(), req.full_url.replace("http://localhost", ""), headers=dict(req.header_items()), content=req.data)
            resp = asyncio.run(_send())
            if resp.status_code >= 400:
                from urllib.error import HTTPError
                raise HTTPError(req.full_url, resp.status_code, resp.reason_phrase, resp.headers, io.BytesIO(resp.content))
            class _R:
                status = resp.status_code
                def read(self): return resp.content
                def __enter__(self): return self
                def __exit__(self, *a): return False
            return _R()
        with patch("loomind_bench.sdk.urlopen", side_effect=_sdk_urlopen):
            sdk_single = Client("http://localhost", env.tokens["agent_ro"]).data.read("usage", capability_id="usage:projection:today_tokens")
            sdk_legacy = Client("http://localhost", env.tokens["agent_ro"]).data.read("usage")
        assert sdk_single["data"]["value"] == 1200 and "projections" not in sdk_single["data"]
        assert sdk_legacy["data"]["projections"]["today_tokens"]["value"] == 1200

    # Published legacy app (old app.json/old page props) still resolves without republishing.
    legacy_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert legacy_ref["metric"]["value"] == 1200
    assert legacy_ref["metric"]["unit"] == "tokens"


def test_a2_usage_canonical_preview_value_change_disable_conflict_and_no_mix(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, publish_legacy_r2=True)
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]
    spec = {
        "id": "canon-usage",
        "label": "通用用量",
        "route": "/canon-usage",
        "purpose": "通用提供方绑定的每日用量",
        "views": [
            {"id": "today", "type": "Metric", "heading": "今日 Token", "capability_id": "usage:projection:today_tokens", "params": {"window": "today"}, "actions": ["read"]},
            {"id": "total", "type": "Metric", "heading": "累计 Token", "source": "usage", "local_id": "total_tokens", "actions": ["read"]},
        ],
        "pin_to_overview": ["today"],
    }
    preview = env.builder.preview(spec, writer)
    assert preview["ok"] is True
    caps = {c["view_id"]: c for c in preview["reused_capabilities"]}
    assert caps["today"]["capability_id"] == "usage:projection:today_tokens"
    assert caps["today"]["unit"] == "tokens" and caps["today"]["time_window"] == "today"
    assert caps["today"]["scope"] == "workspace" and caps["today"]["timezone"] == "Asia/Shanghai"
    assert caps["today"]["params"] == {"window": "today"}
    assert caps["total"]["time_window"] == "cumulative"
    assert set(preview["datasets_reused"]) == {"usage:projection:today_tokens", "usage:projection:total_tokens"}

    # Update the realtime usage value after preview: contract unchanged, publish succeeds.
    env.db.ingest_plugin(env.cfg.usage_plugin_id, {
        "generated": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai", "pc_status": "ok",
        "totals": {"tokens": 2300, "cost": 0.23},
        "days": {FROZEN_PREV_DATE: {"total": 800}, FROZEN_DATE: {"total": 1500}},
        "day_cost": {FROZEN_PREV_DATE: 0.08, FROZEN_DATE: 0.15},
    }, status="ok", report_id="a2-usage-1500", collected_at=FROZEN_NOW_ISO, data_at=FROZEN_NOW_ISO, now_ts=FROZEN_NOW_TS)
    pub = env.builder.publish(preview["plan_id"], "a2-canon-pub", writer)
    assert pub["ok"] is True
    ref_today = env.builder.resolve_view_ref("canon-usage", "today", reader, now_ts=FROZEN_NOW_TS)
    assert ref_today["metric"]["value"] == 1500 and ref_today["metric"]["time_window"] == "today"
    ref_total = env.builder.resolve_view_ref("canon-usage", "total", reader, now_ts=FROZEN_NOW_TS)
    assert ref_total["metric"]["value"] == 2300 and ref_total["metric"]["time_window"] == "cumulative"
    # Legacy page published before the value update sees 1500 as well without republish.
    old_ref = env.builder.resolve_view_ref("daily-work", "today-tokens", reader, now_ts=FROZEN_NOW_TS)
    assert old_ref["metric"]["value"] == 1500
    app_doc = json.loads((env.pages.pages_dir / "canon-usage" / "app.json").read_text(encoding="utf-8"))
    views = {v["id"]: v for v in app_doc["views"]}
    assert views["today"]["source_kind"] == "provider"
    assert views["today"]["capability_id"] == "usage:projection:today_tokens"
    page_doc = json.loads((env.pages.pages_dir / "canon-usage" / "page.json").read_text(encoding="utf-8"))
    props = {c["id"]: c["props"] for c in page_doc["components"]}
    assert props["today"]["providerResource"] == "usage" and props["today"]["capabilityId"] == "usage:projection:today_tokens"
    assert "projection" not in props["today"]

    # Disabling Usage after preview invalidates the contract at publish (409), creating nothing.
    plan_disabled = env.builder.preview({**spec, "id": "canon-usage-off", "route": "/canon-usage-off"}, writer)
    env.cfg.modules["usage"] = False
    with pytest.raises(BuilderError) as disabled_exc:
        env.builder.publish(plan_disabled["plan_id"], "a2-canon-disabled", writer)
    assert disabled_exc.value.status == 409
    assert not (env.pages.pages_dir / "canon-usage-off").exists()
    env.cfg.modules["usage"] = True

    # A view disabled after publish degrades without mixing cumulative total into today.
    env.cfg.modules["usage"] = False
    degraded = env.builder.resolve_view_ref("canon-usage", "today", reader, now_ts=FROZEN_NOW_TS)
    assert degraded["metric"]["status"] == "capability_unavailable"
    assert degraded["metric"]["reason"] == "disabled" and degraded["metric"]["value"] is None
    env.cfg.modules["usage"] = True
    recovered = env.builder.resolve_view_ref("canon-usage", "today", reader, now_ts=FROZEN_NOW_TS)
    assert recovered["metric"]["value"] == 1500


def test_a2_provider_patch_params_contract_and_rollback(tmp_path: Path):
    provider = AcmeProvider()
    env = _acme_env(tmp_path, provider)
    writer = env.principals["write"]
    reader = _acme_reader()
    spec = {
        "id": "acme-roll", "label": "构建回退", "route": "/acme-roll",
        "views": [
            {"id": "prod", "type": "Metric", "heading": "生产", "capability_id": "acme.telemetry:projection:daily_builds", "params": {"env": "prod"}, "actions": ["read"]},
        ],
        "pin_to_overview": ["prod"],
    }
    prev1 = env.builder.preview(spec, writer)
    pub1 = env.builder.publish(prev1["plan_id"], "a2-acme-v1", writer)
    assert pub1["ok"] is True

    # Patch adds a second instance and changes params; contract conflict rolls back atomically.
    patch_plan = env.builder.preview_patch("acme-roll", pub1["config_revision"], [
        {"action": "update", "target": "prod", "heading": "预发", "params": {"env": "staging"}},
        {"action": "add", "view": {"id": "prod-copy", "type": "Metric", "heading": "生产副本", "capability_id": "acme.telemetry:projection:daily_builds", "params": {"env": "prod"}, "actions": ["read"]}},
        {"action": "pin_to_overview", "target": "prod-copy"},
    ], writer)
    assert len(patch_plan["reused_capabilities"]) == 2
    provider.marker = "v2"
    with pytest.raises(BuilderError) as conflict:
        env.builder.publish(patch_plan["plan_id"], "a2-acme-patch-conflict", writer)
    assert conflict.value.status == 409
    provider.marker = "v1"
    # Preview again succeeds and params validation still guards bad input.
    with pytest.raises(BuilderError) as invalid:
        env.builder.preview_patch("acme-roll", pub1["config_revision"], [
            {"action": "update", "target": "prod", "params": {"env": "qa"}},
        ], writer)
    assert invalid.value.status == 422
    patch_plan2 = env.builder.preview_patch("acme-roll", pub1["config_revision"], [
        {"action": "update", "target": "prod", "heading": "预发", "params": {"env": "staging"}},
        {"action": "add", "view": {"id": "prod-copy", "type": "Metric", "heading": "生产副本", "capability_id": "acme.telemetry:projection:daily_builds", "params": {"env": "prod"}, "actions": ["read"]}},
        {"action": "pin_to_overview", "target": "prod-copy"},
    ], writer)
    pub2 = env.builder.publish(patch_plan2["plan_id"], "a2-acme-v2", writer)
    assert pub2["ok"] is True
    # Instances with same definition keep independent params.
    assert env.builder.resolve_view_ref("acme-roll", "prod", reader, now_ts=FROZEN_NOW_TS)["metric"]["value"] == 6
    assert env.builder.resolve_view_ref("acme-roll", "prod-copy", reader, now_ts=FROZEN_NOW_TS)["metric"]["value"] == 14

    # Realtime value change does not block rollback; declaration version change does.
    provider.values["prod"] = 33
    rb_plan = env.builder.preview_rollback("acme-roll", pub2["config_revision"], writer)
    provider.contract_version = "2.0.0"
    with pytest.raises(BuilderError) as rb_conflict:
        env.builder.publish(rb_plan["plan_id"], "a2-acme-rb-conflict", writer)
    assert rb_conflict.value.status == 409
    provider.contract_version = "1.0.0"
    rb_plan2 = env.builder.preview_rollback("acme-roll", pub2["config_revision"], writer)
    rb_pub = env.builder.publish(rb_plan2["plan_id"], "a2-acme-rb-ok", writer)
    assert rb_pub["ok"] is True
    app_after = json.loads((env.pages.pages_dir / "acme-roll" / "app.json").read_text(encoding="utf-8"))
    assert [v["id"] for v in app_after["views"]] == ["prod"]
    rolled = env.builder.resolve_view_ref("acme-roll", "prod", reader, now_ts=FROZEN_NOW_TS)
    assert rolled["metric"]["value"] == 33
    assert rolled["params"] == {"env": "prod"}
    # Dataset records are untouched by provider rollback.
    assert len(DatasetStore(env.root / "datasets").read("daily_tasks")["data"]["records"]) == 3
