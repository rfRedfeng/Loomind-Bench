"""Trusted in-process capability provider contract, registry, and auth-scoped cache (R3 A1)."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple, runtime_checkable

from loomind_bench.core.identity import Principal

API_VERSION = "1"
PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class ProviderError(Exception):
    """Structured error raised by capability providers or the provider registry."""

    def __init__(self, reason: str, status: int = 422, **details: Any):
        self.reason = reason
        self.status = status
        self.details = details
        super().__init__(details.get("message") or reason)

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "reason": self.reason, "status": self.status, **self.details}


@dataclass(frozen=True)
class ProviderContext:
    """Execution context passed to capability providers without exposing raw secrets."""

    db: Any
    datasets_dir: Path
    config: Any
    workspace_root: Path
    now_ts: Optional[float] = None
    locale: Optional[str] = None


@runtime_checkable
class CapabilityProvider(Protocol):
    """Trusted in-process provider interface for self-describing capabilities and reads."""

    plugin_id: str
    api_version: str

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Return (raw_entries, diagnostics)."""

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        """Validate and normalize invocation parameters for a capability."""

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        """Execute a deterministic read-only capability query."""

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        """Return a stable, non-volatile contract summary for binding verification."""


class CapabilityProviderRegistry:
    """In-process registry for trusted capability providers (no dynamic module loading)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._providers: Dict[str, CapabilityProvider] = {}
        self._disabled: set[str] = set()

    def register(self, provider: CapabilityProvider, *, enabled: bool = True) -> None:
        pid = getattr(provider, "plugin_id", None)
        if not isinstance(pid, str) or not PLUGIN_ID_RE.fullmatch(pid):
            raise ProviderError("invalid_plugin_id", 422, plugin_id=pid, message=f"无效提供方标识: {pid!r}")
        api_ver = str(getattr(provider, "api_version", "") or "")
        if api_ver != API_VERSION:
            raise ProviderError(
                "incompatible_api_version",
                422,
                plugin_id=pid,
                expected_api_version=API_VERSION,
                actual_api_version=api_ver,
                message=f"提供方 {pid!r} 的 api_version {api_ver!r} 不兼容（期望 {API_VERSION!r}）",
            )
        for method in ("list_capabilities", "validate_params", "read_capability", "contract_summary"):
            if not callable(getattr(provider, method, None)):
                raise ProviderError("invalid_provider", 422, plugin_id=pid, missing_method=method)
        with self._lock:
            if pid in self._providers:
                raise ProviderError("duplicate_plugin_id", 409, plugin_id=pid, message=f"重复注册提供方 {pid!r}")
            self._providers[pid] = provider
            if enabled:
                self._disabled.discard(pid)
            else:
                self._disabled.add(pid)

    def unregister(self, plugin_id: str) -> bool:
        with self._lock:
            removed = self._providers.pop(plugin_id, None) is not None
            self._disabled.discard(plugin_id)
            return removed

    def disable(self, plugin_id: str) -> None:
        with self._lock:
            if plugin_id not in self._providers:
                raise ProviderError("unknown_provider", 404, plugin_id=plugin_id)
            self._disabled.add(plugin_id)

    def enable(self, plugin_id: str) -> None:
        with self._lock:
            if plugin_id not in self._providers:
                raise ProviderError("unknown_provider", 404, plugin_id=plugin_id)
            self._disabled.discard(plugin_id)

    def is_enabled(self, plugin_id: str) -> bool:
        with self._lock:
            return plugin_id in self._providers and plugin_id not in self._disabled

    def get(self, plugin_id: str) -> Optional[CapabilityProvider]:
        with self._lock:
            return self._providers.get(plugin_id)

    def providers(self) -> List[CapabilityProvider]:
        with self._lock:
            return [self._providers[pid] for pid in sorted(self._providers)]

    def all_plugin_ids(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._providers.keys())

    def state_token(self) -> Tuple[Tuple[str, bool], ...]:
        with self._lock:
            return tuple((pid, pid not in self._disabled) for pid in sorted(self._providers))

    def find_by_resource(
        self,
        resource_id: str,
        ctx: ProviderContext,
    ) -> Optional[Tuple[CapabilityProvider, bool]]:
        """Find (provider, is_enabled) owning resource_id, isolating broken providers."""
        for provider in self.providers():
            enabled = self.is_enabled(provider.plugin_id)
            owned = getattr(provider, "owned_resources", None)
            if owned is not None:
                if resource_id in owned:
                    return provider, enabled
                continue
            try:
                entries, _ = provider.list_capabilities(ctx)
            except Exception:
                continue
            for entry in entries:
                rid = entry.get("resource_id") or (entry.get("declaration") or {}).get("resource_id")
                if rid == resource_id:
                    return provider, enabled
        return None


def _hash_value(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CapabilityBinding:
    """Resolved provider capability binding with validated params and stable contract summary."""

    provider: CapabilityProvider
    enabled: bool
    declaration: Dict[str, Any]
    entry: Dict[str, Any]
    capability_id: str
    plugin_id: str
    resource_id: str
    local_id: str
    kind: str
    object_type: str
    api_version: str
    contract_version: str
    params: Dict[str, Any]
    contract_summary: Dict[str, Any]
    availability: Dict[str, Any]
    label: str
    unit: Optional[str]
    time_window: Optional[str]
    scope: str
    source_label: str
    status_family: str
    binding_type: str
    supported_actions: List[str]
    recommended_components: List[Dict[str, Any]]


def _provider_entry_parts(entry: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str, str]:
    decl = entry.get("declaration") if isinstance(entry.get("declaration"), dict) else {}
    cap_id = str(decl.get("capability_id") or "")
    resource_id = str(entry.get("resource_id") or decl.get("resource_id") or "")
    local_id = str(decl.get("local_id") or "")
    return cap_id, decl, resource_id, local_id


def resolve_capability_binding(
    registry: CapabilityProviderRegistry,
    ctx: ProviderContext,
    *,
    capability_id: Optional[str] = None,
    resource_id: Optional[str] = None,
    local_id: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> CapabilityBinding:
    """Resolve one authorized-source binding without any provider-specific branches."""
    cap = str(capability_id).strip() if isinstance(capability_id, str) and capability_id.strip() else None
    rid = str(resource_id).strip() if isinstance(resource_id, str) and resource_id.strip() else None
    lid = str(local_id).strip() if isinstance(local_id, str) and local_id.strip() else None
    if params is not None and not isinstance(params, dict):
        raise ProviderError("validation_failed", 422, field="params", message="params 必须是对象")
    if not cap and not rid:
        raise ProviderError("validation_failed", 422, field="capability_id", message="需要 capability_id 或 resource_id")

    provider: Optional[CapabilityProvider] = None
    entry: Optional[Dict[str, Any]] = None
    if cap:
        plugin_id = cap.split(":", 1)[0]
        candidate_provider = registry.get(plugin_id)
        if candidate_provider is None:
            raise ProviderError("capability_not_found", 404, capability_id=cap, message=f"未注册的能力提供方: {plugin_id!r}")
        try:
            entries, _ = candidate_provider.list_capabilities(ctx)
        except Exception as exc:
            raise ProviderError("provider_unavailable", 503, plugin_id=plugin_id, capability_id=cap, message=str(exc)) from exc
        matches = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            item_cap, decl, item_rid, item_lid = _provider_entry_parts(item)
            if item_cap != cap:
                continue
            if rid and item_rid != rid:
                continue
            if lid and item_lid != lid:
                continue
            matches.append(item)
        if not matches:
            raise ProviderError("capability_not_found", 404, capability_id=cap, **({"resource_id": rid} if rid else {}))
        entry = matches[0]
        provider = candidate_provider
    else:
        candidates: List[Tuple[CapabilityProvider, Dict[str, Any]]] = []
        for candidate_provider in registry.providers():
            try:
                entries, _ = candidate_provider.list_capabilities(ctx)
            except Exception:
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                _cap, _decl, item_rid, item_lid = _provider_entry_parts(item)
                if item_rid != rid:
                    continue
                if lid and item_lid != lid:
                    continue
                candidates.append((candidate_provider, item))
        if not candidates:
            reason = "capability_not_found" if lid else "resource_not_found"
            raise ProviderError(reason, 404, **({"resource_id": rid} if rid else {}), **({"local_id": lid} if lid else {}))
        unique_ids = {_provider_entry_parts(item)[0] for _p, item in candidates}
        if len(unique_ids) > 1:
            raise ProviderError(
                "ambiguous_capability",
                422,
                resource_id=rid,
                candidates=sorted(unique_ids),
                message="来源资源存在多个能力，请指定 capability_id 或 local_id",
            )
        provider, entry = candidates[0]

    assert provider is not None and entry is not None
    decl = entry.get("declaration") if isinstance(entry.get("declaration"), dict) else {}
    cap_id, decl, entry_rid, local = _provider_entry_parts(entry)
    api_ver = str(decl.get("api_version") or "")
    if api_ver != API_VERSION:
        raise ProviderError(
            "incompatible_version",
            409,
            capability_id=cap_id,
            expected_api_version=API_VERSION,
            actual_api_version=api_ver,
            message=f"能力 {cap_id!r} 协议版本 {api_ver!r} 不兼容（期望 {API_VERSION!r}）",
        )
    clean_params = provider.validate_params(local, params or {}, ctx)
    if clean_params is None:
        clean_params = {}
    if not isinstance(clean_params, dict):
        clean_params = {"value": clean_params}
    contract = provider.contract_summary(local, clean_params, ctx)
    if not isinstance(contract, dict):
        raise ProviderError("invalid_provider_contract", 500, capability_id=cap_id, message="提供方契约摘要必须是对象")
    enabled = registry.is_enabled(provider.plugin_id)
    availability = dict(entry.get("availability")) if isinstance(entry.get("availability"), dict) else {}
    if not enabled:
        availability = {"status": "capability_unavailable", "reason": "disabled", "data_available": False}
    elif not availability:
        availability = {"status": "ready", "reason": "ok", "data_available": True}
    unit = contract.get("unit") or decl.get("unit")
    time_window = contract.get("time_window") or decl.get("time_window")
    scope = str(contract.get("scope") or decl.get("scope") or "workspace")
    label = str(decl.get("label") or local or cap_id)
    return CapabilityBinding(
        provider=provider,
        enabled=enabled,
        declaration=decl,
        entry=entry,
        capability_id=cap_id,
        plugin_id=str(decl.get("plugin_id") or provider.plugin_id),
        resource_id=entry_rid,
        local_id=local,
        kind=str(decl.get("kind") or ""),
        object_type=str(decl.get("object_type") or ""),
        api_version=api_ver,
        contract_version=str(decl.get("version") or ""),
        params=clean_params,
        contract_summary=contract,
        availability=availability,
        label=label,
        unit=str(unit) if unit else None,
        time_window=str(time_window) if time_window else None,
        scope=scope,
        source_label=str(decl.get("source_label") or label),
        status_family=str(decl.get("status_family") or ""),
        binding_type=str(decl.get("binding_type") or ""),
        supported_actions=[str(a) for a in (decl.get("supported_actions") or [])],
        recommended_components=list(decl.get("recommended_components") or []),
    )


def binding_contract_document(binding: CapabilityBinding) -> Dict[str, Any]:
    """Stable binding contract for digest checks; excludes realtime values and availability timestamps."""
    decl = binding.declaration
    stable = {}
    for key in (
        "capability_id", "plugin_id", "kind", "local_id", "resource_id", "api_version", "version",
        "label", "unit", "time_window", "scope", "object_type", "binding_type", "outputs", "field_roles",
    ):
        if key in decl and decl[key] is not None:
            stable[key] = decl[key]
    return {
        "declaration": stable,
        "params": binding.params,
        "provider_contract": binding.contract_summary,
    }


def binding_contract_digest(binding: CapabilityBinding) -> str:
    return _hash_value(binding_contract_document(binding))


def binding_summary(binding: CapabilityBinding, *, view_id: Optional[str] = None, actions: Optional[List[str]] = None) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "capability_id": binding.capability_id,
        "plugin_id": binding.plugin_id,
        "resource_id": binding.resource_id,
        "local_id": binding.local_id,
        "kind": binding.kind,
        "object_type": binding.object_type,
        "label": binding.label,
        "scope": binding.scope,
        "unit": binding.unit,
        "time_window": binding.time_window,
        "timezone": binding.contract_summary.get("timezone") if isinstance(binding.contract_summary, dict) else None,
        "params": dict(binding.params),
        "api_version": binding.api_version,
        "contract_version": binding.contract_version,
        "binding_type": binding.binding_type,
        "allowed_actions": list(binding.supported_actions),
        "selected_actions": list(actions or []),
        "availability": {
            "status": (binding.availability or {}).get("status"),
            "reason": (binding.availability or {}).get("reason"),
        },
    }
    if view_id is not None:
        summary["view_id"] = view_id
    if actions is not None:
        summary["writes"] = [a for a in actions if a in ("create", "update", "delete")]
    return summary


def read_capability_binding(binding: CapabilityBinding, ctx: ProviderContext) -> Dict[str, Any]:
    """Execute one capability read, or return the standardized disabled state."""
    if not binding.enabled:
        return {
            "status": "capability_unavailable",
            "reason": "disabled",
            "data_available": False,
            "value": None,
            "value_is_zero": False,
            "unit": binding.unit,
            "time_window": binding.time_window,
            "scope": binding.scope,
            "preserved_resource": binding.resource_id,
        }
    clean = binding.provider.validate_params(binding.local_id, binding.params, ctx)
    result = binding.provider.read_capability(binding.local_id, clean, ctx)
    if not isinstance(result, dict):
        raise ProviderError("invalid_provider_result", 500, capability_id=binding.capability_id, message="提供方读取结果必须是对象")
    out = dict(result)
    out.setdefault("unit", binding.unit)
    out.setdefault("time_window", binding.time_window)
    out.setdefault("scope", binding.scope)
    if "data_available" not in out:
        out["data_available"] = out.get("value") is not None
    if "status" not in out:
        out["status"] = "ready" if out["data_available"] else "data_unavailable"
    if "reason" not in out:
        out["reason"] = "ok" if out["data_available"] else "empty"
    if "value_is_zero" not in out:
        out["value_is_zero"] = bool(out.get("data_available") and out.get("value") == 0)
    return out


def principal_auth_version(principal: Principal) -> str:
    """Deterministic fingerprint of a principal's permissions and resource grants."""
    return _hash_value({
        "permissions": sorted(principal.permissions),
        "resource_grants": sorted(principal.resource_grants),
    })


