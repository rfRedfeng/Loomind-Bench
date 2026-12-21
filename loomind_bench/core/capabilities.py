"""Purely programmatic, plugin self-describing capability catalog (R2a)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loomind_bench.core.business_ops.observability import usage_snapshot
from loomind_bench.core.component_registry import ComponentRegistry
from loomind_bench.core.datasets import (
    DATASET_ID_RE,
    DatasetError,
    DatasetStore,
)
from loomind_bench.core.identity import Principal
from loomind_bench.core.providers import (
    API_VERSION,
    AuthorizationScopedCache,
    CapabilityProvider,
    CapabilityProviderRegistry,
    ProviderContext,
    ProviderError,
    default_provider_registry,
    workspace_state_fingerprint,
)

SUPPORTED_BINDING_TYPES = frozenset({"dataset_record", "read_only_projection", "resource_operation"})
DEFAULT_KNOWN_PLUGIN_IDS = frozenset({"core.datasets", "usage"})

DEFAULT_DISCOVER_LIMIT = 10
MAX_DISCOVER_LIMIT = 50
DEFAULT_DISCOVER_MAX_BYTES = 8192
MIN_DISCOVER_MAX_BYTES = 512
MAX_DISCOVER_MAX_BYTES = 32768

# Field -> Existing Source -> Gap mapping (R2a A1)
FIELD_GAP_MAPPING: Tuple[Dict[str, str], ...] = (
    {
        "field": "capability_id / plugin_id / kind / local_id",
        "existing_source": "resources.py id / datasets.py dataset_id",
        "gap": "Unified <plugin_id>:<kind>:<local_id> key separated from source_instance_id",
    },
    {
        "field": "object_type / field_roles",
        "existing_source": "datasets.py schema.fields[].role",
        "gap": "Unambiguous role derivation (e.g. title+completed -> task_collection vs record_collection)",
    },
    {
        "field": "content_summary / entrypoints / unit / time_window / scope / timezone",
        "existing_source": "None (not derivable from raw schema)",
        "gap": "Self-describing content & tool invocation contract supplied by trusted adapters",
    },
    {
        "field": "authorization vs availability",
        "existing_source": "Principal.allows + observability.usage_snapshot",
        "gap": "Explicit separation of declaration, authorization, and runtime availability",
    },
    {
        "field": "recommended_components / binding_status",
        "existing_source": "builder.FUNCTIONAL_COMPONENTS + ComponentRegistry",
        "gap": "Contract compatibility check and pending_r2c marker for cross-source projections",
    },
)


def _safe_text(value: Any, max_len: int = 160) -> str:
    txt = str(value or "").strip()
    if len(txt) > max_len:
        return txt[: max_len - 1] + "…"
    return txt


def _utf8_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _resolve_role_unambiguous(fields: List[Dict[str, Any]], role: str, expected_type: str) -> Optional[str]:
    by_role = [f["id"] for f in fields if f.get("role") == role and f.get("type") == expected_type and not f.get("archived")]
    if len(by_role) == 1:
        return by_role[0]
    if len(by_role) > 1:
        return None
    by_type = [f["id"] for f in fields if f.get("type") == expected_type and not f.get("archived")]
    if len(by_type) == 1:
        return by_type[0]
    return None


def validate_capability_declaration(
    decl: Dict[str, Any],
    *,
    known_plugins: frozenset[str] = DEFAULT_KNOWN_PLUGIN_IDS,
    known_components: Optional[frozenset[str]] = None,
    seen_ids: Optional[set[str]] = None,
) -> List[Dict[str, str]]:
    """Validate a capability declaration without blocking other valid sources."""
    errors: List[Dict[str, str]] = []
    if not isinstance(decl, dict):
        return [{"code": "invalid_declaration", "message": "declaration must be an object"}]

    cap_id = decl.get("capability_id")
    if not isinstance(cap_id, str) or not re.fullmatch(r"[a-z0-9._-]+:[a-z0-9_-]+:[a-z0-9._-]+", cap_id):
        errors.append({"code": "invalid_capability_id", "message": f"invalid capability_id: {cap_id!r}"})
    elif seen_ids is not None:
        if cap_id in seen_ids:
            errors.append({"code": "duplicate_capability_id", "message": f"duplicate capability_id: {cap_id}"})
        else:
            seen_ids.add(cap_id)

    plugin_id = decl.get("plugin_id")
    if not isinstance(plugin_id, str) or not plugin_id.strip():
        errors.append({"code": "missing_provider", "message": "plugin_id is required"})
    elif plugin_id not in known_plugins:
        errors.append({"code": "unknown_provider", "message": f"unknown plugin_id: {plugin_id!r}"})

    if str(decl.get("api_version") or "") != API_VERSION:
        errors.append({"code": "incompatible_api_version", "message": f"unsupported api_version: {decl.get('api_version')!r}"})

    version = decl.get("version")
    if version is None or (isinstance(version, str) and not version.strip()):
        errors.append({"code": "invalid_version", "message": "version is required"})

    binding_type = decl.get("binding_type")
    if binding_type not in SUPPORTED_BINDING_TYPES:
        errors.append({"code": "invalid_binding_type", "message": f"unsupported binding_type: {binding_type!r}"})

    inputs = decl.get("inputs")
    outputs = decl.get("outputs")
    if not isinstance(inputs, dict) or not isinstance(outputs, dict) or not outputs:
        errors.append({"code": "invalid_io_contract", "message": "inputs must be dict and outputs must be non-empty dict"})

    recs = decl.get("recommended_components")
    if not isinstance(recs, list):
        errors.append({"code": "invalid_components", "message": "recommended_components must be a list"})
    else:
        for rec in recs:
            cid = rec.get("component") if isinstance(rec, dict) else None
            if not isinstance(cid, str) or (known_components is not None and cid not in known_components):
                errors.append({"code": "unknown_component", "message": f"unknown component: {cid!r}"})

    return errors


class DatasetCapabilityAdapter:
    """Trusted adapter deriving self-describing declarations from File-First datasets."""

    plugin_id = "core.datasets"
    api_version = API_VERSION

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        return self.collect(ctx.datasets_dir)

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        if params is None:
            return {}
        if not isinstance(params, dict):
            raise ProviderError("validation_failed", 422, field="params", message="params 必须是对象")
        return dict(params)

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        store = DatasetStore(ctx.datasets_dir)
        try:
            return store.read(local_id, **clean)
        except DatasetError as exc:
            raise ProviderError(exc.reason, exc.status, **exc.details) from exc

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        store = DatasetStore(ctx.datasets_dir)
        try:
            desc = store.describe(local_id)
        except DatasetError as exc:
            raise ProviderError(exc.reason, exc.status, **exc.details) from exc
        return {
            "capability_id": f"{self.plugin_id}:dataset:{local_id}",
            "api_version": self.api_version,
            "version": str(desc.get("version") or 1),
            "fields": desc.get("fields") or [],
        }

    def collect(self, datasets_dir: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        if not datasets_dir.exists() or datasets_dir.is_symlink():
            return [], []
        store = DatasetStore(datasets_dir)
        entries: List[Dict[str, Any]] = []
        diagnostics: List[Dict[str, Any]] = []

        for d in sorted(datasets_dir.iterdir()):
            if d.name.startswith(".") or not d.is_dir() or d.is_symlink():
                continue
            if not (d / "schema.json").is_file() or not DATASET_ID_RE.fullmatch(d.name):
                continue
            try:
                desc = store.describe(d.name)
            except DatasetError as exc:
                diagnostics.append({
                    "source": d.name,
                    "resource_id": f"dataset.{d.name}",
                    "code": exc.reason,
                    "message": str(exc),
                })
                continue
            entries.append(self._build_entry(desc))
        return entries, diagnostics

    def _build_entry(self, desc: Dict[str, Any]) -> Dict[str, Any]:
        dataset_id = desc["dataset_id"]
        resource_id = desc["id"]
        fields = [
            {
                key: f[key]
                for key in (
                    "id", "type", "role", "label", "unit", "required",
                    "options", "default", "maxLength", "ref_target",
                )
                if key in f
            }
            for f in desc.get("fields", [])
            if not f.get("archived")
        ]
        title_field = _resolve_role_unambiguous(fields, "title", "text")
        completed_field = _resolve_role_unambiguous(fields, "completed", "boolean")
        has_enum = any(f.get("type") == "enum" for f in fields)
        has_body = any(f.get("type") == "markdown" or f.get("role") == "body" for f in fields)

        is_task = title_field is not None and completed_field is not None
        object_type = "task_collection" if is_task else "record_collection"

        field_roles: Dict[str, str] = {}
        if title_field:
            field_roles["title"] = title_field
        if completed_field:
            field_roles["completed"] = completed_field

        recs: List[Dict[str, Any]] = []
        if is_task:
            recs.append({
                "component": "TaskList",
                "displayable": True,
                "interactive": True,
                "binding_status": "supported",
                "required_actions": ["create", "update", "delete"],
                "role_bindings": {"title": title_field, "completed": completed_field},
            })
        if has_body and title_field:
            recs.append({
                "component": "MasterDetail",
                "displayable": True,
                "interactive": True,
                "binding_status": "supported",
                "required_actions": ["create", "update", "delete"],
            })
        if has_enum:
            recs.append({
                "component": "KanbanBoard",
                "displayable": True,
                "interactive": True,
                "binding_status": "supported",
                "required_actions": ["create", "update", "delete"],
            })
        recs.append({
            "component": "RecordTable",
            "displayable": True,
            "interactive": True,
            "binding_status": "supported",
            "required_actions": ["create", "update", "delete"],
        })
        recs.append({
            "component": "Metric",
            "displayable": True,
            "interactive": False,
            "binding_status": "supported",
            "required_actions": ["aggregate"],
        })

        label = _safe_text(desc.get("label") or dataset_id, 80)
        field_desc = ", ".join(
            f"{f.get('label') or f['id']}({f['id']}:{f['type']}"
            f"{',' + f['unit'] if f.get('unit') else ''})"
            for f in fields[:6]
        )
        if len(fields) > 6:
            field_desc += ", …"
        if is_task:
            content_summary = f"{label}：任务集合（含标题与布尔完成状态），支持查看、筛选、聚合与勾选更新；字段[{field_desc}]。"
        else:
            content_summary = f"{label}：结构化记录表（无完成状态字段，不可作可勾选任务列表），字段[{field_desc}]。"

        entrypoints = {
            "read": {
                "tool": "loomind_data",
                "resource_id": resource_id,
                "operation": "read",
            },
            "compact_read": {
                "tool": "loomind_data",
                "resource_id": resource_id,
                "operation": "read",
                "data": {"view": "compact"},
            },
            "relations": {
                "tool": "loomind_data",
                "resource_id": resource_id,
                "operation": "relations",
            },
            "aggregate": {
                "tool": "loomind_data",
                "resource_id": resource_id,
                "operation": "aggregate",
            },
            "write": {
                "tool": "loomind_data",
                "resource_id": resource_id,
                "operations": [op for op in desc.get("operations") or [] if op in ("create", "update", "delete")],
            },
        }

        declaration = {
            "capability_id": f"{self.plugin_id}:dataset:{dataset_id}",
            "plugin_id": self.plugin_id,
            "kind": "dataset",
            "local_id": dataset_id,
            "source_instance_id": dataset_id,
            "resource_id": resource_id,
            "api_version": API_VERSION,
            "version": str(desc.get("version") or 1),
            "label": label,
            "content_summary": _safe_text(content_summary, 160),
            "object_type": object_type,
            "fields": fields,
            "field_roles": field_roles,
            "unit": None,
            "time_window": None,
            "scope": "workspace",
            "inputs": {"filter": "object", "sort": "array", "q": "string"},
            "outputs": {"type": "records", "storage_kind": desc.get("storage_kind", "records")},
            "binding_type": "dataset_record",
            "supported_actions": list(desc.get("operations") or []),
            "entrypoints": entrypoints,
            "recommended_components": recs,
            "metadata_trust": "data_only",
        }
        availability = {
            "status": "ready",
            "reason": "ok",
            "data_available": True,
        }
        return {
            "declaration": declaration,
            "availability": availability,
            "resource_id": resource_id,
            "write_actions": frozenset({"create", "update", "delete"}),
        }


class UsageCapabilityAdapter:
    """Trusted adapter exposing self-describing read-only Usage projections."""

    plugin_id = "usage"
    api_version = API_VERSION
    owned_resources = frozenset({"usage"})

    def list_capabilities(self, ctx: ProviderContext) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        return self.collect(ctx.db, now_ts=ctx.now_ts), []

    def validate_params(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        expected_time_window = {
            "today_tokens": "today",
            "total_tokens": "cumulative",
            "today_cost": "today",
        }.get(local_id)
        if expected_time_window is None:
            raise ProviderError("capability_not_found", 404, capability_id=f"{self.plugin_id}:projection:{local_id}")
        if params is None:
            return {}
        if not isinstance(params, dict):
            raise ProviderError("validation_failed", 422, field="params", message="params 必须是对象")
        unknown = sorted(set(params.keys()) - {"window"})
        if unknown:
            raise ProviderError("validation_failed", 422, fields=unknown, message=f"未知参数 {unknown}")
        clean: Dict[str, Any] = {}
        if "window" in params and params["window"] is not None:
            if not isinstance(params["window"], str) or params["window"] != expected_time_window:
                raise ProviderError(
                    "validation_failed",
                    422,
                    field="params.window",
                    expected=expected_time_window,
                    actual=params["window"],
                    message=f"{local_id} 的 window 必须为 {expected_time_window!r}，不能混用时间口径",
                )
            clean["window"] = expected_time_window
        return clean

    def read_capability(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        self.validate_params(local_id, params, ctx)
        snap = usage_snapshot(ctx.db, locale=ctx.locale, now_ts=ctx.now_ts)
        proj = dict((snap.get("projections") or {}).get(local_id) or {})
        return {"projection": local_id, "snapshot_at": snap.get("snapshot_at"), **proj}

    def contract_summary(self, local_id: str, params: Optional[Dict[str, Any]], ctx: ProviderContext) -> Dict[str, Any]:
        clean = self.validate_params(local_id, params, ctx)
        cfg = ctx.config
        module_enabled = bool(cfg.module_enabled("usage")) if cfg is not None and hasattr(cfg, "module_enabled") else True
        meta = {
            "today_tokens": ("tokens", "today"),
            "total_tokens": ("tokens", "cumulative"),
            "today_cost": ("USD", "today"),
        }[local_id]
        return {
            "capability_id": f"{self.plugin_id}:projection:{local_id}",
            "plugin_id": self.plugin_id,
            "resource_id": "usage",
            "api_version": self.api_version,
            "version": "1.0.0",
            "unit": meta[0],
            "time_window": meta[1],
            "scope": "workspace",
            "timezone": (cfg.display_time_zone if cfg is not None and str(getattr(cfg, "display_time_zone", "") or "").strip() else None),
            "module_enabled": module_enabled,
            "params": clean,
        }

    def collect(self, db: Any, *, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        snap = usage_snapshot(db, now_ts=now_ts)
        projections = snap.get("projections") or {}
        source_instance = str(snap.get("plugin_id") or "usage-tracker")

        specs = (
            {
                "local_id": "today_tokens",
                "proj_key": "today_tokens",
                "label": "今日 Token 用量",
                "content_summary": "只读指标：当天自然日 Token 消耗量（unit=tokens, time_window=today, 非累计/非费用）。",
                "unit": "tokens",
                "time_window": "today",
            },
            {
                "local_id": "total_tokens",
                "proj_key": "total_tokens",
                "label": "累计 Token 用量",
                "content_summary": "只读指标：快照累计 Token 总消耗量（unit=tokens, time_window=cumulative, 非今日单日）。",
                "unit": "tokens",
                "time_window": "cumulative",
            },
            {
                "local_id": "today_cost",
                "proj_key": "today_cost",
                "label": "今日费用",
                "content_summary": "只读指标：当天自然日费用金额（unit=USD, time_window=today, 非 Token 数）。",
                "unit": "USD",
                "time_window": "today",
            },
        )

        entries: List[Dict[str, Any]] = []
        for spec in specs:
            proj = dict(projections.get(spec["proj_key"]) or {})
            declaration = {
                "capability_id": f"{self.plugin_id}:projection:{spec['local_id']}",
                "plugin_id": self.plugin_id,
                "kind": "projection",
                "local_id": spec["local_id"],
                "source_instance_id": source_instance,
                "resource_id": "usage",
                "api_version": API_VERSION,
                "version": "1.0.0",
                "label": spec["label"],
                "content_summary": spec["content_summary"],
                "object_type": "metric_projection",
                "fields": [
                    {"id": "value", "type": "number", "unit": spec["unit"]},
                    {"id": "timezone", "type": "text"},
                    {"id": "updated_at", "type": "datetime"},
                ],
                "field_roles": {"value": "value"},
                "unit": spec["unit"],
                "time_window": spec["time_window"],
                "scope": proj.get("scope") or "workspace",
                "source_label": "AI 用量",
                "status_family": "usage",
                "timezone": proj.get("timezone"),
                "updated_at": proj.get("updated_at"),
                "inputs": {"window": spec["time_window"]},
                "outputs": {"type": "scalar_metric", "unit": spec["unit"], "time_window": spec["time_window"]},
                "binding_type": "read_only_projection",
                "supported_actions": ["describe", "read"],
                "entrypoints": {
                    "read": {
                        "tool": "loomind_data",
                        "resource_id": "usage",
                        "operation": "read",
                        "projection_path": f"data.projections.{spec['proj_key']}",
                    },
                    "read_capability": {
                        "tool": "loomind_data",
                        "resource_id": "usage",
                        "operation": "read",
                        "data": {"capability_id": f"{self.plugin_id}:projection:{spec['local_id']}"},
                    },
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
            availability = {
                "status": proj.get("status") or "data_unavailable",
                "reason": proj.get("reason") or "empty",
                "data_available": bool(proj.get("data_available")),
                "value_is_zero": bool(proj.get("value_is_zero")),
                "timezone": proj.get("timezone"),
                "date": proj.get("date"),
                "updated_at": proj.get("updated_at"),
                "retained_snapshot": bool(proj.get("retained_snapshot")),
                "health": proj.get("health"),
            }
            entries.append({
                "declaration": declaration,
                "availability": availability,
                "resource_id": "usage",
                "write_actions": frozenset(),
            })
        return entries


class CapabilityCatalog:
    """Authorizes, validates, filters, and serves self-describing capabilities programmatically."""

    def __init__(
        self,
        db: Any,
        datasets_dir: Path,
        *,
        registry: Optional[ComponentRegistry] = None,
        extra_declarations: Optional[Sequence[Dict[str, Any]]] = None,
        provider_registry: Optional[CapabilityProviderRegistry] = None,
        cache: Optional[AuthorizationScopedCache] = None,
    ):
        self.db = db
        self.datasets_dir = Path(datasets_dir)
        self.registry = registry or ComponentRegistry()
        self.extra_declarations = list(extra_declarations or [])
        self.provider_registry = provider_registry or default_provider_registry()
        self.cache = cache if cache is not None else AuthorizationScopedCache()

    def _known_components(self) -> frozenset[str]:
        from loomind_bench.core.builder import FUNCTIONAL_COMPONENTS

        names = set(FUNCTIONAL_COMPONENTS.keys())
        try:
            names.update(self.registry.all().keys())
        except Exception:
            pass
        return frozenset(names)

    def _authorize_entry(self, raw_entry: Dict[str, Any], principal: Principal) -> Optional[Dict[str, Any]]:
        resource_id = raw_entry["resource_id"]
        if not principal.allows("read", resource_id):
            return None

        decl = dict(raw_entry["declaration"])
        can_write = principal.allows("write", resource_id)
        write_actions = raw_entry.get("write_actions") or frozenset()
        allowed_actions = [
            op for op in decl.get("supported_actions") or []
            if op not in write_actions or can_write
        ]

        trimmed_components = []
        for comp in decl.get("recommended_components") or []:
            c_copy = dict(comp)
            if not can_write:
                c_copy["interactive"] = False
            trimmed_components.append(c_copy)
        decl["recommended_components"] = trimmed_components

        entrypoints = dict(decl.get("entrypoints") or {})
        if not can_write:
            entrypoints.pop("write", None)
        decl["entrypoints"] = entrypoints

        return {
            "capability_id": decl["capability_id"],
            "declaration": decl,
            "authorization": {
                "can_read": True,
                "can_write": can_write,
                "allowed_actions": allowed_actions,
                "can_interact": can_write and any(c.get("interactive") for c in trimmed_components),
            },
            "availability": dict(raw_entry["availability"]),
        }

    def _provider_context(self, now_ts: Optional[float] = None) -> ProviderContext:
        cfg = getattr(self.db, "config", None)
        return ProviderContext(
            db=self.db,
            datasets_dir=self.datasets_dir,
            config=cfg,
            workspace_root=self.datasets_dir.parent,
            now_ts=now_ts,
            locale=getattr(cfg, "agent_locale", None),
        )

    @staticmethod
    def _diagnostic_visible(diag: Dict[str, Any], principal: Principal) -> bool:
        rid = diag.get("resource_id")
        if isinstance(rid, str) and rid:
            return principal.allows("read", rid)
        return "*" in principal.resource_grants

    def _collect_all(self, principal: Principal, *, now_ts: Optional[float] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        ctx = self._provider_context(now_ts=now_ts)
        state_fp = workspace_state_fingerprint(ctx, self.provider_registry)
        if not self.extra_declarations:
            cached = self.cache.get(
                workspace_root=ctx.workspace_root,
                principal=principal,
                state_fingerprint=state_fp,
                now_ts=now_ts,
            )
            if cached is not None:
                return cached

        raw_entries: List[Dict[str, Any]] = []
        raw_diagnostics: List[Dict[str, Any]] = []
        for provider in self.provider_registry.providers():
            enabled = self.provider_registry.is_enabled(provider.plugin_id)
            try:
                entries, prov_diags = provider.list_capabilities(ctx)
            except Exception as exc:
                raw_diagnostics.append({
                    "plugin_id": provider.plugin_id,
                    "code": "provider_error",
                    "message": _safe_text(str(exc), 160),
                })
                continue
            for d in prov_diags:
                raw_diagnostics.append(d)
            for entry in entries:
                if not enabled:
                    e_copy = dict(entry)
                    e_copy["availability"] = {
                        "status": "capability_unavailable",
                        "reason": "disabled",
                        "data_available": False,
                        "value_is_zero": False,
                    }
                    raw_entries.append(e_copy)
                else:
                    raw_entries.append(entry)

        for extra in self.extra_declarations:
            raw_entries.append({
                "declaration": extra,
                "availability": {"status": "ready", "reason": "ok", "data_available": True},
                "resource_id": str(extra.get("resource_id") or ""),
                "write_actions": frozenset({"create", "update", "delete"}),
            })

        known_components = self._known_components()
        known_plugins = self.provider_registry.all_plugin_ids()
        seen_ids: set[str] = set()
        authorized: List[Dict[str, Any]] = []

        for entry in raw_entries:
            decl = entry.get("declaration")
            errs = validate_capability_declaration(
                decl,
                known_plugins=known_plugins,
                known_components=known_components,
                seen_ids=seen_ids,
            )
            if errs:
                raw_diagnostics.append({
                    "capability_id": decl.get("capability_id") if isinstance(decl, dict) else None,
                    "resource_id": entry.get("resource_id") or (decl.get("resource_id") if isinstance(decl, dict) else None),
                    "errors": errs,
                })
                continue
            item = self._authorize_entry(entry, principal)
            if item is not None:
                authorized.append(item)

        visible_diagnostics = [d for d in raw_diagnostics if self._diagnostic_visible(d, principal)]
        if not self.extra_declarations:
            self.cache.set(
                workspace_root=ctx.workspace_root,
                principal=principal,
                state_fingerprint=state_fp,
                now_ts=now_ts,
                value=(authorized, visible_diagnostics),
            )
        return authorized, visible_diagnostics

    def _compact_item(self, item: Dict[str, Any]) -> Dict[str, Any]:
        decl = item["declaration"]
        auth = item["authorization"]
        avail = item["availability"]
        read_ep = (decl.get("entrypoints") or {}).get("read")
        compact: Dict[str, Any] = {
            "capability_id": decl["capability_id"],
            "plugin_id": decl["plugin_id"],
            "kind": decl["kind"],
            "resource_id": decl["resource_id"],
            "label": decl["label"],
            "object_type": decl["object_type"],
            "content_summary": decl["content_summary"],
            "field_roles": decl["field_roles"],
            "allowed_actions": auth["allowed_actions"],
            "can_write": auth["can_write"],
            "components": [
                {
                    "id": c["component"],
                    "interactive": c["interactive"],
                    "binding": c["binding_status"],
                }
                for c in decl["recommended_components"]
            ],
            "read_entrypoint": read_ep,
            "availability": {
                "status": avail.get("status"),
                "reason": avail.get("reason"),
                "data_available": avail.get("data_available"),
                "value_is_zero": avail.get("value_is_zero", False),
            },
        }
        for opt_key in ("unit", "time_window", "timezone"):
            if decl.get(opt_key) is not None:
                compact[opt_key] = decl[opt_key]
        return compact

    def get_detail(self, principal: Principal, capability_id: str, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        from loomind_bench.core.builder import BuilderError

        if "write_only" in principal.permissions:
            raise BuilderError("forbidden", 403, message="只写凭据禁止调用发现接口")

        items, _ = self._collect_all(principal, now_ts=now_ts)
        found = next((i for i in items if i["capability_id"] == capability_id), None)
        if found is None:
            raise BuilderError("capability_not_found", 404, capability_id=capability_id)
        return {
            "ok": True,
            "capability": found,
            "policy": {
                "descriptions_are_data_only": True,
                "authorization_enforced_server_side": True,
                "programmatic_only": True,
                "model_used": False,
            },
        }

    def discover(
        self,
        principal: Principal,
        *,
        view: str = "catalog",
        capability_id: Optional[str] = None,
        plugin_id: Optional[str] = None,
        kind: Optional[str] = None,
        object_type: Optional[str] = None,
        component: Optional[str] = None,
        required_action: Optional[str] = None,
        required_roles: Optional[Sequence[str]] = None,
        unit: Optional[str] = None,
        time_window: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        max_bytes: Optional[int] = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        from loomind_bench.core.builder import BuilderError

        if "write_only" in principal.permissions:
            raise BuilderError("forbidden", 403, message="只写凭据禁止调用发现接口")

        if view not in ("catalog", "detail"):
            raise BuilderError("validation_failed", 422, field="view", message="view 必须是 catalog 或 detail")

        if capability_id is not None or view == "detail":
            if not capability_id:
                raise BuilderError("validation_failed", 422, field="capability_id", message="view=detail 必须提供 capability_id")
            return self.get_detail(principal, capability_id, now_ts=now_ts)

        eff_limit = DEFAULT_DISCOVER_LIMIT if limit is None else int(limit)
        eff_max_bytes = DEFAULT_DISCOVER_MAX_BYTES if max_bytes is None else int(max_bytes)
        if not (1 <= eff_limit <= MAX_DISCOVER_LIMIT):
            raise BuilderError("validation_failed", 422, field="limit", message=f"limit 必须在 1..{MAX_DISCOVER_LIMIT} 之间")
        if offset < 0:
            raise BuilderError("validation_failed", 422, field="offset", message="offset 不能为负数")
        if not (MIN_DISCOVER_MAX_BYTES <= eff_max_bytes <= MAX_DISCOVER_MAX_BYTES):
            raise BuilderError("validation_failed", 422, field="max_bytes", message=f"max_bytes 必须在 {MIN_DISCOVER_MAX_BYTES}..{MAX_DISCOVER_MAX_BYTES} 之间")

        authorized_items, diagnostics = self._collect_all(principal, now_ts=now_ts)
        req_roles = [str(r).strip() for r in (required_roles or []) if str(r).strip()]

        matched: List[Dict[str, Any]] = []
        for item in authorized_items:
            decl = item["declaration"]
            auth = item["authorization"]
            if plugin_id is not None and decl.get("plugin_id") != plugin_id:
                continue
            if kind is not None and decl.get("kind") != kind:
                continue
            if object_type is not None and decl.get("object_type") != object_type:
                continue
            if unit is not None and decl.get("unit") != unit:
                continue
            if time_window is not None and decl.get("time_window") != time_window:
                continue
            if component is not None and not any(c["component"] == component for c in decl.get("recommended_components") or []):
                continue
            if required_action is not None and required_action not in auth["allowed_actions"]:
                continue
            if req_roles and not all(r in (decl.get("field_roles") or {}) for r in req_roles):
                continue
            matched.append(item)

        matched.sort(key=lambda it: (it["declaration"]["plugin_id"], it["declaration"]["kind"], it["capability_id"]))

        total_count = len(matched)
        window = matched[offset: offset + eff_limit]

        has_filters = any(v is not None for v in (plugin_id, kind, object_type, component, required_action, unit, time_window)) or bool(req_roles)
        by_group: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for item in matched:
            decl = item["declaration"]
            by_group.setdefault((decl["kind"], decl["object_type"]), []).append(item)

        # Ambiguity is global, but options must be scoped to the current page.
        ambiguous = {key for key, group in by_group.items() if len(group) > 1} if has_filters else set()

        def response(count: int, *, brief: bool = False) -> Dict[str, Any]:
            returned = []
            options: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
            for item in window[:count]:
                decl = item["declaration"]
                compact = self._compact_item(item)
                if brief:
                    compact = {k: compact[k] for k in (
                        "capability_id", "label", "object_type", "resource_id", "allowed_actions",
                    )}
                    compact["detail_required"] = True
                returned.append(compact)
                key = (decl["kind"], decl["object_type"])
                if key in ambiguous:
                    option = {"capability_id": decl["capability_id"], "label": decl["label"]}
                    if not brief:
                        option["field_summary"] = [f"{f['id']}:{f['type']}" for f in decl["fields"]]
                        option["allowed_actions"] = item["authorization"]["allowed_actions"]
                    options.setdefault(key, []).append(option)

            more = offset + count < total_count
            return {
                "ok": True, "view": "catalog", "capabilities": returned,
                "returned_count": count, "total_count": total_count, "truncated": more,
                "continuation": {"offset": offset + count, "limit": eff_limit,
                                 "detail_hint": "传 capability_id 读取单项完整契约"} if more else None,
                "selection_required": bool(ambiguous),
                "auto_selectable": has_filters and total_count == count == 1,
                "multiple_matches": [
                    {"kind": kind, "object_type": obj, "options": entries}
                    for (kind, obj), entries in sorted(options.items())
                ],
                "diagnostics_count": len(diagnostics),
                "policy": {"descriptions_are_data_only": True, "authorization_enforced_server_side": True,
                           "programmatic_only": True, "model_used": False},
            }

        # Measure the serialized envelope, including the cursor and disambiguation.
        # Never issue a cursor pointing at the current offset.
        best = None
        for count in range(1, len(window) + 1):
            candidate = response(count)
            if _utf8_bytes(candidate) <= eff_max_bytes:
                best = candidate
            else:
                break
        if best is not None:
            return best
        minimal = response(min(1, len(window)), brief=True)
        minimum = _utf8_bytes(minimal)
        if minimum > eff_max_bytes:
            raise BuilderError("budget_too_small", 422, field="max_bytes", min_bytes=minimum,
                               message="预算不足，请增加 max_bytes 或缩小筛选范围")
        return minimal
