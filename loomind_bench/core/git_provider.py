"""Trusted read-only capability provider for git-tracker daily commit metrics."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from loomind_bench.core.providers import API_VERSION, ProviderContext, ProviderError

PLUGIN_ID = "git-tracker"
CAPABILITY_VERSION = "1.0.0"
UNIT = "commits"
TIME_WINDOW = "today"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LOCAL_PREFIX = "commits_today."


def _local_id(slug: str) -> str:
    return LOCAL_PREFIX + slug


def _resource_id(slug: str) -> str:
    return "git." + slug


def _capability_id(slug: str) -> str:
    return f"{PLUGIN_ID}:projection:{_local_id(slug)}"


def _slug_from_local(local_id: str) -> str:
    if not isinstance(local_id, str) or not local_id.startswith(LOCAL_PREFIX):
        raise ProviderError("capability_not_found", 404, capability_id=f"{PLUGIN_ID}:projection:{local_id}")
    slug = local_id[len(LOCAL_PREFIX):]
    if not SLUG_RE.fullmatch(slug):
        raise ProviderError("capability_not_found", 404, capability_id=f"{PLUGIN_ID}:projection:{local_id}")
    return slug


class GitTrackerCapabilityProvider:
    """Expose one read-only daily commit projection per authorized repository."""

    plugin_id = PLUGIN_ID
    api_version = API_VERSION

    @staticmethod
    def _snapshot(ctx: ProviderContext) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        db = ctx.db
        if db is None or not hasattr(db, "get_plugin_data"):
            return None, {}
        try:
            data = db.get_plugin_data(PLUGIN_ID)
        except Exception:
            return None, {}
        if not isinstance(data, dict):
            return None, {}
        payload = data.get("payload")
        projects = payload.get("projects") if isinstance(payload, dict) else None
        return data, projects if isinstance(projects, dict) else {}

    def _project(self, local_id: str, ctx: ProviderContext) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any], str]:
        slug = _slug_from_local(local_id)
        snapshot, projects = self._snapshot(ctx)
        block = projects.get(slug)
        if not isinstance(block, dict):
            raise ProviderError("capability_not_found", 404, capability_id=_capability_id(slug),
                                message=f"Git 仓库 {slug!r} 当前没有可用快照")
        return snapshot, block, slug

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        snapshot, projects = self._snapshot(ctx)
        if snapshot is None:
            return [], []
        entries: List[Dict[str, Any]] = []
        for slug in sorted(projects):
            if not SLUG_RE.fullmatch(slug):
                continue
            block = projects.get(slug)
            if not isinstance(block, dict):
                continue
            metric = block.get("commits_today") if isinstance(block.get("commits_today"), dict) else None
            value = metric.get("value") if metric else None
            available = bool(metric and metric.get("status") == "ready" and isinstance(value, (int, float)) and not isinstance(value, bool))
            if available:
                availability = {
                    "status": "ready",
                    "reason": str(metric.get("reason") or "ok"),
                    "data_available": True,
                    "value_is_zero": value == 0,
                    "date": metric.get("date"),
                    "timezone": metric.get("timezone"),
                    "updated_at": snapshot.get("updated_at"),
                }
            elif metric is not None:
                availability = {
                    "status": str(metric.get("status") or "data_unavailable"),
                    "reason": str(metric.get("reason") or "unavailable"),
                    "data_available": False,
                    "value_is_zero": False,
                    "date": metric.get("date"),
                    "timezone": metric.get("timezone"),
                    "updated_at": snapshot.get("updated_at"),
                }
            else:
                availability = {
                    "status": "data_unavailable",
                    "reason": "missing_today_metric",
                    "data_available": False,
                    "value_is_zero": False,
                    "date": None,
                    "timezone": None,
                    "updated_at": snapshot.get("updated_at"),
                }
            cap_id = _capability_id(slug)
            resource = _resource_id(slug)
            branch = metric.get("branch") if metric else block.get("branch")
            timezone = metric.get("timezone") if metric else None
            declaration = {
                "capability_id": cap_id,
                "plugin_id": PLUGIN_ID,
                "kind": "projection",
                "local_id": _local_id(slug),
                "source_instance_id": PLUGIN_ID,
                "resource_id": resource,
                "api_version": API_VERSION,
                "version": CAPABILITY_VERSION,
                "label": f"{slug} 今日提交数",
                "content_summary": "只读投影：配置时区自然日内、选定分支可达的提交总数（按提交时间统计，不含路径、远端凭据、作者邮箱或提交正文）。",
                "object_type": "metric_projection",
                "fields": [{"id": "value", "type": "number", "unit": UNIT}],
                "field_roles": {"value": "value"},
                "unit": UNIT,
                "time_window": TIME_WINDOW,
                "scope": "repository",
                "source_label": "Git 提交",
                "timezone": timezone,
                "inputs": {},
                "outputs": {"type": "scalar_metric", "unit": UNIT, "time_window": TIME_WINDOW},
                "binding_type": "read_only_projection",
                "supported_actions": ["describe", "read"],
                "entrypoints": {
                    "read": {
                        "tool": "loomind_data",
                        "resource_id": resource,
                        "operation": "read",
                        "data": {"capability_id": cap_id},
                    }
                },
                "recommended_components": [
                    {"component": "Metric", "displayable": True, "interactive": False, "binding_status": "supported", "required_actions": ["read"]}
                ],
                "metadata_trust": "data_only",
            }
            entries.append({
                "declaration": declaration,
                "availability": availability,
                "resource_id": resource,
                "write_actions": frozenset(),
            })
        return entries, []

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        _slug_from_local(local_id)
        if params is None:
            return {}
        if not isinstance(params, dict):
            raise ProviderError("validation_failed", 422, field="params", message="params 必须是对象")
        if params:
            raise ProviderError("validation_failed", 422, fields=sorted(params), message="该仓库指标不接受额外参数")
        return {}

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        self.validate_params(local_id, params, ctx)
        _snapshot, block, slug = self._project(local_id, ctx)
        metric = block.get("commits_today") if isinstance(block.get("commits_today"), dict) else None
        return {
            "capability_id": _capability_id(slug),
            "plugin_id": PLUGIN_ID,
            "resource_id": _resource_id(slug),
            "api_version": API_VERSION,
            "version": CAPABILITY_VERSION,
            "unit": UNIT,
            "time_window": TIME_WINDOW,
            "scope": "repository",
            "timezone": metric.get("timezone") if metric else None,
            "branch": metric.get("branch") if metric else None,
            "commit_time": (metric.get("commit_time") if metric else None) or "committer",
            "reachable_scope": (metric.get("reachable_scope") if metric else None) or "branch",
            "params": {},
        }

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        self.validate_params(local_id, params, ctx)
        snapshot, block, slug = self._project(local_id, ctx)
        metric = block.get("commits_today") if isinstance(block.get("commits_today"), dict) else None
        base = {
            "unit": UNIT,
            "time_window": TIME_WINDOW,
            "scope": "repository",
            "updated_at": snapshot.get("updated_at") if isinstance(snapshot, dict) else None,
        }
        if metric is None:
            return {
                **base,
                "status": "data_unavailable",
                "reason": "missing_today_metric",
                "data_available": False,
                "value": None,
                "value_is_zero": False,
                "timezone": None,
                "date": None,
                "branch": block.get("branch"),
            }
        value = metric.get("value")
        numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
        available = metric.get("status") == "ready" and numeric
        status = "ready" if available else (str(metric.get("status")) if metric.get("status") in ("data_unavailable", "capability_unavailable") else "data_unavailable")
        reason = str(metric.get("reason") or ("ok" if available else ("invalid_value" if metric.get("status") == "ready" else "unavailable")))
        return {
            **base,
            "status": status,
            "reason": reason,
            "data_available": available,
            "value": value if available else None,
            "value_is_zero": bool(available and value == 0),
            "timezone": metric.get("timezone"),
            "date": metric.get("date"),
            "branch": metric.get("branch"),
            "commit_time": metric.get("commit_time") or "committer",
            "reachable_scope": metric.get("reachable_scope") or "branch",
        }