def workspace_state_fingerprint(
    ctx: ProviderContext,
    registry: CapabilityProviderRegistry,
) -> str:
    """Fingerprint registry state, dataset schemas, and usage snapshot/module state."""
    schema_mtimes: List[Tuple[str, int]] = []
    if ctx.datasets_dir.is_dir() and not ctx.datasets_dir.is_symlink():
        for entry in sorted(ctx.datasets_dir.iterdir()):
            if entry.name.startswith(".") or not entry.is_dir() or entry.is_symlink():
                continue
            schema_file = entry / "schema.json"
            if schema_file.is_file():
                try:
                    schema_mtimes.append((entry.name, schema_file.stat().st_mtime_ns))
                except OSError:
                    continue

    usage_enabled = True
    usage_plugin_id = "usage-tracker"
    if ctx.config is not None:
        if hasattr(ctx.config, "module_enabled"):
            usage_enabled = bool(ctx.config.module_enabled("usage"))
        usage_plugin_id = str(getattr(ctx.config, "usage_plugin_id", "usage-tracker"))

    usage_snap_at = None
    usage_conn_status = None
    plugin_states: List[Tuple[str, Any, Any, Any]] = []
    if ctx.db is not None and hasattr(ctx.db, "list_plugin_data"):
        try:
            for pid, row in sorted(ctx.db.list_plugin_data().items()):
                if not isinstance(row, dict):
                    continue
                plugin_states.append((
                    str(pid),
                    row.get("updated_at"),
                    row.get("status"),
                    row.get("error"),
                ))
        except Exception:
            plugin_states = []
    if ctx.db is not None and hasattr(ctx.db, "get_plugin_data"):
        try:
            snap = ctx.db.get_plugin_data(usage_plugin_id)
            usage_snap_at = snap.get("updated_at") if snap else None
            conns = ctx.db.get_connections(now_ts=ctx.now_ts)
            p_health = next((p for p in conns.get("plugins", []) if p.get("plugin_id") == usage_plugin_id), None)
            usage_conn_status = (p_health.get("health"), p_health.get("report_status")) if p_health else None
        except Exception:
            pass

    return _hash_value({
        "registry": registry.state_token(),
        "schemas": schema_mtimes,
        "usage_enabled": usage_enabled,
        "usage_snap_at": usage_snap_at,
        "usage_conn": usage_conn_status,
        "plugin_states": plugin_states,
    })


class AuthorizationScopedCache:
    """Bounded cache isolated by workspace root, principal id, auth version, and state."""

    def __init__(self, max_entries: int = 128) -> None:
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        self._entries: Dict[Tuple[Any, ...], Any] = {}

    def get(
        self,
        *,
        workspace_root: Path,
        principal: Principal,
        state_fingerprint: str,
        now_ts: Optional[float] = None,
    ) -> Optional[Any]:
        key = (
            str(workspace_root.resolve()),
            principal.principal_id,
            principal_auth_version(principal),
            state_fingerprint,
            now_ts,
        )
        with self._lock:
            return self._entries.get(key)

    def set(
        self,
        *,
        workspace_root: Path,
        principal: Principal,
        state_fingerprint: str,
        now_ts: Optional[float] = None,
        value: Any,
    ) -> None:
        key = (
            str(workspace_root.resolve()),
            principal.principal_id,
            principal_auth_version(principal),
            state_fingerprint,
            now_ts,
        )
        with self._lock:
            if key not in self._entries and len(self._entries) >= self._max_entries:
                oldest = next(iter(self._entries))
                self._entries.pop(oldest, None)
            self._entries[key] = value

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def default_provider_registry(
    extra_providers: Optional[Sequence[CapabilityProvider]] = None,
) -> CapabilityProviderRegistry:
    """Build the default trusted registry with built-in adapters plus optional extras."""
    from loomind_bench.core.capabilities import DatasetCapabilityAdapter, UsageCapabilityAdapter
    from loomind_bench.core.git_provider import GitTrackerCapabilityProvider

    registry = CapabilityProviderRegistry()
    registry.register(DatasetCapabilityAdapter())
    registry.register(UsageCapabilityAdapter())
    registry.register(GitTrackerCapabilityProvider())
    for provider in extra_providers or ():
        registry.register(provider)
    return registry
