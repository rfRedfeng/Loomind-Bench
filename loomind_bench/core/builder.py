"""Deterministic minimal Builder: discover, side-effect-free preview, and idempotent publish."""
from __future__ import annotations

import contextlib
import copy
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from loomind_bench.core import page_editor, page_txn, regions
from loomind_bench.core.datasets import (
    DATASET_ID_RE,
    RESOURCE_PREFIX,
    DatasetError,
    DatasetStore,
    can_create_dataset,
    is_dataset_resource,
)
from loomind_bench.core.identity import Principal
from loomind_bench.core.overview_instances import (
    InstanceError,
    apply_instance_operations,
    summary_view,
)
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_runtime import BUILTIN_DIR, BUSINESS_VIEW_IDS, SYSTEM_PAGES, definitions
from loomind_bench.core.providers import (
    ProviderError,
    binding_contract_digest,
    binding_summary,
    default_provider_registry,
    read_capability_binding,
    resolve_capability_binding,
)

APP_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
SUPPORTED_CAPABILITY_API_VERSION = "1"
FORBIDDEN_DECLARATION_KEYS = frozenset({
    "x", "y", "w", "h", "desktop", "mobile", "bindings", "sql", "script", "code", "html",
})
RESERVED_ROUTE_PREFIXES = ("/api", "/mcp", "/assets", "/custom-static", "/custom-pages", "/custom-components", "/p")
RESERVED_ROUTES = frozenset({"/", "/settings", "/connections", "/login", "/healthz", "/now.json", "/llms.txt", "/llms-full.txt"})

FUNCTIONAL_COMPONENTS: Dict[str, Dict[str, Any]] = {
    "TaskList": {
        "id": "TaskList",
        "description": "任务列表：支持新建、改标题、勾选完成、重开、删除与真实统计",
        "required_roles": {"title": "text", "completed": "boolean"},
        "allowed_actions": ("create", "update", "delete"),
    },
    "MasterDetail": {
        "id": "MasterDetail",
        "description": "主从列表：支持条目选择、Markdown 长文编辑与子集合追加日志",
        "required_roles": {"title": "text"},
        "allowed_actions": ("create", "update", "delete"),
    },
    "Metric": {
        "id": "Metric",
        "description": "指标卡片：直连数据集真实聚合统计（count / ratio / sum / avg）",
        "required_roles": {},
        "allowed_actions": ("read",),
    },
    "RecordTable": {
        "id": "RecordTable",
        "description": "通用数据表：支持多字段展示、筛选、排序与行内增删改",
        "required_roles": {},
        "allowed_actions": ("create", "update", "delete"),
    },
    "KanbanBoard": {
        "id": "KanbanBoard",
        "description": "看板视图：按单选枚举字段分栏展示并流转状态",
        "required_roles": {"group": "enum"},
        "allowed_actions": ("create", "update", "delete"),
    },
    "ChartCard": {
        "id": "ChartCard",
        "description": "统计图：基于数据集 group_by 分组聚合的实时柱状图",
        "required_roles": {},
        "allowed_actions": ("read",),
    },
}

class BuilderError(Exception):
    def __init__(self, reason: str, status: int, **details: Any):
        self.reason = reason
        self.status = status
        self.details = details
        super().__init__(details.get("message") or reason)

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "reason": self.reason, "status": self.status, **self.details}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _check_forbidden_keys(node: Any, path: str = "") -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_DECLARATION_KEYS:
                raise BuilderError(
                    "invalid_declaration",
                    422,
                    field=f"{path}.{k}".lstrip("."),
                    message=f"高层声明不允许包含底层物理或脚本字段 {k!r}",
                )
            _check_forbidden_keys(v, f"{path}.{k}".lstrip("."))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _check_forbidden_keys(item, f"{path}[{idx}]")


def _writes_summary(app_views: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for view in app_views:
        actions = [a for a in (view.get("actions") or []) if a in ("create", "update", "delete")]
        if actions:
            rows.append({"view_id": view.get("id"), "source": view.get("source"), "actions": actions})
    return rows


class BuilderService:
    """Stateless compiler + stateful short-lived preview/publish coordinator."""

    def __init__(self, db: Any, page_store: Any, datasets_dir: Optional[Path] = None, provider_registry: Optional[Any] = None):
        self.db = db
        self.page_store = page_store
        self.pages_dir = Path(page_store.pages_dir)
        self.instance_dir = self.pages_dir.parent
        self.datasets_dir = Path(datasets_dir) if datasets_dir is not None else (self.instance_dir / "datasets")
        if provider_registry is None:
            provider_registry = default_provider_registry()
        self.provider_registry = provider_registry
        from loomind_bench.core.providers import AuthorizationScopedCache
        self._catalog_cache = AuthorizationScopedCache()
        self._plans_lock = threading.Lock()
        self._plans: Dict[str, Dict[str, Any]] = {}

    def _dataset_store(self) -> DatasetStore:
        return DatasetStore(self.datasets_dir)

    def _provider_context(self, now_ts: Optional[float] = None):
        from loomind_bench.core.providers import ProviderContext

        cfg = getattr(self.db, "config", None)
        return ProviderContext(
            db=self.db,
            datasets_dir=self.datasets_dir,
            config=cfg,
            workspace_root=self.instance_dir,
            now_ts=now_ts,
            locale=getattr(cfg, "agent_locale", None),
        )

    @staticmethod
    def _is_legacy_usage_view(raw_view: Dict[str, Any]) -> bool:
        """Boundary adapter for legacy usage:projection / source+projection view declarations only."""
        source = str(raw_view.get("source") or "").strip()
        projection = raw_view.get("projection")
        has_projection = isinstance(projection, str) and bool(projection.strip())
        if source == "usage" and has_projection:
            return True
        if source.startswith("usage:projection:") and raw_view.get("capability_id") is None and raw_view.get("params") is None:
            return True
        return False

    def _provider_selector(self, raw_view: Dict[str, Any]) -> Dict[str, Any]:
        """Translate either legacy or generic view declarations into provider binding selectors."""
        raw_source_val = raw_view.get("source")
        raw_source = raw_source_val.strip() if isinstance(raw_source_val, str) else ""
        explicit = raw_view.get("capability_id") if raw_view.get("capability_id") is not None else raw_view.get("capabilityId")
        if explicit is not None:
            if not isinstance(explicit, str) or not explicit.strip():
                raise BuilderError("validation_failed", 422, field="capability_id", message="capability_id 必须是非空字符串")
            explicit = explicit.strip()
        local_raw = raw_view.get("local_id") if raw_view.get("local_id") is not None else raw_view.get("localId")
        if local_raw is None:
            local_raw = raw_view.get("projection")
        if local_raw is not None and not isinstance(local_raw, str):
            raise BuilderError("validation_failed", 422, field="local_id", message="local_id 必须是字符串")
        local_id = local_raw.strip() if isinstance(local_raw, str) and local_raw.strip() else None
        params = raw_view.get("params")
        if params is not None and not isinstance(params, dict):
            raise BuilderError("validation_failed", 422, field="params", message="params 必须是对象")
        plugin_ids = self.provider_registry.all_plugin_ids()

        capability_id = explicit
        resource_id: Optional[str] = None
        if capability_id is None:
            if raw_source:
                if any(raw_source.startswith(pid + ":") for pid in plugin_ids):
                    capability_id = raw_source
                else:
                    resource_id = raw_source
        else:
            if raw_source:
                source_is_cap = any(raw_source.startswith(pid + ":") for pid in plugin_ids)
                if source_is_cap:
                    if raw_source != capability_id:
                        raise BuilderError(
                            "validation_failed", 422, field="source",
                            message="source 与 capability_id 指向不同能力",
                        )
                else:
                    resource_id = raw_source
        return {
            "capability_id": capability_id,
            "resource_id": resource_id,
            "local_id": local_id,
            "params": dict(params or {}),
        }

    def _resolve_provider_view(self, raw_view: Dict[str, Any], *, now_ts: Optional[float] = None):
        selector = self._provider_selector(raw_view)
        return resolve_capability_binding(
            self.provider_registry,
            self._provider_context(now_ts),
            capability_id=selector["capability_id"],
            resource_id=selector["resource_id"],
            local_id=selector["local_id"],
            params=selector["params"],
        )

    def _compile_provider_error(self, exc: ProviderError, *, field: Optional[str], raw_source: str) -> BuilderError:
        details = {k: v for k, v in exc.details.items() if k not in ("field", "resource")}
        if exc.reason == "incompatible_version":
            return BuilderError("incompatible_version", 409, **details)
        if exc.reason in ("validation_failed", "ambiguous_capability"):
            if field is not None:
                details.setdefault("field", field)
            return BuilderError(exc.reason, exc.status, **details)
        message = details.pop("message", f"未知数据源: {raw_source!r}")
        return BuilderError("unknown_source", 422, field=field, source=raw_source, message=message, **details)

    def _apply_provider_contract_error(self, exc: ProviderError, *, app_id: str, view_id: str, source: str) -> BuilderError:
        details = {k: v for k, v in exc.details.items() if k not in ("field", "resource")}
        provider_message = details.pop("message", None)
        if exc.reason == "incompatible_version":
            return BuilderError(
                "incompatible_version", 409, app_id=app_id, view_id=view_id,
                preserved_source=source, **({} if provider_message is None else {"message": provider_message}), **details,
            )
        if exc.reason in ("forbidden",):
            return BuilderError(
                "forbidden", 403, app_id=app_id, view_id=view_id, preserved_source=source,
                **({} if provider_message is None else {"message": provider_message}), **details,
            )
        if exc.reason in ("validation_failed", "ambiguous_capability"):
            return BuilderError(
                exc.reason, exc.status, app_id=app_id, view_id=view_id, preserved_source=source,
                **({} if provider_message is None else {"message": provider_message}), **details,
            )
        return BuilderError(
            "source_unavailable", 404, app_id=app_id, view_id=view_id,
            preserved_source=source, capability_id=details.pop("capability_id", source),
            message=provider_message or f"原数据源 {source!r} 不可用，已保留原引用", **details,
        )

    @contextlib.contextmanager
    def _builder_lock(self) -> Iterator[None]:
        self.instance_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.instance_dir / ".builder.lock"
        with lock_path.open("a+", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def discover(
        self,
        principal: Principal,
        app_id: Optional[str] = None,
        *,
        view: Optional[str] = None,
        project_slug: Optional[str] = None,
        known_revision: Optional[int] = None,
        known_authorization: Optional[str] = None,
        capability_id: Optional[str] = None,
        plugin_id: Optional[str] = None,
        kind: Optional[str] = None,
        object_type: Optional[str] = None,
        component: Optional[str] = None,
        required_action: Optional[str] = None,
        required_roles: Optional[List[str]] = None,
        unit: Optional[str] = None,
        time_window: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        max_bytes: Optional[int] = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        if "write_only" in principal.permissions:
            raise BuilderError("forbidden", 403, message="只写凭据禁止调用发现接口")
        if view in ("project", "project_compact"):
            from loomind_bench.core.project_organization import (
                OrganizationError,
                discover_project,
                resolve_project_slug,
            )
            try:
                projects = self.db.list_projects(include_children=True)
                if project_slug is not None:
                    if not isinstance(project_slug, str) or not project_slug.strip():
                        raise OrganizationError(
                            "validation_failed", 422,
                            errors=[{"path": "/project_slug", "message": "必须是非空字符串"}],
                            message="project_slug 必须是非空字符串",
                        )
                    slug = project_slug.strip()
                    project = next((p for p in projects if p.get("slug") == slug), None)
                    if project is None:
                        raise OrganizationError(
                            "project_not_found", 404,
                            project_slug=slug,
                            message=f"项目 {slug!r} 不存在",
                        )
                else:
                    slug = resolve_project_slug(
                        principal,
                        projects,
                        pages_dir=self.pages_dir,
                        datasets_dir=self.datasets_dir,
                    )
                    project = next(p for p in projects if p.get("slug") == slug)
                active_claim = None
                extra = project.get("extra")
                has_rules = isinstance(extra, dict) and extra.get("organization") is not None
                if (view == "project_compact" or not has_rules) and (
                    principal.allows("write", "projects") or principal.allows("write", f"project:{slug}")
                ):
                    with self.db._connect() as conn:
                        claim = conn.execute(
                            "SELECT principal_id, claimed_by FROM claims WHERE slug=? AND expires_at>?",
                            (slug, time.time()),
                        ).fetchone()
                    active_claim = dict(claim) if claim is not None else None
                res = discover_project(
                    project,
                    principal,
                    pages_dir=self.pages_dir,
                    datasets_dir=self.datasets_dir,
                    known_revision=known_revision,
                    known_authorization=known_authorization,
                    compact=view == "project_compact",
                    active_claim=active_claim,
                )
                if view == "project_compact" and isinstance(res, dict):
                    with self.db._connect() as conn:
                        has_wf = conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_workflows'"
                        ).fetchone()
                        if has_wf:
                            wfs = [
                                {"id": r["workflow_id"], "rev": int(r["current_revision"]), "title": (r["title"] or "")[:80]}
                                for r in conn.execute(
                                    "SELECT workflow_id, current_revision, title FROM r6_workflows "
                                    "WHERE project_slug=? ORDER BY updated_at DESC LIMIT 10",
                                    (slug,),
                                )
                            ]
                            caps = [
                                {"id": r["id"], "name": (r["name"] or "")[:80], "artifact_id": r["artifact_id"], "version": r["artifact_version"]}
                                for r in conn.execute(
                                    "SELECT id, name, artifact_id, artifact_version FROM r6_capabilities "
                                    "WHERE project_slug=? AND status='active' LIMIT 10",
                                    (slug,),
                                )
                            ]
                            if wfs or caps:
                                av_row = conn.execute(
                                    "SELECT value FROM r6_meta WHERE key='auth_version'"
                                ).fetchone()
                                res["r6"] = {
                                    "workflows": wfs,
                                    "capabilities": caps,
                                    "auth_version": str(av_row["value"]) if av_row else "1",
                                    "tools": ["loomind_workflow", "loomind_work", "loomind_register"],
                                    "bindings": ["ProjectArchitecture", "WorkflowGraph", "task_ref_field"],
                                    "start": "loomind_work plan → resume_pack → preflight → claim",
                                    "design": "loomind_workflow architecture / describe",
                                }
                return res
            except OrganizationError as exc:
                raise BuilderError(
                    exc.reason, exc.status, **exc.details, message=exc.message,
                ) from exc
        if app_id is not None:
            if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
                raise BuilderError("invalid_app_id", 422)
            path = self.pages_dir / app_id / "app.json"
            if not path.is_file():
                raise BuilderError("app_not_found", 404)
            rev = page_editor.revision(self.pages_dir, app_id)
            doc = json.loads(path.read_text(encoding="utf-8"))
            sources = {d["resource"] for d in doc.get("datasets", {}).values()}
            views = []
            for view_def in doc["views"]:
                src = str(view_def.get("source") or "")
                sources.add(src)
                if view_def.get("child_view"):
                    sources.add(view_def["child_view"]["source"])
                api_ver = str(view_def.get("api_version") or SUPPORTED_CAPABILITY_API_VERSION)
                resolved_info: Optional[Dict[str, Any]] = None
                if api_ver != SUPPORTED_CAPABILITY_API_VERSION:
                    compat = "incompatible_version"
                elif is_dataset_resource(src):
                    ds_id = src[len(RESOURCE_PREFIX):]
                    compat = "compatible" if (self.datasets_dir / ds_id / "schema.json").is_file() else "source_unavailable"
                else:
                    try:
                        binding = self._resolve_provider_view(view_def, now_ts=now_ts)
                    except ProviderError as exc:
                        compat = "incompatible_version" if exc.reason == "incompatible_version" else "source_unavailable"
                    except BuilderError:
                        compat = "source_unavailable"
                    else:
                        sources.add(binding.resource_id)
                        stored_version = str(view_def.get("contract_version") or "")
                        if stored_version and binding.contract_version and stored_version != binding.contract_version:
                            compat = "incompatible_version"
                        elif (binding.availability or {}).get("status") == "capability_unavailable":
                            compat = "capability_unavailable"
                        else:
                            compat = "compatible"
                        resolved_info = {
                            "unit": binding.unit,
                            "time_window": binding.time_window,
                            "scope": binding.scope,
                        }
                views.append({
                    "id": view_def["id"],
                    "type": view_def["type"],
                    "source": src,
                    "instance_id": view_def.get("instance_id") or view_def["id"],
                    "card_def": view_def.get("card_def"),
                    "capability_id": view_def.get("capability_id"),
                    "api_version": api_ver,
                    "compatibility": compat,
                    **(resolved_info or {}),
                })
            if any(not principal.allows("read", rid) for rid in sources):
                raise BuilderError("forbidden", 403)
            if rev != page_editor.revision(self.pages_dir, app_id):
                raise BuilderError("revision_conflict", 409)
            return {"ok": True, "app_id": app_id, "config_revision": rev, "views": views,
                    "sources": sorted(sources)}
        if app_id is None and view == "overview":
            return self.overview_summary(principal, now_ts=now_ts)
        has_r2_params = any(
            v is not None
            for v in (view, capability_id, plugin_id, kind, object_type, component, required_action, required_roles, unit, time_window, limit, max_bytes, now_ts)
        ) or offset != 0
        if has_r2_params:
            from loomind_bench.core.capabilities import CapabilityCatalog
            return CapabilityCatalog(
                self.db,
                self.datasets_dir,
                provider_registry=self.provider_registry,
                cache=self._catalog_cache,
            ).discover(
                principal,
                view=view or "catalog",
                capability_id=capability_id,
                plugin_id=plugin_id,
                kind=kind,
                object_type=object_type,
                component=component,
                required_action=required_action,
                required_roles=required_roles,
                unit=unit,
                time_window=time_window,
                limit=limit,
                offset=offset,
                max_bytes=max_bytes,
                now_ts=now_ts,
            )
        ds_store = self._dataset_store()
        datasets = [
            {
                "id": d["id"],
                "dataset_id": d["dataset_id"],
                "label": d["label"],
                "storage_kind": d["storage_kind"],
                "fields": d["fields"],
                "operations": [
                    op for op in d["operations"]
                    if op in ("describe", "read", "aggregate") or principal.allows("write", d["id"])
                ],
            }
            for d in ds_store.list_datasets()
            if principal.allows("read", d["id"])
        ]
        resources = [
            {
                "id": r["id"],
                "description": r.get("description", ""),
                "availableOperations": r.get("availableOperations", []),
            }
            for r in OperationService(self.db, self.page_store, provider_registry=self.provider_registry).definitions(principal).get("resources", [])
            if not is_dataset_resource(r["id"])
        ]
        return {
            "ok": True,
            "can_create": can_create_dataset(principal),
            "datasets": datasets,
            "resources": resources,
            "components": list(FUNCTIONAL_COMPONENTS.values()),
        }

    def _normalize_fields(self, raw_fields: Any) -> List[Dict[str, Any]]:
        if isinstance(raw_fields, dict):
            if not raw_fields:
                raise BuilderError("validation_failed", 422, field="fields", message="fields 不能为空")
            items = []
            for fid, spec in raw_fields.items():
                if isinstance(spec, str):
                    entry: Dict[str, Any] = {"id": fid, "type": spec}
                elif isinstance(spec, dict):
                    entry = {"id": fid, **spec}
                else:
                    raise BuilderError("validation_failed", 422, field=f"fields.{fid}", message="字段定义无效")
                items.append(entry)
        elif isinstance(raw_fields, list):
            items = [dict(f) for f in raw_fields if isinstance(f, dict)]
            if len(items) != len(raw_fields) or not items:
                raise BuilderError("validation_failed", 422, field="fields", message="fields 必须是非空数组或对象")
        else:
            raise BuilderError("validation_failed", 422, field="fields", message="fields 必须是对象或数组")

        # Apply smart defaults without guessing semantics when ambiguous.
        has_explicit_title = any(f.get("role") == "title" for f in items)
        text_fields = [f for f in items if f.get("type") == "text"]
        for f in items:
            if f.get("type") == "boolean" and "default" not in f:
                f["default"] = False
            if (f.get("role") == "title" or (not has_explicit_title and len(text_fields) == 1 and f is text_fields[0])) and "required" not in f:
                f["required"] = True
        return items

    def _resolve_field_role(
        self,
        fields: List[Dict[str, Any]],
        role: str,
        expected_type: str,
        explicit_roles: Dict[str, str],
        view_id: str,
    ) -> str:
        by_id = {f["id"]: f for f in fields}
        if role in explicit_roles:
            fid = explicit_roles[role]
            fdef = by_id.get(fid)
            if fdef is None or fdef["type"] != expected_type:
                raise BuilderError(
                    "invalid_field_role",
                    422,
                    view=view_id,
                    role=role,
                    field=fid,
                    message=f"视图 {view_id} 指定的 {role} 字段 {fid!r} 不存在或类型不是 {expected_type}",
                )
            return fid

        by_role = [f["id"] for f in fields if f.get("role") == role and f.get("type") == expected_type]
        if len(by_role) == 1:
            return by_role[0]
        if len(by_role) > 1:
            raise BuilderError(
                "ambiguous_field",
                422,
                view=view_id,
                role=role,
                candidates=by_role,
                message=f"视图 {view_id} 的 {role} 角色存在多个候选字段：{by_role}",
            )

        by_type = [f["id"] for f in fields if f.get("type") == expected_type]
        if len(by_type) == 1:
            return by_type[0]
        if len(by_type) > 1:
            raise BuilderError(
                "ambiguous_field",
                422,
                view=view_id,
                role=role,
                candidates=by_type,
                message=f"存在多个 {expected_type} 字段，请明确指定 {role} 角色：{by_type}",
            )
        raise BuilderError(
            "missing_required_field",
            422,
            view=view_id,
            role=role,
            expected_type=expected_type,
            message=f"数据源缺少 {role}（{expected_type}）字段",
        )

    def _assert_dataset_owner(
        self,
        resource_id: str,
        desc: Dict[str, Any],
        project_slug: Optional[str],
    ) -> None:
        owner = desc.get("project_slug")
        if owner and owner != project_slug:
            target = f"项目 {project_slug!r}" if project_slug else "未归属项目的应用"
            raise BuilderError(
                "cross_project_binding", 409,
                resource=resource_id, project_slug=project_slug, owner=owner,
                message=f"数据集 {resource_id} 归属项目 {owner!r}，不能绑定到{target}",
            )

    def _compile_views(
        self,
        raw_views: List[Dict[str, Any]],
        resolved_schemas: Dict[str, Dict[str, Any]],
        principal: Principal,
        label: str,
        *,
        project_slug: Optional[str] = None,
    ) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], set[str], List[str], List[Dict[str, Any]]]:
        ds_store = self._dataset_store()
        for rid, desc in resolved_schemas.items():
            self._assert_dataset_owner(rid, desc, project_slug)
        seen_view_ids: set[str] = set()
        compiled_components: List[Dict[str, Any]] = []
        app_views: List[Dict[str, Any]] = []
        layout_items: List[Dict[str, Any]] = []
        permissions_required: set[str] = set()
        datasets_reused: List[str] = []
        provider_bindings: List[Dict[str, Any]] = []

        for idx, raw_view in enumerate(raw_views):
            if not isinstance(raw_view, dict):
                raise BuilderError("validation_failed", 422, field=f"views[{idx}]", message="视图声明必须是对象")
            vid = raw_view.get("id")
            if not isinstance(vid, str) or not APP_ID_RE.fullmatch(vid):
                raise BuilderError("validation_failed", 422, field=f"views[{idx}].id", message=f"无效视图 ID: {vid!r}")
            if vid in seen_view_ids:
                raise BuilderError("duplicate_view_id", 422, field=f"views[{idx}].id", message=f"视图 ID 重复: {vid}")
            seen_view_ids.add(vid)

            vtype = raw_view.get("type")
            if vtype not in FUNCTIONAL_COMPONENTS:
                raise BuilderError("unsupported_component", 422, field=f"views[{idx}].type", type=vtype, message=f"不支持的功能组件: {vtype!r}")
            comp_meta = FUNCTIONAL_COMPONENTS[vtype]

            raw_source_val = raw_view.get("source")
            raw_source = raw_source_val.strip() if isinstance(raw_source_val, str) else ""
            has_provider_keys = any(
                raw_view.get(key) is not None
                for key in ("capability_id", "capabilityId", "local_id", "localId", "params", "projection")
            )
            if not raw_source and not has_provider_keys:
                raise BuilderError("validation_failed", 422, field=f"views[{idx}].source", message="视图必须指定 source")
            dataset_rid: Optional[str] = None
            explicit_cap = raw_view.get("capability_id") if raw_view.get("capability_id") is not None else raw_view.get("capabilityId")
            if raw_source and not (raw_source == "usage" and isinstance(raw_view.get("projection"), str)):
                candidate = raw_source if is_dataset_resource(raw_source) else (RESOURCE_PREFIX + raw_source)
                ds_id_candidate = candidate[len(RESOURCE_PREFIX):] if candidate.startswith(RESOURCE_PREFIX) else ""
                looks_dataset = candidate in resolved_schemas or (
                    DATASET_ID_RE.fullmatch(ds_id_candidate) and (self.datasets_dir / ds_id_candidate / "schema.json").is_file()
                )
                if looks_dataset and (
                    is_dataset_resource(raw_source)
                    or explicit_cap is None
                    or (isinstance(explicit_cap, str) and explicit_cap.startswith("core.datasets:"))
                ):
                    dataset_rid = candidate

            if dataset_rid is None:
                try:
                    binding = self._resolve_provider_view(raw_view)
                except ProviderError as exc:
                    raise self._compile_provider_error(exc, field=f"views[{idx}].source", raw_source=raw_source) from exc
                if not principal.allows("read", binding.resource_id):
                    raise BuilderError("forbidden", 403, resource=binding.resource_id, message=f"无权读取来源 {binding.resource_id}")
                declared_components = [
                    rec.get("component") for rec in binding.recommended_components
                    if isinstance(rec, dict) and rec.get("binding_status") == "supported" and rec.get("displayable", True)
                ]
                if vtype not in declared_components:
                    raise BuilderError(
                        "incompatible_component", 422, field=f"views[{idx}].type", type=vtype,
                        source=raw_source, capability_id=binding.capability_id,
                        supported_components=[c for c in declared_components if c],
                        message=f"组件 {vtype} 不兼容该来源能力，支持：{declared_components}",
                    )
                if vtype != "Metric":
                    raise BuilderError("incompatible_component", 422, field=f"views[{idx}].type", type=vtype, source=raw_source, message="提供方只读投影目前仅支持 Metric 组件")
                actions = raw_view.get("actions") if raw_view.get("actions") is not None else ["read"]
                if not isinstance(actions, list) or any(a != "read" for a in actions):
                    raise BuilderError("invalid_action", 422, field=f"views[{idx}].actions", actions=actions, message="提供方只读能力仅支持 ['read'] 操作")
                actions = list(dict.fromkeys(actions)) or ["read"]
                permissions_required.add(f"{binding.resource_id}:read")
                datasets_reused.append(binding.capability_id)
                heading = str(raw_view.get("heading") or raw_view.get("label") or binding.label or label)
                frame = str(raw_view.get("frame") or "card")
                card_def = f"{binding.plugin_id}:{vtype}:{binding.local_id}"
                legacy_usage = self._is_legacy_usage_view(raw_view)
                summary = binding_summary(binding, view_id=vid, actions=actions)
                provider_availability = binding.availability or {}
                warning = None
                if binding.contract_summary.get("module_enabled") is False or provider_availability.get("status") != "ready":
                    warning = f"来源 {binding.capability_id} 当前不可用（{provider_availability.get('reason') or provider_availability.get('status') or 'unavailable'}），页面发布后将显示为不可用"
                provider_bindings.append({
                    "view_id": vid,
                    "capability_id": binding.capability_id,
                    "plugin_id": binding.plugin_id,
                    "resource_id": binding.resource_id,
                    "local_id": binding.local_id,
                    "params": dict(binding.params),
                    "api_version": binding.api_version,
                    "contract_version": binding.contract_version,
                    "digest": binding_contract_digest(binding),
                    "summary": summary,
                    "warning": warning,
                    "availability": dict(binding.availability or {}),
                    "contract_summary": dict(binding.contract_summary or {}),
                })
                if legacy_usage:
                    props = {
                        "heading": heading,
                        "label": binding.label,
                        "source": binding.resource_id,
                        "projection": binding.local_id,
                        "capabilityId": binding.capability_id,
                        "cardDef": card_def,
                        "instanceId": vid,
                        "apiVersion": binding.api_version,
                        "unit": binding.unit,
                        "timeWindow": binding.time_window,
                        "frame": frame,
                    }
                    compiled_components.append({"id": vid, "type": vtype, "props": props})
                    app_views.append({
                        "id": vid,
                        "instance_id": vid,
                        "card_def": card_def,
                        "type": vtype,
                        "heading": heading,
                        "source": binding.resource_id,
                        "source_kind": "projection",
                        "capability_id": binding.capability_id,
                        "api_version": binding.api_version,
                        "contract_version": binding.contract_version,
                        "projection": binding.local_id,
                        "actions": actions,
                        "roles": {},
                        "protected": False,
                        "metric": {
                            "op": "projection",
                            "projection": binding.local_id,
                            "label": binding.label,
                            "unit": binding.unit,
                            "time_window": binding.time_window,
                        },
                    })
                else:
                    props = {
                        "heading": heading,
                        "label": binding.label,
                        "source": binding.resource_id,
                        "providerResource": binding.resource_id,
                        "capabilityId": binding.capability_id,
                        "localId": binding.local_id,
                        "params": dict(binding.params),
                        "cardDef": card_def,
                        "instanceId": vid,
                        "apiVersion": binding.api_version,
                        "unit": binding.unit,
                        "timeWindow": binding.time_window,
                        "scope": binding.scope,
                        "sourceLabel": binding.source_label,
                        "usageModule": bool(binding.status_family),
                        "frame": frame,
                    }
                    compiled_components.append({"id": vid, "type": vtype, "props": props})
                    app_views.append({
                        "id": vid,
                        "instance_id": vid,
                        "card_def": card_def,
                        "type": vtype,
                        "heading": heading,
                        "source": binding.resource_id,
                        "source_kind": "provider",
                        "capability_id": binding.capability_id,
                        "plugin_id": binding.plugin_id,
                        "local_id": binding.local_id,
                        "api_version": binding.api_version,
                        "contract_version": binding.contract_version,
                        "params": dict(binding.params),
                        "actions": actions,
                        "roles": {},
                        "protected": False,
                        "metric": {
                            "op": "projection",
                            "capability_id": binding.capability_id,
                            "label": binding.label,
                            "unit": binding.unit,
                            "time_window": binding.time_window,
                            "scope": binding.scope,
                            **({"params": dict(binding.params)} if binding.params else {}),
                        },
                    })
                layout_items.append({"id": vid, "h": 2})
                continue

            source_rid = dataset_rid
            if source_rid not in resolved_schemas:
                if is_dataset_resource(source_rid) and (self.datasets_dir / source_rid[len(RESOURCE_PREFIX):] / "schema.json").exists():
                    if not principal.allows("read", source_rid):
                        raise BuilderError("forbidden", 403, resource=source_rid)
                    desc = ds_store.describe(source_rid[len(RESOURCE_PREFIX):])
                    self._assert_dataset_owner(source_rid, desc, project_slug)
                    resolved_schemas[source_rid] = desc
                    datasets_reused.append(source_rid)
                else:
                    raise BuilderError("unknown_source", 422, field=f"views[{idx}].source", source=raw_source, message=f"未知数据源: {raw_source!r}")

            actions = raw_view.get("actions") if raw_view.get("actions") is not None else []
            if not isinstance(actions, list) or any(a not in comp_meta["allowed_actions"] for a in actions):
                raise BuilderError(
                    "invalid_action",
                    422,
                    field=f"views[{idx}].actions",
                    actions=actions,
                    message=f"{vtype} 仅支持操作 {list(comp_meta['allowed_actions'])}",
                )
            actions = list(dict.fromkeys(actions))
            readonly = raw_view.get("readonly", raw_view.get("read_only"))
            if readonly is not None and type(readonly) is not bool:
                raise BuilderError("validation_failed", 422, field=f"views[{idx}].readonly", message="readonly 必须是布尔值")
            if readonly is True:
                actions = []
            permissions_required.add(f"{source_rid}:read")
            if any(a in ("create", "update", "delete") for a in actions):
                if not principal.allows("write", source_rid):
                    raise BuilderError(
                        "forbidden",
                        403,
                        resource=source_rid,
                        actions=actions,
                        message=f"请求了写操作 {actions}，但当前凭据对 {source_rid} 无写权限",
                    )
                permissions_required.add(f"{source_rid}:write")

            schema_fields = resolved_schemas[source_rid]["fields"]
            explicit_roles = raw_view.get("roles") or {}
            if not isinstance(explicit_roles, dict):
                raise BuilderError("validation_failed", 422, field=f"views[{idx}].roles")

            heading = str(raw_view.get("heading") or raw_view.get("label") or label)
            frame = str(raw_view.get("frame") or "card")

            if vtype == "TaskList":
                title_field = self._resolve_field_role(schema_fields, "title", "text", explicit_roles, vid)
                completed_field = self._resolve_field_role(schema_fields, "completed", "boolean", explicit_roles, vid)
                default_filter = raw_view.get("default_filter")
                if default_filter is not None:
                    if not isinstance(default_filter, dict) or not default_filter:
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].default_filter", message="default_filter 必须是非空对象")
                    active_fields = {f["id"]: f for f in schema_fields if not f.get("archived")}
                    for fk, fv in default_filter.items():
                        fdef = active_fields.get(fk)
                        if fdef is None:
                            raise BuilderError("unknown_field", 422, field=f"views[{idx}].default_filter.{fk}", message=f"筛选字段 {fk!r} 不存在或已归档")
                        if fdef["type"] == "boolean" and type(fv) is not bool and not (isinstance(fv, dict) and set(fv) == {"eq"} and type(fv["eq"]) is bool):
                            raise BuilderError("validation_failed", 422, field=f"views[{idx}].default_filter.{fk}", message=f"布尔字段 {fk!r} 筛选值必须为布尔值")
                props: Dict[str, Any] = {
                    "heading": heading,
                    "source": source_rid,
                    "actions": actions,
                    "titleField": title_field,
                    "completedField": completed_field,
                    "frame": frame,
                }
                if default_filter is not None:
                    props["defaultFilter"] = default_filter
                roles_meta: Dict[str, Any] = {"title": title_field, "completed": completed_field}
                view_extra: Dict[str, Any] = {"default_filter": default_filter} if default_filter is not None else {}
            elif vtype == "MasterDetail":
                title_field = self._resolve_field_role(schema_fields, "title", "text", explicit_roles, vid)
                md_fields = [f["id"] for f in schema_fields if f["type"] == "markdown"]
                body_field = None
                if "body" in explicit_roles or md_fields:
                    body_field = self._resolve_field_role(schema_fields, "body", "markdown", explicit_roles, vid)
                props = {
                    "heading": heading,
                    "source": source_rid,
                    "actions": actions,
                    "titleField": title_field,
                    "frame": frame,
                }
                if body_field:
                    props["bodyField"] = body_field
                roles_meta = {"title": title_field, **({"body": body_field} if body_field else {})}
                view_extra = {}

                child_view = raw_view.get("child_view")
                if child_view is not None:
                    if not isinstance(child_view, dict) or not child_view.get("source"):
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].child_view")
                    c_raw_src = str(child_view["source"])
                    c_rid = c_raw_src if is_dataset_resource(c_raw_src) else (RESOURCE_PREFIX + c_raw_src)
                    if c_rid not in resolved_schemas:
                        if is_dataset_resource(c_rid) and (self.datasets_dir / c_rid[len(RESOURCE_PREFIX):] / "schema.json").exists():
                            if not principal.allows("read", c_rid):
                                raise BuilderError("forbidden", 403, resource=c_rid)
                            resolved_schemas[c_rid] = ds_store.describe(c_rid[len(RESOURCE_PREFIX):])
                            datasets_reused.append(c_rid)
                        else:
                            raise BuilderError("unknown_source", 422, field=f"views[{idx}].child_view.source", source=c_raw_src)
                    c_actions = child_view.get("actions", ["create"])
                    if not isinstance(c_actions, list) or any(a != "create" for a in c_actions):
                        raise BuilderError("invalid_action", 422, field=f"views[{idx}].child_view.actions")
                    permissions_required.add(f"{c_rid}:read")
                    if "create" in c_actions:
                        if not principal.allows("write", c_rid):
                            raise BuilderError("forbidden", 403, resource=c_rid, actions=c_actions)
                        permissions_required.add(f"{c_rid}:write")
                    c_fields = resolved_schemas[c_rid]["fields"]
                    ref_candidates = [f["id"] for f in c_fields if f["type"] == "ref" and f.get("ref_target") == source_rid]
                    c_ref = child_view.get("ref_field") or (ref_candidates[0] if len(ref_candidates) == 1 else None)
                    if c_ref not in ref_candidates:
                        raise BuilderError("missing_required_field", 422, view=vid, role="parent_ref", candidates=ref_candidates)
                    c_text = child_view.get("text_field") or self._resolve_field_role(c_fields, "body", "text", {}, vid)
                    if not any(f["id"] == c_text and f["type"] == "text" for f in c_fields):
                        raise BuilderError("missing_required_field", 422, view=vid, role="body")
                    props["childSource"] = c_rid
                    props["childRefField"] = c_ref
                    props["childTextField"] = c_text
                    props["childActions"] = c_actions
                    view_extra["child_view"] = {
                        "source": c_rid, "ref_field": c_ref, "text_field": c_text, "actions": c_actions,
                    }
            elif vtype == "RecordTable":
                non_archived = [f["id"] for f in schema_fields if not f.get("archived") and f["type"] != "markdown"]
                raw_cols = raw_view.get("columns")
                if raw_cols is not None:
                    if not isinstance(raw_cols, list) or not raw_cols:
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].columns", message="columns 必须是非空字段 ID 数组")
                    valid_ids = {f["id"] for f in schema_fields}
                    unknown_cols = [c for c in raw_cols if c not in valid_ids]
                    if unknown_cols:
                        raise BuilderError("unknown_field", 422, field=f"views[{idx}].columns", fields=unknown_cols, message=f"未知列字段 {unknown_cols}")
                    columns = [str(c) for c in raw_cols]
                else:
                    columns = non_archived or [f["id"] for f in schema_fields]
                default_sort = raw_view.get("default_sort")
                if default_sort is not None and not isinstance(default_sort, list):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].default_sort", message="default_sort 必须是数组")
                limit = raw_view.get("limit")
                if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].limit", message="limit 必须是 1–100 之间的整数")

                # Cards and inspection lists use the same field mapping.
                display_raw = raw_view.get("display", raw_view.get("presentation"))
                if display_raw is None and raw_view.get("card_mode") is True:
                    display_raw = "cards"
                card_raw = raw_view.get("card")
                if card_raw is None:
                    card_raw = raw_view.get("card_config", raw_view.get("cardConfig"))
                if card_raw is None and raw_view.get("card_mode") is True:
                    card_raw = {}
                if card_raw is not None and display_raw is None:
                    display_raw = "cards"
                display = str(display_raw or "table").strip().lower()
                if display not in ("table", "cards", "list"):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].display", message="display 仅支持 table、cards 或 list")
                card_cfg: Optional[Dict[str, Any]] = None
                if display in ("cards", "list"):
                    if card_raw is None:
                        card_raw = {}
                    if not isinstance(card_raw, dict):
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].card", message="card 必须是对象")
                    aliases = {
                        "link_to": "linkTo", "linkTo": "linkTo",
                        "link_prefix": "linkPrefix", "linkPrefix": "linkPrefix",
                    }
                    normalized_card: Dict[str, Any] = {}
                    allowed_card_keys = {
                        "title", "subtitle", "tags", "meta", "suffix", "linkTo", "linkPrefix",
                        "footer", "metadata", "columns", "searchable", "view",
                    }
                    for raw_key, val in card_raw.items():
                        key = aliases.get(raw_key, raw_key)
                        if key not in allowed_card_keys:
                            raise BuilderError("validation_failed", 422, field=f"views[{idx}].card", message=f"未知卡片配置 {raw_key}")
                        normalized_card[key] = copy.deepcopy(val)
                    displayable_ids = {f["id"] for f in schema_fields if not f.get("archived")}
                    displayable_ids.update({"id", "created_at", "updated_at"})
                    for key in ("title", "subtitle", "meta", "footer", "metadata", "linkTo"):
                        if key in normalized_card and normalized_card[key] is not None:
                            val = normalized_card[key]
                            if not isinstance(val, str) or val not in displayable_ids:
                                raise BuilderError("unknown_field", 422, field=f"views[{idx}].card.{key}",
                                                   message=f"卡片字段 {val!r} 不存在或不可展示")
                    tags_val = normalized_card.get("tags")
                    if tags_val is not None:
                        tags_list = [tags_val] if isinstance(tags_val, str) else tags_val
                        if not isinstance(tags_list, list) or any(not isinstance(t, str) or t not in displayable_ids for t in tags_list):
                            raise BuilderError("unknown_field", 422, field=f"views[{idx}].card.tags",
                                               message="卡片 tags 字段不存在或格式无效")
                        normalized_card["tags"] = tags_list
                    for key in ("suffix", "linkPrefix"):
                        if key in normalized_card and normalized_card[key] is not None and not isinstance(normalized_card[key], str):
                            raise BuilderError("validation_failed", 422, field=f"views[{idx}].card.{key}", message=f"{key} 必须是字符串")
                    if "meta" in normalized_card and isinstance(normalized_card.get("meta"), str) and "suffix" in normalized_card and normalized_card["suffix"] is None:
                        normalized_card["suffix"] = ""
                    cols = normalized_card.get("columns", 2)
                    if type(cols) is not int or not 1 <= cols <= 4:
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].card.columns", message="card.columns 必须是 1–4 的整数")
                    normalized_card["columns"] = cols
                    # Deterministic defaults using only declared non-archived fields.
                    active_defs = [f for f in schema_fields if not f.get("archived")]
                    if not normalized_card.get("title"):
                        title_candidates = [f["id"] for f in active_defs if f.get("role") == "title"]
                        title_candidates += [f["id"] for f in active_defs if f["type"] == "text"]
                        normalized_card["title"] = title_candidates[0] if title_candidates else (active_defs[0]["id"] if active_defs else "id")
                    if "tags" not in normalized_card:
                        normalized_card["tags"] = [f["id"] for f in active_defs if f["type"] == "enum"][:2]
                    if not normalized_card.get("meta") and not normalized_card.get("metadata"):
                        normalized_card["meta"] = "updated_at"
                    card_cfg = normalized_card

                props = {
                    "heading": heading,
                    "source": source_rid,
                    "actions": actions,
                    "columns": columns,
                    "frame": frame,
                }
                if default_sort:
                    props["defaultSort"] = default_sort
                if limit is not None:
                    props["limit"] = limit
                roles_meta = {}
                view_extra = {
                    "columns": columns,
                    **({"default_sort": default_sort} if default_sort else {}),
                    **({"limit": limit} if limit is not None else {}),
                }
                if "annotations" in raw_view:
                    annotations = raw_view["annotations"]
                    if not isinstance(annotations, bool):
                        raise BuilderError(
                            "validation_failed", 422, field=f"views[{idx}].annotations",
                            message="annotations 必须为布尔值",
                        )
                    props["annotations"] = annotations
                    view_extra["annotations"] = annotations
                if card_cfg is not None:
                    props["display"] = display
                    props["card"] = card_cfg
                    view_extra["display"] = display
                    view_extra["card"] = card_cfg
                if readonly is True:
                    props["readonly"] = True
                    view_extra["readonly"] = True
            elif vtype == "KanbanBoard":
                group_field = raw_view.get("group_field") or self._resolve_field_role(
                    schema_fields, "group", "enum", explicit_roles, vid
                )
                if not any(f["id"] == group_field and f["type"] == "enum" for f in schema_fields):
                    raise BuilderError("invalid_field_role", 422, view=vid, role="group", field=group_field, message="KanbanBoard 的分栏字段必须是 enum 类型")
                title_field = raw_view.get("title_field") or self._resolve_field_role(
                    schema_fields, "title", "text", explicit_roles, vid
                )
                meta_fields = raw_view.get("meta_fields")
                if meta_fields is not None:
                    valid_ids = {f["id"] for f in schema_fields}
                    if not isinstance(meta_fields, list) or any(m not in valid_ids for m in meta_fields):
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].meta_fields", message="meta_fields 包含未知字段")
                else:
                    meta_fields = [
                        f["id"] for f in schema_fields
                        if not f.get("archived") and f["id"] not in (title_field, group_field) and f["type"] != "markdown"
                    ][:3]
                props = {
                    "heading": heading,
                    "source": source_rid,
                    "actions": actions,
                    "groupField": group_field,
                    "titleField": title_field,
                    "metaFields": meta_fields,
                    "frame": frame,
                }
                roles_meta = {"group": group_field, "title": title_field}
                view_extra = {"group_field": group_field, "title_field": title_field, "meta_fields": meta_fields}
            elif vtype == "ChartCard":
                chart_cfg = raw_view.get("chart") or {
                    k: raw_view[k] for k in ("group_by", "metric_op", "metric_field", "label") if k in raw_view
                }
                if not isinstance(chart_cfg, dict):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].chart")
                group_by = chart_cfg.get("group_by")
                gdef = next((f for f in schema_fields if f["id"] == group_by), None)
                if gdef is None or gdef["type"] not in ("enum", "boolean", "tags", "text", "date"):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].chart.group_by", message="ChartCard 需要声明 enum/boolean/tags/text/date 分组字段")
                metric_op = str(chart_cfg.get("metric_op") or "count")
                if metric_op not in ("count", "sum", "avg"):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].chart.metric_op")
                metric_field = chart_cfg.get("metric_field")
                if metric_op in ("sum", "avg"):
                    mdef = next((f for f in schema_fields if f["id"] == metric_field), None)
                    if mdef is None or mdef["type"] != "number":
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].chart.metric_field", message=f"ChartCard 的 {metric_op} 需要已声明的数值字段")
                c_label = str(chart_cfg.get("label") or heading)
                props = {
                    "heading": heading,
                    "label": c_label,
                    "source": source_rid,
                    "groupBy": group_by,
                    "metricOp": metric_op,
                    "frame": frame,
                }
                if metric_field:
                    props["metricField"] = metric_field
                roles_meta = {}
                view_extra = {
                    "chart": {
                        "group_by": group_by,
                        "metric_op": metric_op,
                        "label": c_label,
                        **({"metric_field": metric_field} if metric_field else {}),
                    }
                }
            else:  # Metric
                metric_cfg = raw_view.get("metric", {key: raw_view[key] for key in ("op", "field", "label") if key in raw_view})
                if not isinstance(metric_cfg, dict):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].metric")
                op = str(metric_cfg.get("op") or "count")
                if op not in ("count", "ratio", "sum", "avg"):
                    raise BuilderError("validation_failed", 422, field=f"views[{idx}].metric.op")
                m_field = metric_cfg.get("field")
                if op == "ratio":
                    try:
                        m_field = self._resolve_field_role(
                            schema_fields,
                            "completed",
                            "boolean",
                            {"completed": m_field} if m_field else explicit_roles,
                            vid,
                        )
                    except BuilderError as exc:
                        raise BuilderError(
                            exc.reason,
                            exc.status,
                            **{
                                **exc.details,
                                "message": "ratio 统计需要明确的布尔字段，不能从自由文本推断完成百分比",
                            },
                        ) from exc
                elif op in ("sum", "avg"):
                    mdef = next((f for f in schema_fields if f["id"] == m_field), None)
                    if mdef is None or mdef["type"] != "number":
                        raise BuilderError("validation_failed", 422, field=f"views[{idx}].metric.field", message=f"{op} 统计需要已声明的数值字段")
                m_label = str(metric_cfg.get("label") or heading)
                props = {
                    "heading": heading,
                    "label": m_label,
                    "source": source_rid,
                    "op": op,
                    "frame": frame,
                }
                if m_field:
                    props["field"] = m_field
                roles_meta = {}
                view_extra = {"metric": {"op": op, "label": m_label, **({"field": m_field} if m_field else {})}}

            ds_id = source_rid[len(RESOURCE_PREFIX):]
            ds_ver = str(resolved_schemas[source_rid].get("version") or 1)
            card_def = f"core.datasets:{vtype}"
            cap_id = f"core.datasets:dataset:{ds_id}"
            props.setdefault("apiVersion", SUPPORTED_CAPABILITY_API_VERSION)
            props.setdefault("cardDef", card_def)
            props.setdefault("instanceId", vid)
            compiled_components.append({"id": vid, "type": vtype, "props": props})
            default_protected = vtype in ("TaskList", "MasterDetail", "RecordTable", "KanbanBoard")
            app_views.append({
                "id": vid,
                "instance_id": vid,
                "card_def": card_def,
                "capability_id": cap_id,
                "api_version": SUPPORTED_CAPABILITY_API_VERSION,
                "contract_version": ds_ver,
                "type": vtype,
                "source": source_rid,
                "actions": actions,
                "roles": roles_meta,
                "heading": heading,
                "frame": frame,
                "protected": bool(raw_view.get("protected", default_protected)),
                **view_extra,
            })
            layout_items.append({"id": vid, "h": 2 if vtype == "Metric" else "auto"})

        return compiled_components, app_views, layout_items, permissions_required, datasets_reused, provider_bindings

    def _insert_position(self, views: List[Dict[str, Any]], item: Dict[str, Any], position: Any) -> List[Dict[str, Any]]:
        if position is None or position == "last":
            return [*views, item]
        if position == "first":
            return [item, *views]
        if isinstance(position, dict):
            if "before" in position:
                idx = next((i for i, v in enumerate(views) if v["id"] == position["before"]), None)
                if idx is None:
                    raise BuilderError("unknown_target", 404, target=position["before"], message=f"目标视图 {position['before']!r} 不存在")
                return [*views[:idx], item, *views[idx:]]
            if "after" in position:
                idx = next((i for i, v in enumerate(views) if v["id"] == position["after"]), None)
                if idx is None:
                    raise BuilderError("unknown_target", 404, target=position["after"], message=f"目标视图 {position['after']!r} 不存在")
                return [*views[:idx + 1], item, *views[idx + 1:]]
        raise BuilderError("validation_failed", 422, field="position", position=position, message="position 必须为 first、last 或 {before/after: view_id}")

    def compile_create_spec(self, spec: Dict[str, Any], principal: Principal) -> Dict[str, Any]:
        if not isinstance(spec, dict):
            raise BuilderError("validation_failed", 422, message="声明必须是对象")
        _check_forbidden_keys(spec)

        # Expand shorthand only for create. Never guess the target of a patch.
        spec = copy.deepcopy(spec)
        app_id = spec.get("id", "app-" + _sha256(spec.get("label"))[:12])
        if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_app_id", 422, field="id", message="应用 ID 必须以小写字母开头，仅含小写字母/数字/_/-，不超过 40 字符")

        system_ids = {p["id"] for p in SYSTEM_PAGES} | set(BUSINESS_VIEW_IDS)
        if app_id in system_ids:
            raise BuilderError("reserved_app_id", 422, field="id", message=f"应用 ID {app_id!r} 为系统保留标识")

        existing_pages = definitions(self.pages_dir) if self.pages_dir.exists() else []
        if any(p["id"] == app_id for p in existing_pages) or (self.pages_dir / app_id).exists():
            raise BuilderError("app_exists", 409, field="id", app_id=app_id, message=f"应用 {app_id!r} 已存在")

        label = spec.get("label") or spec.get("name")
        if not isinstance(label, str) or not label.strip():
            raise BuilderError("validation_failed", 422, field="label", message="应用必须提供非空名称 label")
        label = label.strip()
        purpose = str(spec.get("purpose") or label).strip()
        project_slug = spec.get("project_slug")
        if project_slug is not None:
            from loomind_bench.core.project_organization import PROJECT_SLUG_RE
            if not isinstance(project_slug, str) or not PROJECT_SLUG_RE.fullmatch(project_slug):
                raise BuilderError("validation_failed", 422, field="project_slug", message="无效项目 slug")
            projects = self.db.list_projects(include_children=True)
            if not any(p.get("slug") == project_slug for p in projects):
                raise BuilderError("project_not_found", 404, project_slug=project_slug, message=f"项目 {project_slug!r} 不存在")
            if not (
                principal.allows("write", "projects")
                or principal.allows("write", f"project:{project_slug}")
            ):
                raise BuilderError(
                    "forbidden", 403, resource=f"project:{project_slug}",
                    project_slug=project_slug, message="当前凭据无权将应用归属到该项目",
                )

        route = spec.get("route") or f"/{app_id}"
        if (
            not isinstance(route, str)
            or not route.startswith("/")
            or ".." in route
            or "//" in route
            or route in RESERVED_ROUTES
            or any(route == p or route.startswith(p + "/") for p in RESERVED_ROUTE_PREFIXES)
            or any(p.get("route") == route for p in existing_pages)
        ):
            raise BuilderError("invalid_route", 422, field="route", route=route, message=f"路由 {route!r} 无效或已被占用")

        # Parse declared datasets (either shorthand `collection` or `datasets` map).
        raw_datasets: Dict[str, Dict[str, Any]] = {}
        if "collection" in spec and spec["collection"] is not None:
            col = spec["collection"]
            if isinstance(col, dict):
                col.setdefault("id", app_id)
            if not isinstance(col, dict) or not col.get("id"):
                raise BuilderError("validation_failed", 422, field="collection", message="collection 必须包含 id")
            cid = str(col["id"])
            raw_datasets[cid] = dict(col)
        if "datasets" in spec and spec["datasets"] is not None:
            if not isinstance(spec["datasets"], dict):
                raise BuilderError("validation_failed", 422, field="datasets", message="datasets 必须是对象")
            for cid, cspec in spec["datasets"].items():
                if not isinstance(cspec, dict):
                    raise BuilderError("validation_failed", 422, field=f"datasets.{cid}", message="数据集声明必须是对象")
                raw_datasets[str(cid)] = {"id": str(cid), **cspec}

        ds_store = self._dataset_store()
        datasets_to_create: List[Dict[str, Any]] = []
        datasets_reused: List[str] = []
        resolved_schemas: Dict[str, Dict[str, Any]] = {}
        app_datasets: Dict[str, Any] = {}

        for cid, cspec in raw_datasets.items():
            if not DATASET_ID_RE.fullmatch(cid):
                raise BuilderError("invalid_dataset_id", 422, field=f"datasets.{cid}", message=f"无效数据集 ID: {cid!r}")
            resource_id = RESOURCE_PREFIX + cid
            ds_exists = (self.datasets_dir / cid / "schema.json").exists()
            reuse = bool(cspec.get("reuse", False))

            if ds_exists:
                if not reuse:
                    raise BuilderError("dataset_exists", 409, dataset_id=cid, message=f"数据集 {cid!r} 已存在，若需复用请显式设置 reuse=true")
                if not principal.allows("read", resource_id):
                    raise BuilderError("forbidden", 403, resource=resource_id, message=f"无权读取数据集 {resource_id}")
                existing_desc = ds_store.describe(cid)
                self._assert_dataset_owner(resource_id, existing_desc, project_slug)
                resolved_schemas[resource_id] = existing_desc
                datasets_reused.append(resource_id)
                app_datasets[cid] = {"mode": "reused", "resource": resource_id}
            else:
                if not can_create_dataset(principal):
                    raise BuilderError("forbidden", 403, resource=resource_id, message="当前凭据无权创建新数据集")
                fields = self._normalize_fields(cspec.get("fields"))
                from loomind_bench.core.datasets import _validate_schema_definition
                try:
                    normalized_schema = _validate_schema_definition({
                        "id": cid,
                        "label": cspec.get("label") or label,
                        "version": 1,
                        "storage_kind": cspec.get("storage_kind", "records"),
                        **({"allowed_operations": cspec["allowed_operations"]} if cspec.get("allowed_operations") is not None else {}),
                        "fields": fields,
                        **({"project_slug": project_slug} if project_slug is not None else {}),
                    })
                except DatasetError as exc:
                    raise BuilderError(exc.reason, exc.status, **exc.details) from exc
                resolved_schemas[resource_id] = {
                    "id": resource_id,
                    "dataset_id": cid,
                    "label": normalized_schema["label"],
                    "storage_kind": normalized_schema["storage_kind"],
                    "fields": normalized_schema["fields"],
                    "operations": normalized_schema["allowed_operations"],
                }
                datasets_to_create.append(normalized_schema)
                app_datasets[cid] = {"mode": "managed", "resource": resource_id, "schema": normalized_schema}

        raw_views = spec.get("views")
        if not isinstance(raw_views, list) or not raw_views:
            raise BuilderError("validation_failed", 422, field="views", message="views 必须是非空数组")

        for i, view in enumerate(raw_views, start=1):
            if isinstance(view, dict):
                view.setdefault("id", f"view-{i}")
                if len(raw_datasets) == 1 and "source" not in view and not any(
                    key in view for key in ("capability_id", "capabilityId", "local_id", "localId", "params")
                ):
                    view.setdefault("source", next(iter(raw_datasets)))

        compiled_components, app_views, layout_items, permissions_required, extra_reused, provider_bindings = self._compile_views(
            raw_views, resolved_schemas, principal, label, project_slug=project_slug
        )
        datasets_reused.extend(extra_reused)

        app_doc = {
            "formatVersion": 1,
            "id": app_id,
            "label": label,
            "route": route,
            "purpose": purpose,
            **({"project_slug": project_slug} if project_slug is not None else {}),
            "datasets": app_datasets,
            "views": app_views,
            "user_layout_overrides": {},
        }
        page_doc = {
            "formatVersion": 1,
            "schemaVersion": 1,
            "revision": "1",
            "id": app_id,
            "label": label,
            "route": route,
            "purpose": purpose,
            "schema": {"type": "object"},
            "components": compiled_components,
            "data": {},
        }
        binding_doc: Dict[str, Any] = {}
        region = {"id": "main", "mode": "columns", "columns": [{"width": 12, "items": layout_items}]}
        layout_doc = {"revision": "1", "desktop": [region], "mobile": [json.loads(_canonical(region))]}

        compiled_files = {
            "app.json": app_doc,
            "page.json": page_doc,
            "binding.json": binding_doc,
            "layout.json": layout_doc,
        }
        source_contracts: Dict[str, str] = {
            rid: _sha256(desc) for rid, desc in resolved_schemas.items() if rid in datasets_reused
        }
        provider_contracts = [
            {
                "capability_id": b["capability_id"],
                "plugin_id": b["plugin_id"],
                "resource_id": b["resource_id"],
                "local_id": b["local_id"],
                "params": dict(b["params"]),
                "api_version": b["api_version"],
                "contract_version": b["contract_version"],
                "digest": b["digest"],
            }
            for b in provider_bindings
        ]
        reused_capabilities = [b["summary"] for b in provider_bindings]
        warnings = [b["warning"] for b in provider_bindings if b.get("warning")]

        overview_patch: Optional[Dict[str, Any]] = None
        overview_diff: List[str] = []
        pin_specs = spec.get("pin_to_overview")
        if pin_specs is not None:
            if not isinstance(pin_specs, list):
                raise BuilderError("validation_failed", 422, field="pin_to_overview", message="pin_to_overview 必须是数组")
            if pin_specs:
                if not principal.allows("write", "page:overview"):
                    raise BuilderError("forbidden", 403, resource="page:overview", message="无权修改总览页面")
                ov_rev = page_editor.revision(self.pages_dir, "overview")
                ov_p, ov_b, ov_l = self._load_page_state("overview")
                existing_comps = list(ov_p.get("components") or [])
                views_by_id = {v["id"]: v for v in app_views}
                for p_idx, p_item in enumerate(pin_specs):
                    target = p_item.get("target") if isinstance(p_item, dict) else p_item
                    t_view = views_by_id.get(target)
                    if t_view is None:
                        raise BuilderError("unknown_target", 404, field=f"pin_to_overview[{p_idx}]", target=target, message=f"目标视图 {target!r} 不存在")
                    if t_view.get("type") not in ("Metric", "ChartCard"):
                        raise BuilderError("unsupported_pin_target", 422, target=target, message="目前仅支持将 Metric 或 ChartCard 视图固定到总览")
                    if any(
                        isinstance(c, dict) and c.get("type") == "ViewRef"
                        and (c.get("props") or {}).get("targetApp") == app_id
                        and (c.get("props") or {}).get("targetView") == target
                        for c in existing_comps
                    ):
                        raise BuilderError("already_pinned", 409, target=target, message=f"视图 {app_id}.{target} 已固定到总览")
                    default_ref = f"ref_{app_id}_{target}".replace("-", "_")[:40]
                    ref_id = str((p_item.get("ref_id") if isinstance(p_item, dict) else None) or default_ref)
                    if not APP_ID_RE.fullmatch(ref_id):
                        raise BuilderError("validation_failed", 422, field="ref_id", message=f"无效引用 ID: {ref_id!r}")
                    if any(isinstance(c, dict) and c.get("id") == ref_id for c in existing_comps):
                        raise BuilderError("already_pinned", 409, ref_id=ref_id, message=f"总览组件 ID {ref_id!r} 已存在")
                    ref_heading = str((p_item.get("heading") if isinstance(p_item, dict) else None) or t_view.get("heading") or label)
                    existing_comps.append({
                        "id": ref_id,
                        "type": "ViewRef",
                        "props": {
                            "heading": ref_heading,
                            "targetApp": app_id,
                            "targetView": target,
                            "frame": "card",
                        },
                    })
                    pin_size = [6, 4] if t_view.get("type") == "ChartCard" else [4, 2]
                    ov_l["desktop"] = regions.add_to_first_region(ov_l["desktop"], ref_id, size=pin_size)
                    ov_l["mobile"] = regions.add_to_first_region(ov_l["mobile"], ref_id, size=pin_size)
                    overview_diff.append(f"pin_to_overview:{target}->{ref_id}")
                ov_p["components"] = existing_comps
                overview_patch = {
                    "expected_revision": ov_rev,
                    "compiled_files": {"page.json": ov_p, "binding.json": ov_b, "layout.json": ov_l},
                }

        digest_input = {
            "app": compiled_files,
            **({"overview": overview_patch["compiled_files"]} if overview_patch else {}),
            "bindings": sorted((b["capability_id"], b["digest"]) for b in provider_bindings),
        }
        return {
            "app_id": app_id,
            "route": route,
            "label": label,
            "datasets_to_create": datasets_to_create,
            "datasets_reused": sorted(set(datasets_reused)),
            "source_contracts": source_contracts,
            "provider_contracts": provider_contracts,
            "reused_capabilities": reused_capabilities,
            "writes": _writes_summary(app_views),
            "permissions_required": sorted(permissions_required),
            "compiled_files": compiled_files,
            "compiled_digest": _sha256(digest_input),
            "overview_patch": overview_patch,
            "overview_diff": overview_diff,
            "warnings": warnings,
        }

    def preview(self, spec: Dict[str, Any], principal: Principal, *, ttl_seconds: int = 900) -> Dict[str, Any]:
        compiled = self.compile_create_spec(spec, principal)
        plan_id = "plan-" + secrets.token_hex(12)
        expires_at = time.time() + max(1, int(ttl_seconds))
        plan = {
            "plan_id": plan_id,
            "mode": "create",
            "principal_id": principal.principal_id,
            "workspace_root": str(self.instance_dir.resolve()),
            "app_id": compiled["app_id"],
            "expires_at": expires_at,
            "compiled": compiled,
            **({"overview_patch": compiled["overview_patch"]} if compiled.get("overview_patch") else {}),
        }
        with self._plans_lock:
            now = time.time()
            expired = [pid for pid, p in self._plans.items() if p["expires_at"] <= now]
            for pid in expired:
                del self._plans[pid]
            self._plans[plan_id] = plan

        return {
            "ok": True,
            "plan_id": plan_id,
            "expires_at": expires_at,
            "app_id": compiled["app_id"],
            "route": compiled["route"],
            "label": compiled["label"],
            "summary": f"新建应用 {compiled['label']}（{compiled['route']}），创建 {len(compiled['datasets_to_create'])} 个数据集",
            "view_ids": [v["id"] for v in compiled["compiled_files"]["app.json"]["views"]],
            "delete_enabled": [v["id"] for v in compiled["compiled_files"]["app.json"]["views"]
                               if "delete" in v.get("actions", [])],
            "datasets_to_create": [d["id"] for d in compiled["datasets_to_create"]],
            "datasets_reused": compiled["datasets_reused"],
            "reused_capabilities": compiled.get("reused_capabilities") or [],
            "writes": compiled.get("writes") or [],
            "permissions_required": compiled["permissions_required"],
            "overview_diff": compiled.get("overview_diff") or [],
            "compiled_digest": compiled["compiled_digest"],
            "warnings": compiled.get("warnings") or [],
        }

    def _overview_card_info(self, instance: Dict[str, Any], principal: Principal, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        target_app = str(instance.get("target_app") or "")
        target_view = str(instance.get("target_view") or "")
        if not APP_ID_RE.fullmatch(target_app) or not APP_ID_RE.fullmatch(target_view):
            raise BuilderError("unknown_target", 404, target=target_view, message=f"无效的总览卡片目标 {target_app}.{target_view}", app_id=target_app, view_id=target_view)
        app_path = self.pages_dir / target_app / "app.json"
        if not app_path.is_file():
            raise BuilderError("source_unavailable", 404, app_id=target_app, view_id=target_view, message=f"源应用 {target_app!r} 不可用")
        try:
            app_doc = json.loads(app_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BuilderError("source_unavailable", 404, app_id=target_app, view_id=target_view, message=f"源应用配置不可读: {exc}") from exc
        view = next((v for v in (app_doc.get("views") or []) if isinstance(v, dict) and v.get("id") == target_view), None)
        if view is None:
            raise BuilderError("unknown_target", 404, app_id=target_app, view_id=target_view, message=f"源视图 {target_app}.{target_view} 不存在或已移除")
        vtype = str(view.get("type") or "")
        if vtype not in ("Metric", "ChartCard"):
            raise BuilderError("incompatible_component", 422, app_id=target_app, view_id=target_view, type=vtype, message="总览卡片仅支持 Metric 与 ChartCard 视图")
        api_ver = str(view.get("api_version") or SUPPORTED_CAPABILITY_API_VERSION)
        if api_ver != SUPPORTED_CAPABILITY_API_VERSION:
            raise BuilderError("incompatible_version", 409, app_id=target_app, view_id=target_view, api_version=api_ver, message=f"源视图协议版本 {api_ver!r} 不兼容")
        instance_params = instance.get("params") if isinstance(instance.get("params"), dict) else {}
        source_rid = str(view.get("source") or "")
        if is_dataset_resource(source_rid):
            if instance_params:
                raise BuilderError("validation_failed", 422, field="params", message="数据集视图不支持实例参数")
            ds_id = source_rid[len(RESOURCE_PREFIX):]
            if not (self.datasets_dir / ds_id / "schema.json").is_file():
                raise BuilderError("source_unavailable", 404, resource=source_rid, app_id=target_app, view_id=target_view, message=f"数据源 {source_rid!r} 不可用")
            if not principal.allows("read", source_rid):
                raise BuilderError("forbidden", 403, resource=source_rid, app_id=target_app, view_id=target_view, message=f"无权读取来源 {source_rid}")
            metric = view.get("metric") if isinstance(view.get("metric"), dict) else {}
            op = str(metric.get("op") or "")
            unit = str(metric.get("unit") or {"count": "条记录", "ratio": "%"}.get(op, "") or "")
            heading = str(view.get("heading") or metric.get("label") or target_view)
            card_def = view.get("card_def") or f"core.datasets:{vtype}"
            return {
                "card_type": vtype,
                "heading": heading,
                "card_def": card_def,
                "source": source_rid,
                "capability_id": view.get("capability_id"),
                "unit": unit,
                "time_window": None,
                "scope": "dataset",
                "params": {},
                "permission": f"{source_rid}:read",
                "provider_contract": None,
                "reused_summary": None,
                "warning": None,
                "instance_fields": {"card_def": card_def, "source": source_rid, "capability_id": view.get("capability_id")},
            }
        base_params = view.get("params") if isinstance(view.get("params"), dict) else {}
        view_for_resolve = {**view, "params": {**base_params, **instance_params}}
        try:
            binding = self._resolve_provider_view(view_for_resolve, now_ts=now_ts)
        except ProviderError as exc:
            raise self._apply_provider_contract_error(exc, app_id=target_app, view_id=target_view, source=source_rid or str(view.get("capability_id") or "")) from exc
        if not principal.allows("read", binding.resource_id):
            raise BuilderError("forbidden", 403, resource=binding.resource_id, app_id=target_app, view_id=target_view, message=f"无权读取来源 {binding.resource_id}")
        stored_version = str(view.get("contract_version") or "")
        if stored_version and binding.contract_version and stored_version != binding.contract_version:
            raise BuilderError(
                "incompatible_version", 409, app_id=target_app, view_id=target_view,
                capability_id=binding.capability_id, preserved_source=source_rid or binding.resource_id,
                expected_contract_version=stored_version, actual_contract_version=binding.contract_version,
                message=f"来源能力 {binding.capability_id!r} 契约版本不兼容",
            )
        supported = [
            rec.get("component") for rec in binding.recommended_components
            if isinstance(rec, dict) and rec.get("binding_status") == "supported" and rec.get("displayable", True)
        ]
        if vtype not in supported:
            raise BuilderError("incompatible_component", 422, app_id=target_app, view_id=target_view, type=vtype, supported_components=[c for c in supported if c], message=f"组件 {vtype} 不兼容该来源能力")
        card_def = view.get("card_def") or f"{binding.plugin_id}:{vtype}:{binding.local_id}"
        heading = str(view.get("heading") or binding.label or target_view)
        availability = binding.availability or {}
        warning = None
        if availability.get("status") != "ready" or binding.contract_summary.get("module_enabled") is False:
            warning = f"来源 {binding.capability_id} 当前不可用（{availability.get('reason') or availability.get('status') or 'unavailable'}）"
        summary = binding_summary(binding, view_id=target_view, actions=["read"])
        return {
            "card_type": vtype,
            "heading": heading,
            "card_def": card_def,
            "source": source_rid or binding.resource_id,
            "capability_id": binding.capability_id,
            "plugin_id": binding.plugin_id,
            "resource_id": binding.resource_id,
            "local_id": binding.local_id,
            "unit": binding.unit,
            "time_window": binding.time_window,
            "scope": binding.scope,
            "timezone": binding.contract_summary.get("timezone") if isinstance(binding.contract_summary, dict) else None,
            "params": dict(binding.params),
            "permission": f"{binding.resource_id}:read",
            "provider_contract": {
                "capability_id": binding.capability_id,
                "plugin_id": binding.plugin_id,
                "resource_id": binding.resource_id,
                "local_id": binding.local_id,
                "params": dict(binding.params),
                "api_version": binding.api_version,
                "contract_version": binding.contract_version,
                "digest": binding_contract_digest(binding),
            },
            "reused_summary": summary,
            "warning": warning,
            "availability": availability,
            "instance_fields": {
                "card_def": card_def,
                "source": source_rid or binding.resource_id,
                "capability_id": binding.capability_id,
            },
        }

    def overview_summary(self, principal: Principal, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        page, bindings, layout = self._load_page_state("overview")
        state = summary_view(page, layout)
        revision = page_editor.revision(self.pages_dir, "overview")
        cards: List[Dict[str, Any]] = []
        for app_path in sorted(self.pages_dir.glob("*/app.json")):
            app_id = app_path.parent.name
            if app_id == "overview" or app_id.startswith("."):
                continue
            try:
                app_doc = json.loads(app_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for view in app_doc.get("views") or []:
                if not isinstance(view, dict) or view.get("type") not in ("Metric", "ChartCard"):
                    continue
                view_id = str(view.get("id") or "")
                if not view_id:
                    continue
                try:
                    info = self._overview_card_info({"target_app": app_id, "target_view": view_id, "params": {}}, principal, now_ts=now_ts)
                except BuilderError as exc:
                    if exc.status == 403:
                        continue
                    continue
                cards.append({
                    "app_id": app_id,
                    "app_label": app_doc.get("label") or app_id,
                    "app_route": app_doc.get("route") or f"/{app_id}",
                    "view_id": view_id,
                    "view_type": info["card_type"],
                    "heading": info["heading"],
                    "card_def": info["card_def"],
                    "source": info["source"],
                    "capability_id": info.get("capability_id"),
                    "unit": info.get("unit"),
                    "time_window": info.get("time_window"),
                    "scope": info.get("scope"),
                    "params": info.get("params") or {},
                })
        return {
            "ok": True,
            "revision": revision,
            "instances": state["instances"],
            "legacy_cards": state["legacy_cards"],
            "legacy_components": state["legacy_components"],
            "available_cards": cards,
        }

    def preview_overview(
        self,
        operations: Any,
        principal: Principal,
        *,
        expected_revision: Optional[str] = None,
        source_patch: Optional[Dict[str, Any]] = None,
        ttl_seconds: int = 900,
    ) -> Dict[str, Any]:
        if not principal.allows("write", "page:overview"):
            raise BuilderError("forbidden", 403, resource="page:overview", message="无权修改总览页面")
        current_page, current_bindings, current_layout = self._load_page_state("overview")
        current_rev = page_editor.revision(self.pages_dir, "overview")
        if expected_revision is not None and expected_revision != current_rev:
            raise BuilderError("revision_conflict", 409, page_id="overview", current_revision=current_rev)

        source_plan: Optional[Dict[str, Any]] = None
        source_preview: Optional[Dict[str, Any]] = None
        if source_patch is not None:
            if not isinstance(source_patch, dict):
                raise BuilderError("validation_failed", 422, field="source_patch", message="source_patch 必须是对象")
            allowed = {"app_id", "expected_revision", "operations"}
            unknown = sorted(set(source_patch) - allowed)
            if unknown:
                raise BuilderError("validation_failed", 422, fields=unknown, message=f"source_patch 不支持字段 {unknown}")
            source_preview = self.preview_patch(
                source_patch.get("app_id"),
                source_patch.get("expected_revision"),
                source_patch.get("operations"),
                principal,
                ttl_seconds=ttl_seconds,
            )
            with self._plans_lock:
                source_plan = self._plans.pop(source_preview["plan_id"], None)
            if source_plan is None:
                raise BuilderError("plan_not_found", 404, message="源预览计划不存在")

        base_page = current_page
        base_bindings = current_bindings
        base_layout = current_layout
        base_rev = current_rev
        if source_plan is not None and source_plan.get("overview_patch"):
            sp_overview = source_plan["overview_patch"]
            files = sp_overview["compiled_files"]
            base_page = copy.deepcopy(files["page.json"])
            base_bindings = copy.deepcopy(files.get("binding.json") or {})
            base_layout = copy.deepcopy(files["layout.json"])
            base_rev = sp_overview["expected_revision"]

        def _validate(inst: Dict[str, Any], is_new: bool) -> Dict[str, Any]:
            try:
                return self._overview_card_info(inst, principal)
            except BuilderError as exc:
                details = {k: v for k, v in exc.details.items() if k not in ("message", "app_id", "view_id")}
                details["http_status"] = exc.status
                raise InstanceError(exc.reason, str(exc), **details) from exc

        try:
            instances, new_page, new_layout, info = apply_instance_operations(base_page, base_layout, operations, _validate)
        except InstanceError as exc:
            details = dict(exc.details)
            status = int(details.pop("http_status", 404 if exc.reason in ("unknown_instance", "unknown_component", "unknown_target") else 422))
            failed_index = details.pop("failed_index", None)
            raise BuilderError(exc.reason, status, failed_index=failed_index, current_revision=current_rev, message=exc.message, **details) from exc

        try:
            page_editor.validate_config(new_page.get("components") or [], base_bindings, new_layout, self.instance_dir / "components")
            page_editor.validate_protection("overview", new_page.get("components") or [], base_bindings)
        except (ValueError, page_txn.TxnError) as exc:
            raise BuilderError("invalid_overview_layout", 422, message=f"总览布局校验失败: {exc}") from exc

        overview_patch = {
            "expected_revision": base_rev,
            "compiled_files": {
                "page.json": new_page,
                "binding.json": base_bindings,
                "layout.json": new_layout,
            },
        }
        provider_contracts: List[Dict[str, Any]] = []
        permissions: set[str] = set()
        reused_summaries: List[Dict[str, Any]] = []
        warnings: List[str] = []
        seen_binding_keys: set[str] = set()
        for meta in info["validated"].values():
            permissions.add(meta["permission"])
            contract = meta.get("provider_contract")
            if contract:
                key = _canonical({"capability_id": contract["capability_id"], "params": contract["params"], "digest": contract["digest"]})
                if key not in seen_binding_keys:
                    seen_binding_keys.add(key)
                    provider_contracts.append(contract)
            if meta.get("reused_summary"):
                reused_summaries.append(meta["reused_summary"])
            if meta.get("warning"):
                warnings.append(meta["warning"])

        if source_plan is not None:
            compiled = copy.deepcopy(source_plan["compiled"])
            existing_contracts = list(compiled.get("provider_contracts") or [])
            for contract in existing_contracts:
                key = _canonical({"capability_id": contract["capability_id"], "params": contract["params"], "digest": contract["digest"]})
                if key not in seen_binding_keys:
                    seen_binding_keys.add(key)
                    provider_contracts.append(contract)
            compiled["provider_contracts"] = provider_contracts
            compiled["permissions_required"] = sorted(set(compiled.get("permissions_required") or []) | permissions)
            compiled["reused_capabilities"] = list(compiled.get("reused_capabilities") or []) + reused_summaries
            warnings = list(source_preview.get("warnings") or []) + warnings if source_preview else warnings
            compiled["compiled_digest"] = _sha256({
                "source": source_plan["compiled"]["compiled_digest"],
                "overview": overview_patch["compiled_files"],
                "bindings": sorted((c["capability_id"], c["digest"]) for c in provider_contracts),
            })
            plan = copy.deepcopy(source_plan)
            plan_id = "plan-" + secrets.token_hex(12)
            expires_at = time.time() + max(1, int(ttl_seconds))
            plan.update({"plan_id": plan_id, "overview_patch": overview_patch, "expires_at": expires_at, "compiled": compiled})
            with self._plans_lock:
                self._plans[plan_id] = plan
            affected = [source_plan["app_id"], "overview"]
            source_diff = source_preview.get("diff_summary") if source_preview else []
        else:
            permissions.add("page:overview:write")
            compiled = {
                "app_id": "overview",
                "route": "/",
                "label": "协作总览",
                "datasets_to_create": [],
                "datasets_reused": [],
                "source_contracts": {},
                "provider_contracts": provider_contracts,
                "reused_capabilities": reused_summaries,
                "writes": [{"view_id": "overview", "source": "page:overview", "actions": ["update"]}],
                "dataset_evolutions": [],
                "permissions_required": sorted(permissions),
                "compiled_files": {},
                "compiled_digest": _sha256({"overview": overview_patch["compiled_files"], "bindings": sorted((c["capability_id"], c["digest"]) for c in provider_contracts)}),
            }
            plan_id = "plan-" + secrets.token_hex(12)
            expires_at = time.time() + max(1, int(ttl_seconds))
            plan = {
                "plan_id": plan_id,
                "mode": "overview",
                "principal_id": principal.principal_id,
                "workspace_root": str(self.instance_dir.resolve()),
                "app_id": "overview",
                "expected_revision": base_rev,
                "overview_patch": overview_patch,
                "expires_at": expires_at,
                "compiled": compiled,
                "instances": instances,
                "summary": "已更新总览卡片",
            }
            with self._plans_lock:
                self._plans[plan_id] = plan
            affected = ["overview"]
            source_diff = []

        out: Dict[str, Any] = {
            "ok": True,
            "mode": "overview",
            "plan_id": plan_id,
            "expires_at": expires_at,
            "expected_revision": base_rev,
            "expected_overview_revision": base_rev,
            "affected_pages": affected,
            "overview_diff": info["diff"],
            "diff_summary": info["diff"],
            "instances": instances,
            "reused_capabilities": reused_summaries,
            "permissions_required": compiled["permissions_required"],
            "compiled_digest": compiled["compiled_digest"],
            "warnings": warnings,
        }
        if source_preview is not None:
            out["source_patch"] = {
                "app_id": source_preview.get("app_id"),
                "expected_revision": source_preview.get("expected_revision"),
                "diff_summary": source_diff,
                "metric_summaries": source_preview.get("metric_summaries") or [],
                "dataset_evolutions": source_preview.get("dataset_evolutions") or [],
            }
        return out

    def _load_page_state(self, page_id: str) -> tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        state = page_txn.read_state(self.pages_dir, page_id)
        out: Dict[str, Dict[str, Any]] = {}
        for name in page_txn.FILES:
            if state.get(name) is not None:
                out[name] = copy.deepcopy(state[name])
            else:
                src = BUILTIN_DIR / page_id / name
                if src.is_file():
                    out[name] = json.loads(src.read_text(encoding="utf-8"))
                elif name == "page.json":
                    raise BuilderError("page_not_found", 404, page_id=page_id, message=f"页面 {page_id!r} 不存在")
                else:
                    out[name] = {}
        norm_layout = regions.normalize(out["layout.json"])
        return out["page.json"], out["binding.json"], {
            "revision": str(out["layout.json"].get("revision") or "0"),
            "desktop": norm_layout.get("desktop") or [],
            "mobile": norm_layout.get("mobile") or [],
        }

    def resolve_view_ref(
        self,
        app_id: str,
        view_id: str,
        principal: Principal,
        *,
        now_ts: Optional[float] = None,
        params_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_app_id", 422, field="app_id")
        if not isinstance(view_id, str) or not APP_ID_RE.fullmatch(view_id):
            raise BuilderError("unknown_target", 404, target=view_id, message="无效视图 ID")
        app_path = self.pages_dir / app_id / "app.json"
        if not app_path.is_file():
            raise BuilderError("source_unavailable", 404, app_id=app_id, view_id=view_id, message=f"源应用 {app_id!r} 不可用")
        try:
            app_doc = json.loads(app_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BuilderError("source_unavailable", 404, app_id=app_id, view_id=view_id, message=f"源应用配置不可读: {exc}") from exc

        target_view = next((v for v in (app_doc.get("views") or []) if isinstance(v, dict) and v.get("id") == view_id), None)
        if target_view is None:
            raise BuilderError("source_unavailable", 404, app_id=app_id, view_id=view_id, message=f"源视图 {app_id}.{view_id} 不存在或已移除")

        source_rid = str(target_view.get("source") or "")
        api_ver = str(target_view.get("api_version") or SUPPORTED_CAPABILITY_API_VERSION)
        if api_ver != SUPPORTED_CAPABILITY_API_VERSION:
            raise BuilderError(
                "incompatible_version",
                409,
                app_id=app_id,
                view_id=view_id,
                capability_id=target_view.get("capability_id") or source_rid,
                expected_api_version=SUPPORTED_CAPABILITY_API_VERSION,
                actual_api_version=api_ver,
                preserved_source=source_rid,
                message=f"视图 {app_id}.{view_id} 协议版本 {api_ver!r} 不兼容，已保留原引用",
            )
        if not is_dataset_resource(source_rid):
            view_for_resolve = target_view
            if params_override is not None:
                if not isinstance(params_override, dict):
                    raise BuilderError("validation_failed", 422, field="params", message="params 必须是对象")
                if params_override:
                    base_params = target_view.get("params") if isinstance(target_view.get("params"), dict) else {}
                    view_for_resolve = {**target_view, "params": {**base_params, **params_override}}
            try:
                binding = self._resolve_provider_view(view_for_resolve, now_ts=now_ts)
            except BuilderError as exc:
                raise BuilderError(
                    exc.reason, exc.status, app_id=app_id, view_id=view_id,
                    preserved_source=source_rid, **exc.details,
                ) from exc
            except ProviderError as exc:
                raise self._apply_provider_contract_error(exc, app_id=app_id, view_id=view_id, source=source_rid) from exc
            if not principal.allows("read", binding.resource_id):
                raise BuilderError(
                    "forbidden", 403, resource=binding.resource_id, app_id=app_id, view_id=view_id,
                    message=f"无权读取来源 {binding.resource_id}",
                )
            stored_version = str(target_view.get("contract_version") or "")
            if stored_version and binding.contract_version and stored_version != binding.contract_version:
                raise BuilderError(
                    "incompatible_version", 409, app_id=app_id, view_id=view_id,
                    capability_id=binding.capability_id, preserved_source=source_rid,
                    expected_contract_version=stored_version, actual_contract_version=binding.contract_version,
                    message=f"来源能力 {binding.capability_id!r} 契约版本 {binding.contract_version!r} 不兼容，已保留原引用",
                )
            try:
                result = read_capability_binding(binding, self._provider_context(now_ts))
            except ProviderError as exc:
                if exc.reason in ("provider_unavailable", "provider_error"):
                    raise BuilderError(
                        "source_unavailable", 503, app_id=app_id, view_id=view_id,
                        resource=binding.resource_id, capability_id=binding.capability_id,
                        preserved_source=source_rid, message=str(exc),
                    ) from exc
                raise self._apply_provider_contract_error(exc, app_id=app_id, view_id=view_id, source=source_rid) from exc
            except Exception as exc:
                raise BuilderError(
                    "source_unavailable", 503, app_id=app_id, view_id=view_id,
                    resource=binding.resource_id, capability_id=binding.capability_id,
                    preserved_source=source_rid, message=str(exc),
                ) from exc
            vtype = str(target_view.get("type") or "Metric")
            metric = dict(result)
            metric["op"] = "projection"
            metric["capability_id"] = binding.capability_id
            metric["local_id"] = binding.local_id
            if binding.kind == "projection":
                metric["projection"] = binding.local_id
            metric["label"] = str(target_view.get("heading") or binding.label)
            data_available = metric.get("data_available")
            if data_available is None:
                data_available = metric.get("value") is not None
            metric["data_available"] = bool(data_available)
            metric["defined"] = bool(metric.get("defined", data_available))
            metric.setdefault("status", "ready" if data_available else "data_unavailable")
            metric.setdefault("reason", "ok" if data_available else "empty")
            metric["value_is_zero"] = bool(metric.get("value_is_zero", bool(data_available and metric.get("value") == 0)))
            metric["unit"] = metric.get("unit") or binding.unit
            metric["time_window"] = metric.get("time_window") or binding.time_window
            metric["scope"] = metric.get("scope") or binding.scope
            metric["timezone"] = metric.get("timezone")
            metric["date"] = metric.get("date")
            metric["updated_at"] = metric.get("updated_at")
            metric["retained_snapshot"] = bool(metric.get("retained_snapshot", False))
            metric["health"] = metric.get("health")
            metric["total"] = metric.get("total", 1 if data_available else 0)
            source_kind = "projection" if self._is_legacy_usage_view(target_view) else "provider"
            return {
                "ok": True,
                "view_type": vtype,
                "source_kind": source_kind,
                "source": source_rid or binding.resource_id,
                "card_def": target_view.get("card_def") or f"{binding.plugin_id}:{vtype}:{binding.local_id}",
                "instance_id": target_view.get("instance_id") or view_id,
                **({"projection": binding.local_id} if binding.kind == "projection" else {}),
                "capability_id": binding.capability_id,
                "plugin_id": binding.plugin_id,
                "local_id": binding.local_id,
                "params": dict(binding.params),
                "api_version": str(target_view.get("api_version") or binding.api_version),
                "contract_version": binding.contract_version,
                "source_label": binding.source_label,
                "usage_module": bool(binding.status_family),
                "app_id": app_id,
                "view_id": view_id,
                "app_label": app_doc.get("label") or app_id,
                "app_route": app_doc.get("route") or f"/{app_id}",
                "dataset_revision": 0,
                "metric": metric,
            }

        if params_override:
            raise BuilderError("validation_failed", 422, field="params", message="数据集视图不支持实例参数")
        if not principal.allows("read", source_rid):
            raise BuilderError("forbidden", 403, resource=source_rid, app_id=app_id, view_id=view_id, message=f"无权读取数据集 {source_rid}")

        ds_id = source_rid[len(RESOURCE_PREFIX):]
        ds_store = self._dataset_store()
        vtype = str(target_view.get("type") or "Metric")
        if vtype == "ChartCard":
            chart_cfg = target_view.get("chart") or {}
            try:
                agg = ds_store.aggregate(
                    ds_id,
                    op="group_by",
                    group_by=chart_cfg.get("group_by"),
                    metric_op=str(chart_cfg.get("metric_op") or "count"),
                    metric_field=chart_cfg.get("metric_field"),
                    label=str(chart_cfg.get("label") or target_view.get("heading") or view_id),
                )
            except DatasetError as exc:
                if exc.status == 404:
                    raise BuilderError(
                        "source_unavailable",
                        404,
                        app_id=app_id,
                        view_id=view_id,
                        preserved_source=source_rid,
                        capability_id=target_view.get("capability_id") or source_rid,
                        message=f"原数据源 {source_rid} 不可用，已保留原引用",
                    ) from exc
                raise BuilderError(exc.reason, exc.status, **exc.details) from exc
            return {
                "ok": True,
                "view_type": "ChartCard",
                "card_def": target_view.get("card_def") or "core.datasets:ChartCard",
                "instance_id": target_view.get("instance_id") or view_id,
                "app_id": app_id,
                "view_id": view_id,
                "app_label": app_doc.get("label") or app_id,
                "app_route": app_doc.get("route") or f"/{app_id}",
                "source": source_rid,
                "dataset_revision": agg["dataset_revision"],
                "chart": agg["data"],
            }

        metric_cfg = target_view.get("metric") or {}
        try:
            agg = ds_store.aggregate(
                ds_id,
                op=str(metric_cfg.get("op") or "count"),
                field=metric_cfg.get("field"),
                label=str(metric_cfg.get("label") or target_view.get("heading") or view_id),
            )
        except DatasetError as exc:
            if exc.status == 404:
                raise BuilderError(
                    "source_unavailable",
                    404,
                    app_id=app_id,
                    view_id=view_id,
                    preserved_source=source_rid,
                    capability_id=target_view.get("capability_id") or source_rid,
                    message=f"原数据源 {source_rid} 不可用，已保留原引用",
                ) from exc
            raise BuilderError(exc.reason, exc.status, **exc.details) from exc

        return {
            "ok": True,
            "view_type": "Metric",
            "card_def": target_view.get("card_def") or "core.datasets:Metric",
            "instance_id": target_view.get("instance_id") or view_id,
            "app_id": app_id,
            "view_id": view_id,
            "app_label": app_doc.get("label") or app_id,
            "app_route": app_doc.get("route") or f"/{app_id}",
            "source": source_rid,
            "dataset_revision": agg["dataset_revision"],
            "metric": agg["data"],
        }

    def preview_patch(
        self,
        app_id: Optional[str],
        expected_revision: Optional[str],
        operations: Any,
        principal: Principal,
        *,
        ttl_seconds: int = 900,
    ) -> Dict[str, Any]:
        if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_app_id", 422, field="app_id")
        app_path = self.pages_dir / app_id / "app.json"
        if not app_path.is_file():
            raise BuilderError("app_not_found", 404, app_id=app_id, message=f"应用 {app_id!r} 不存在或非 app.json 托管")
        if "write" not in principal.permissions:
            raise BuilderError("forbidden", 403, app_id=app_id, message="当前凭据无写权限")
        if not principal.allows("write", "page:" + app_id):
            raise BuilderError("forbidden", 403, app_id=app_id, resource="page:" + app_id, message="当前凭据无权修改该页面")

        current_rev = page_editor.revision(self.pages_dir, app_id)
        if not isinstance(expected_revision, str) or expected_revision != current_rev:
            raise BuilderError(
                "revision_conflict",
                409,
                app_id=app_id,
                current_revision=current_rev,
                message="配置版本已变更，请重新读取后再修改",
            )

        if not isinstance(operations, list) or not operations:
            raise BuilderError("validation_failed", 422, field="operations", message="operations 必须是非空数组")
        _check_forbidden_keys(operations, "operations")

        app_doc = json.loads(app_path.read_text(encoding="utf-8"))
        views: List[Dict[str, Any]] = json.loads(_canonical(app_doc.get("views") or []))
        for v in views:
            api_ver = str(v.get("api_version") or SUPPORTED_CAPABILITY_API_VERSION)
            if api_ver != SUPPORTED_CAPABILITY_API_VERSION:
                raise BuilderError(
                    "incompatible_version",
                    409,
                    app_id=app_id,
                    view_id=v.get("id"),
                    capability_id=v.get("capability_id") or v.get("source"),
                    expected_api_version=SUPPORTED_CAPABILITY_API_VERSION,
                    actual_api_version=api_ver,
                    preserved_source=v.get("source"),
                    current_revision=current_rev,
                    message=f"视图 {app_id}.{v.get('id')} 协议版本 {api_ver!r} 不兼容，请先迁移",
                )
        diff_summary: List[str] = []
        cascade_unpinned: List[str] = []

        ds_store = self._dataset_store()
        source_contracts: Dict[str, str] = {}
        resolved_schemas: Dict[str, Dict[str, Any]] = {}
        for cid, meta in (app_doc.get("datasets") or {}).items():
            rid = meta.get("resource") or (RESOURCE_PREFIX + cid)
            if (self.datasets_dir / cid / "schema.json").exists():
                if not principal.allows("read", rid):
                    raise BuilderError("forbidden", 403, resource=rid, failed_index=0, current_revision=current_rev)
                desc = ds_store.describe(cid)
                resolved_schemas[rid] = desc
                source_contracts[rid] = _sha256(desc)
        dataset_evolutions: List[Dict[str, Any]] = []

        overview_rev: Optional[str] = None
        overview_page: Optional[Dict[str, Any]] = None
        overview_bindings: Optional[Dict[str, Any]] = None
        overview_layout: Optional[Dict[str, Any]] = None
        overview_touched = False

        def _ensure_overview_loaded() -> tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
            nonlocal overview_rev, overview_page, overview_bindings, overview_layout
            if overview_page is None:
                overview_rev = page_editor.revision(self.pages_dir, "overview")
                overview_page, overview_bindings, overview_layout = self._load_page_state("overview")
            return overview_page, overview_bindings, overview_layout  # type: ignore[return-value]

        for idx, op_item in enumerate(operations):
            try:
                if not isinstance(op_item, dict):
                    raise BuilderError("validation_failed", 422, message="patch 项必须是对象")
                action = op_item.get("action")
                if action == "add":
                    new_view = op_item.get("view", {k: v for k, v in op_item.items() if k not in ("action", "position")})
                    if not isinstance(new_view, dict):
                        raise BuilderError("validation_failed", 422, field="view")
                    vid = new_view.get("id")
                    if not vid or any(v["id"] == vid for v in views):
                        raise BuilderError("duplicate_view_id", 422, id=vid, message=f"视图 ID {vid!r} 无效或已存在")
                    views = self._insert_position(views, new_view, op_item.get("position"))
                    diff_summary.append(f"add:{vid}")
                elif action == "move":
                    target = op_item.get("target")
                    t_idx = next((i for i, v in enumerate(views) if v["id"] == target), None)
                    if t_idx is None:
                        raise BuilderError("unknown_target", 404, target=target, message=f"目标视图 {target!r} 不存在")
                    item = views.pop(t_idx)
                    views = self._insert_position(views, item, op_item.get("position"))
                    diff_summary.append(f"move:{target}")
                elif action == "update":
                    target = op_item.get("target")
                    t_idx = next((i for i, v in enumerate(views) if v["id"] == target), None)
                    if t_idx is None:
                        raise BuilderError("unknown_target", 404, target=target, message=f"目标视图 {target!r} 不存在")
                    allowed_update = {
                        "heading", "actions", "roles", "frame", "metric", "chart", "columns",
                        "default_sort", "default_filter", "limit", "group_field", "title_field",
                        "meta_fields", "child_view", "params", "display", "card", "readonly", "annotations",
                    }
                    patch_fields = op_item.get("patch") if isinstance(op_item.get("patch"), dict) else {
                        k: v for k, v in op_item.items() if k not in ("action", "target")
                    }
                    unknown = sorted(k for k in patch_fields if k not in allowed_update)
                    if unknown:
                        raise BuilderError("validation_failed", 422, fields=unknown, message=f"update 不支持字段 {unknown}")
                    views[t_idx] = {**views[t_idx], **patch_fields}
                    diff_summary.append(f"update:{target}")
                elif action == "remove":
                    target = op_item.get("target")
                    t_idx = next((i for i, v in enumerate(views) if v["id"] == target), None)
                    if t_idx is None:
                        raise BuilderError("unknown_target", 404, target=target, message=f"目标视图 {target!r} 不存在")
                    if views[t_idx].get("protected"):
                        raise BuilderError("protected_slot", 422, target=target, message=f"受保护的核心视图 {target!r} 不可移除")
                    views.pop(t_idx)
                    # Cascade-clean selection references pointing to removed view
                    for v in views:
                        if v.get("selection") == target:
                            v.pop("selection", None)
                    ov_p, ov_b, ov_l = _ensure_overview_loaded()
                    matched_refs = [
                        c["id"] for c in (ov_p.get("components") or [])
                        if isinstance(c, dict) and c.get("type") == "ViewRef"
                        and (c.get("props") or {}).get("targetApp") == app_id
                        and (c.get("props") or {}).get("targetView") == target
                    ]
                    if matched_refs:
                        matched_set = set(matched_refs)
                        ov_p["components"] = [c for c in ov_p["components"] if c.get("id") not in matched_set]
                        for cid in matched_refs:
                            ov_b.pop(cid, None)
                            ov_l["desktop"] = regions.remove_from_regions(ov_l["desktop"], cid)
                            ov_l["mobile"] = regions.remove_from_regions(ov_l["mobile"], cid)
                            cascade_unpinned.append(cid)
                            diff_summary.append(f"cascade_unpin:{cid}")
                        overview_touched = True
                    diff_summary.append(f"remove:{target}")
                elif action == "evolve_dataset":
                    raw_ds = str(op_item.get("dataset") or "")
                    ds_rid = raw_ds if is_dataset_resource(raw_ds) else (RESOURCE_PREFIX + raw_ds)
                    if not is_dataset_resource(ds_rid):
                        raise BuilderError("unknown_source", 422, dataset=raw_ds)
                    ds_id = ds_rid[len(RESOURCE_PREFIX):]
                    if not (self.datasets_dir / ds_id / "schema.json").exists():
                        raise BuilderError("unknown_source", 404, dataset=raw_ds, message=f"数据集 {raw_ds!r} 不存在")
                    if not principal.allows("write", ds_rid):
                        raise BuilderError("forbidden", 403, resource=ds_rid, message=f"无权修改数据集 {ds_rid} 结构")
                    changes = op_item.get("changes")
                    try:
                        cur_desc = ds_store.describe(ds_id)
                        dry = ds_store.evolve_schema(ds_id, changes, dry_run=True)
                    except DatasetError as exc:
                        raise BuilderError(exc.reason, exc.status, **exc.details) from exc
                    source_contracts.setdefault(ds_rid, _sha256(cur_desc))
                    evolved_schema = dry["schema"]
                    resolved_schemas[ds_rid] = {
                        **cur_desc,
                        "version": evolved_schema["version"],
                        "fields": evolved_schema["fields"],
                    }
                    dataset_evolutions.append({
                        "dataset_id": ds_id,
                        "resource": ds_rid,
                        "expected_schema_version": cur_desc["version"],
                        "changes": changes,
                    })
                    diff_summary.append(f"evolve_dataset:{ds_id}")
                elif action == "pin_to_overview":
                    target = op_item.get("target")
                    t_view = next((v for v in views if v.get("id") == target), None)
                    if t_view is None:
                        raise BuilderError("unknown_target", 404, target=target, message=f"目标视图 {target!r} 不存在")
                    if t_view.get("type") not in ("Metric", "ChartCard"):
                        raise BuilderError("unsupported_pin_target", 422, target=target, message="目前仅支持将 Metric 或 ChartCard 视图固定到总览")
                    raw_src = str(t_view.get("source") or "")
                    if is_dataset_resource(raw_src):
                        src_rid = raw_src
                        if not (self.datasets_dir / src_rid[len(RESOURCE_PREFIX):] / "schema.json").exists():
                            raise BuilderError("unknown_source", 422, source=raw_src, message=f"未知数据源: {raw_src!r}")
                        if not principal.allows("read", src_rid):
                            raise BuilderError("forbidden", 403, resource=src_rid, message=f"无权读取数据集 {src_rid}")
                    else:
                        try:
                            binding = self._resolve_provider_view(t_view)
                        except ProviderError as exc:
                            raise self._compile_provider_error(exc, field="pin_to_overview", raw_source=raw_src) from exc
                        if not principal.allows("read", binding.resource_id):
                            raise BuilderError("forbidden", 403, resource=binding.resource_id, message=f"无权读取来源 {binding.resource_id}")
                    ov_p, _, ov_l = _ensure_overview_loaded()
                    existing_comps = ov_p.get("components") or []
                    if any(
                        isinstance(c, dict) and c.get("type") == "ViewRef"
                        and (c.get("props") or {}).get("targetApp") == app_id
                        and (c.get("props") or {}).get("targetView") == target
                        for c in existing_comps
                    ):
                        raise BuilderError("already_pinned", 409, target=target, message=f"视图 {app_id}.{target} 已固定到总览")
                    default_ref = f"ref_{app_id}_{target}".replace("-", "_")[:40]
                    ref_id = str(op_item.get("ref_id") or default_ref)
                    if not APP_ID_RE.fullmatch(ref_id):
                        raise BuilderError("validation_failed", 422, field="ref_id", message=f"无效引用 ID: {ref_id!r}")
                    if any(isinstance(c, dict) and c.get("id") == ref_id for c in existing_comps):
                        raise BuilderError("already_pinned", 409, ref_id=ref_id, message=f"总览组件 ID {ref_id!r} 已存在")
                    heading = str(op_item.get("heading") or t_view.get("heading") or app_doc["label"])
                    ov_p["components"] = [
                        *existing_comps,
                        {
                            "id": ref_id,
                            "type": "ViewRef",
                            "props": {
                                "heading": heading,
                                "targetApp": app_id,
                                "targetView": target,
                                "frame": "card",
                            },
                        },
                    ]
                    pin_size = [6, 4] if t_view.get("type") == "ChartCard" else [4, 2]
                    ov_l["desktop"] = regions.add_to_first_region(ov_l["desktop"], ref_id, size=pin_size)
                    ov_l["mobile"] = regions.add_to_first_region(ov_l["mobile"], ref_id, size=pin_size)
                    overview_touched = True
                    diff_summary.append(f"pin_to_overview:{target}->{ref_id}")
                elif action == "unpin_from_overview":
                    target = op_item.get("target")
                    ov_p, ov_b, ov_l = _ensure_overview_loaded()
                    matched_refs = [
                        c["id"] for c in (ov_p.get("components") or [])
                        if isinstance(c, dict) and c.get("type") == "ViewRef"
                        and (c.get("props") or {}).get("targetApp") == app_id
                        and (c.get("id") == target or (c.get("props") or {}).get("targetView") == target)
                    ]
                    if not matched_refs:
                        raise BuilderError("unknown_target", 404, target=target, message=f"总览中不存在引用 {target!r}")
                    matched_set = set(matched_refs)
                    ov_p["components"] = [c for c in ov_p["components"] if c.get("id") not in matched_set]
                    for cid in matched_refs:
                        ov_b.pop(cid, None)
                        ov_l["desktop"] = regions.remove_from_regions(ov_l["desktop"], cid)
                        ov_l["mobile"] = regions.remove_from_regions(ov_l["mobile"], cid)
                    overview_touched = True
                    diff_summary.append(f"unpin_from_overview:{target}")
                else:
                    raise BuilderError("invalid_action", 422, action=action, message=f"不支持的 patch 动作: {action!r}")
            except BuilderError as exc:
                raise BuilderError(
                    exc.reason,
                    exc.status,
                    **{**exc.details, "failed_index": idx, "current_revision": current_rev},
                ) from exc

        if not views:
            raise BuilderError(
                "protected_slot", 422, failed_index=len(operations) - 1, current_revision=current_rev,
                message="应用至少需保留一个有效视图",
            )

        try:
            compiled_components, app_views, layout_items, permissions_required, _, provider_bindings = self._compile_views(
                views, resolved_schemas, principal, app_doc["label"],
                project_slug=app_doc.get("project_slug"),
            )
            for ev in dataset_evolutions:
                permissions_required.add(f"{ev['resource']}:write")
        except BuilderError as exc:
            raise BuilderError(
                exc.reason,
                exc.status,
                **{**exc.details, "failed_index": len(operations) - 1, "current_revision": current_rev},
            ) from exc

        overview_patch: Optional[Dict[str, Any]] = None
        if overview_touched and not principal.allows("write", "page:overview"):
            raise BuilderError("forbidden", 403, resource="page:overview")
        if overview_touched and overview_page is not None and overview_bindings is not None and overview_layout is not None:
            try:
                page_editor.validate_config(
                    overview_page["components"],
                    overview_bindings,
                    overview_layout,
                    self.instance_dir / "components",
                )
                page_editor.validate_protection("overview", overview_page["components"], overview_bindings)
            except (ValueError, page_txn.TxnError) as exc:
                raise BuilderError("invalid_overview_layout", 422, message=f"总览布局校验失败: {exc}") from exc
            overview_patch = {
                "expected_revision": overview_rev,
                "compiled_files": {
                    "page.json": overview_page,
                    "binding.json": overview_bindings,
                    "layout.json": overview_layout,
                },
            }

        metric_summaries = [
            {
                "view_id": v["id"],
                "source": v["source"],
                "op": v["metric"]["op"],
                **({"field": v["metric"]["field"]} if v["metric"].get("field") else {}),
                "label": v["metric"]["label"],
                "unit": v["metric"].get("unit") or {"count": "条记录", "ratio": "%"}.get(v["metric"]["op"], ""),
                **({"time_window": v["metric"]["time_window"]} if "time_window" in v["metric"] else {}),
                **({"scope": v["metric"]["scope"]} if "scope" in v["metric"] else {}),
                **({"capability_id": v["metric"]["capability_id"]} if "capability_id" in v["metric"] else {}),
                **({"params": v["metric"]["params"]} if "params" in v["metric"] else {}),
            }
            for v in app_views
            if v.get("type") == "Metric" and isinstance(v.get("metric"), dict)
        ]

        next_app = {**app_doc, "views": app_views}
        self._sync_schemas(next_app, resolved_schemas)
        page_doc = {
            "formatVersion": 1,
            "schemaVersion": 1,
            "revision": "1",
            "id": app_id,
            "label": app_doc["label"],
            "route": app_doc["route"],
            "purpose": app_doc.get("purpose", app_doc["label"]),
            "schema": {"type": "object"},
            "components": compiled_components,
            "data": {},
        }
        region = {"id": "main", "mode": "columns", "columns": [{"width": 12, "items": layout_items}]}
        layout_doc = {"revision": "1", "desktop": [region], "mobile": [json.loads(_canonical(region))]}
        compiled_files = {
            "app.json": next_app,
            "page.json": page_doc,
            "binding.json": {},
            "layout.json": layout_doc,
        }
        provider_contracts = [
            {
                "capability_id": b["capability_id"],
                "plugin_id": b["plugin_id"],
                "resource_id": b["resource_id"],
                "local_id": b["local_id"],
                "params": dict(b["params"]),
                "api_version": b["api_version"],
                "contract_version": b["contract_version"],
                "digest": b["digest"],
            }
            for b in provider_bindings
        ]
        reused_capabilities = [b["summary"] for b in provider_bindings]
        warnings = [b["warning"] for b in provider_bindings if b.get("warning")]
        digest_input = {
            "app": compiled_files,
            **({"overview": overview_patch["compiled_files"]} if overview_patch else {}),
            "bindings": sorted((b["capability_id"], b["digest"]) for b in provider_bindings),
        }
        compiled_contracts = dict(source_contracts)
        for rid, desc in resolved_schemas.items():
            if "dataset_id" in desc and rid not in compiled_contracts:
                compiled_contracts[rid] = _sha256(desc)
        compiled = {
            "app_id": app_id,
            "route": app_doc["route"],
            "label": app_doc["label"],
            "datasets_to_create": [],
            "datasets_reused": [],
            "source_contracts": compiled_contracts,
            "provider_contracts": provider_contracts,
            "reused_capabilities": reused_capabilities,
            "writes": _writes_summary(app_views),
            "dataset_evolutions": dataset_evolutions,
            "permissions_required": sorted(permissions_required),
            "compiled_files": compiled_files,
            "compiled_digest": _sha256(digest_input),
        }

        plan_id = "plan-" + secrets.token_hex(12)
        expires_at = time.time() + max(1, int(ttl_seconds))
        with self._plans_lock:
            self._plans[plan_id] = {
                "plan_id": plan_id,
                "mode": "patch",
                "principal_id": principal.principal_id,
                "workspace_root": str(self.instance_dir.resolve()),
                "app_id": app_id,
                "expected_revision": expected_revision,
                "overview_patch": overview_patch,
                "expires_at": expires_at,
                "compiled": compiled,
            }

        affected_pages = [app_id, "overview"] if overview_patch else [app_id]
        out: Dict[str, Any] = {
            "ok": True,
            "mode": "patch",
            "plan_id": plan_id,
            "expires_at": expires_at,
            "app_id": app_id,
            "expected_revision": expected_revision,
            "affected_pages": affected_pages,
            "diff_summary": diff_summary,
            "metric_summaries": metric_summaries,
            "reused_capabilities": reused_capabilities,
            "writes": compiled.get("writes") or [],
            "cascade_unpinned": cascade_unpinned,
            "dataset_evolutions": [e["dataset_id"] for e in dataset_evolutions],
            "permissions_required": compiled["permissions_required"],
            "compiled_digest": compiled["compiled_digest"],
            "warnings": warnings,
        }
        if overview_patch:
            out["expected_overview_revision"] = overview_patch["expected_revision"]
        return out

    def _prune_overview(self, app_id: str, principal: Principal, keep: set[str]):
        ov_rev = page_editor.revision(self.pages_dir, "overview")
        ov_p, ov_b, ov_l = self._load_page_state("overview")
        matched_refs = [
            c["id"] for c in (ov_p.get("components") or [])
            if isinstance(c, dict) and c.get("type") == "ViewRef" and (c.get("props") or {}).get("targetApp") == app_id
            and c["props"].get("targetView") not in keep
        ]
        overview_patch: Optional[Dict[str, Any]] = None
        if matched_refs:
            if not principal.allows("write", "page:overview"):
                raise BuilderError("forbidden", 403, resource="page:overview")
            matched_set = set(matched_refs)
            ov_p["components"] = [c for c in ov_p["components"] if c.get("id") not in matched_set]
            for cid in matched_refs:
                ov_b.pop(cid, None)
                ov_l["desktop"] = regions.remove_from_regions(ov_l["desktop"], cid)
                ov_l["mobile"] = regions.remove_from_regions(ov_l["mobile"], cid)
            overview_patch = {
                "expected_revision": ov_rev,
                "compiled_files": {"page.json": ov_p, "binding.json": ov_b, "layout.json": ov_l},
            }

        return overview_patch, matched_refs

    @staticmethod
    def _sync_schemas(app, resolved):
        # The dataset owns the current contract, even on a page rollback.
        for cid, meta in app.get("datasets", {}).items():
            desc = resolved.get(meta.get("resource", RESOURCE_PREFIX + cid))
            if desc and meta.get("mode") == "managed":
                meta["schema"].update(version=desc["version"], fields=desc["fields"])

    def preview_rollback(
        self,
        app_id: Optional[str],
        expected_revision: Optional[str],
        principal: Principal,
        *,
        target_revision: Optional[str] = None,
        ttl_seconds: int = 900,
    ) -> Dict[str, Any]:
        if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_app_id", 422, field="app_id")
        app_dir = self.pages_dir / app_id
        app_path = app_dir / "app.json"
        if not app_path.is_file():
            raise BuilderError("app_not_found", 404, app_id=app_id, message=f"应用 {app_id!r} 不存在")
        if not principal.allows("write", "page:" + app_id):
            raise BuilderError("forbidden", 403, app_id=app_id)
        current_rev = page_editor.revision(self.pages_dir, app_id)
        if not isinstance(expected_revision, str) or expected_revision != current_rev:
            raise BuilderError("revision_conflict", 409, app_id=app_id, current_revision=current_rev)

        hist_dir = app_dir / ".history"
        if not hist_dir.is_dir():
            raise BuilderError("no_history", 404, app_id=app_id, message="尚无可回退的历史配置快照")
        if target_revision:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", target_revision):
                raise BuilderError("validation_failed", 422, field="target_revision")
            snap_path = hist_dir / f"{target_revision}.json"
            if not snap_path.is_file():
                raise BuilderError("history_not_found", 404, target_revision=target_revision, message="指定的历史版本不存在")
        else:
            snaps = sorted(hist_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not snaps:
                raise BuilderError("no_history", 404, app_id=app_id, message="尚无可回退的历史配置快照")
            snap_path = snaps[0]

        prev_app = json.loads(snap_path.read_text(encoding="utf-8"))
        ds_store = self._dataset_store()
        resolved_schemas: Dict[str, Dict[str, Any]] = {}
        for cid, meta in (prev_app.get("datasets") or {}).items():
            rid = meta.get("resource") or (RESOURCE_PREFIX + cid)
            if (self.datasets_dir / cid / "schema.json").exists():
                if not principal.allows("read", rid):
                    raise BuilderError("forbidden", 403, resource=rid)
                resolved_schemas[rid] = ds_store.describe(cid)

        compiled_components, app_views, layout_items, permissions_required, _, provider_bindings = self._compile_views(
            prev_app.get("views") or [], resolved_schemas, principal, prev_app.get("label") or app_id,
            project_slug=prev_app.get("project_slug"),
        )
        next_app = {**prev_app, "views": app_views}
        self._sync_schemas(next_app, resolved_schemas)
        keep = {v["id"] for v in app_views if v["type"] in ("Metric", "ChartCard")}
        overview_patch, unpinned = self._prune_overview(app_id, principal, keep)
        permissions_required.add(f"page:{app_id}:write")
        if overview_patch:
            permissions_required.add("page:overview:write")
        page_doc = {
            "formatVersion": 1,
            "schemaVersion": 1,
            "revision": "1",
            "id": app_id,
            "label": next_app["label"],
            "route": next_app["route"],
            "purpose": next_app.get("purpose", next_app["label"]),
            "schema": {"type": "object"},
            "components": compiled_components,
            "data": {},
        }
        region = {"id": "main", "mode": "columns", "columns": [{"width": 12, "items": layout_items}]}
        layout_doc = {"revision": "1", "desktop": [region], "mobile": [json.loads(_canonical(region))]}
        compiled_files = {"app.json": next_app, "page.json": page_doc, "binding.json": {}, "layout.json": layout_doc}
        provider_contracts = [
            {
                "capability_id": b["capability_id"],
                "plugin_id": b["plugin_id"],
                "resource_id": b["resource_id"],
                "local_id": b["local_id"],
                "params": dict(b["params"]),
                "api_version": b["api_version"],
                "contract_version": b["contract_version"],
                "digest": b["digest"],
            }
            for b in provider_bindings
        ]
        reused_capabilities = [b["summary"] for b in provider_bindings]
        warnings = [b["warning"] for b in provider_bindings if b.get("warning")]
        compiled = {
            "app_id": app_id,
            "route": next_app["route"],
            "label": next_app["label"],
            "datasets_to_create": [],
            "datasets_reused": [],
            "source_contracts": {rid: _sha256(desc) for rid, desc in resolved_schemas.items() if "dataset_id" in desc},
            "provider_contracts": provider_contracts,
            "reused_capabilities": reused_capabilities,
            "writes": _writes_summary(app_views),
            "dataset_evolutions": [],
            "permissions_required": sorted(permissions_required),
            "compiled_files": compiled_files,
            "compiled_digest": _sha256({
                "app": compiled_files,
                "overview": overview_patch,
                "bindings": sorted((b["capability_id"], b["digest"]) for b in provider_bindings),
            }),
        }

        plan_id = "plan-" + secrets.token_hex(12)
        expires_at = time.time() + max(1, int(ttl_seconds))
        with self._plans_lock:
            self._plans[plan_id] = {
                "plan_id": plan_id,
                "mode": "rollback",
                "target_revision": snap_path.stem,
                "principal_id": principal.principal_id,
                "workspace_root": str(self.instance_dir.resolve()),
                "app_id": app_id,
                "expected_revision": expected_revision,
                "overview_patch": overview_patch,
                "expires_at": expires_at,
                "compiled": compiled,
            }
        return {
            "ok": True,
            "mode": "rollback",
            "plan_id": plan_id,
            "expires_at": expires_at,
            "app_id": app_id,
            "expected_revision": expected_revision,
            "target_revision": snap_path.stem,
            "affected_pages": [app_id, "overview"] if overview_patch else [app_id],
            "cascade_unpinned": unpinned,
            "reused_capabilities": reused_capabilities,
            "writes": compiled.get("writes") or [],
            "permissions_required": compiled["permissions_required"],
            "compiled_digest": compiled["compiled_digest"],
            "warnings": warnings,
        }

    def preview_delete(
        self,
        app_id: Optional[str],
        expected_revision: Optional[str],
        principal: Principal,
        *,
        delete_datasets: bool = False,
        ttl_seconds: int = 900,
    ) -> Dict[str, Any]:
        if type(delete_datasets) is not bool:
            raise BuilderError("validation_failed", 422, field="delete_datasets")
        if not isinstance(app_id, str) or not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_app_id", 422, field="app_id")
        app_path = self.pages_dir / app_id / "app.json"
        if not app_path.is_file():
            raise BuilderError("app_not_found", 404, app_id=app_id, message=f"应用 {app_id!r} 不存在")
        if not principal.allows("write", "page:" + app_id):
            raise BuilderError("forbidden", 403, app_id=app_id)
        current_rev = page_editor.revision(self.pages_dir, app_id)
        if not isinstance(expected_revision, str) or expected_revision != current_rev:
            raise BuilderError("revision_conflict", 409, app_id=app_id, current_revision=current_rev)

        app_doc = json.loads(app_path.read_text(encoding="utf-8"))
        managed_ds: List[str] = []
        for cid, meta in (app_doc.get("datasets") or {}).items():
            if isinstance(meta, dict) and meta.get("mode") == "managed" and (self.datasets_dir / cid / "schema.json").exists():
                managed_ds.append(cid)
        required = [f"page:{app_id}:write"]
        if delete_datasets:
            self._check_shared(app_id, managed_ds)
            for cid in managed_ds:
                required.append(RESOURCE_PREFIX + cid + ":write")
                if not principal.allows("write", RESOURCE_PREFIX + cid):
                    raise BuilderError("forbidden", 403, resource=RESOURCE_PREFIX + cid)

        overview_patch, matched_refs = self._prune_overview(app_id, principal, set())
        if overview_patch:
            required.append("page:overview:write")

        plan_id = "plan-" + secrets.token_hex(12)
        expires_at = time.time() + max(1, int(ttl_seconds))
        compiled = {
            "app_id": app_id,
            "route": app_doc.get("route") or f"/{app_id}",
            "label": app_doc.get("label") or app_id,
            "datasets_to_create": [],
            "datasets_reused": [],
            "source_contracts": {},
            "dataset_evolutions": [],
            "permissions_required": required,
            "compiled_files": {},
            "compiled_digest": _sha256({"delete": app_id, "refs": matched_refs, "delete_datasets": delete_datasets}),
        }
        with self._plans_lock:
            self._plans[plan_id] = {
                "plan_id": plan_id,
                "mode": "delete",
                "delete_datasets": delete_datasets,
                "datasets_target": managed_ds if delete_datasets else [],
                "datasets_preserved": [] if delete_datasets else managed_ds,
                "principal_id": principal.principal_id,
                "workspace_root": str(self.instance_dir.resolve()),
                "app_id": app_id,
                "expected_revision": expected_revision,
                "overview_patch": overview_patch,
                "expires_at": expires_at,
                "compiled": compiled,
            }
        affected = [app_id, "overview"] if overview_patch else [app_id]
        return {
            "ok": True,
            "mode": "delete",
            "plan_id": plan_id,
            "expires_at": expires_at,
            "app_id": app_id,
            "expected_revision": expected_revision,
            "affected_pages": affected,
            "cascade_unpinned": matched_refs,
            "datasets_preserved": [] if delete_datasets else [RESOURCE_PREFIX + c for c in managed_ds],
            "datasets_to_delete": [RESOURCE_PREFIX + c for c in managed_ds] if delete_datasets else [],
            "compiled_digest": compiled["compiled_digest"],
            "warnings": ["永久删除所列数据集，发布时须单独确认"] if delete_datasets else [],
        }

    def _check_shared(self, app_id, targets):
        resources = {RESOURCE_PREFIX + cid for cid in targets}
        for path in self.pages_dir.glob("*/app.json"):
            if path.parent.name == app_id or path.parent.name.startswith("."):
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
            used = {meta.get("resource") for meta in doc.get("datasets", {}).values()}
            for view in doc.get("views", []):
                used.add(view.get("source"))
                used.add((view.get("child_view") or {}).get("source"))
            if resources & used:
                raise BuilderError("dataset_in_use", 409, message="其他应用仍引用待删除的数据集")

    def _delete_paths(self, marker):
        # Stage beside each source so every rename stays on one filesystem.
        pid = marker["plan_id"]
        if not re.fullmatch(r"plan-[0-9a-f]{24}", pid):
            raise BuilderError("invalid_journal", 500)
        items = [(self.pages_dir, marker["app_id"])]
        for cid in marker["staged_datasets"]:
            if not DATASET_ID_RE.fullmatch(cid):
                raise BuilderError("invalid_journal", 500)
            items.append((self.datasets_dir, cid))
        return [(root / name, root / f".delete-{pid}-{name}") for root, name in items]

    def _finish_delete(self, marker, *, committed):
        for target, staged in reversed(self._delete_paths(marker)):
            if not staged.exists():
                continue
            if committed:
                shutil.rmtree(staged)
            elif target.exists():
                raise BuilderError("recovery_conflict", 409, message="恢复目标已存在，保留暂存数据")
            else:
                staged.rename(target)

    def _read_receipts_locked(self) -> Dict[str, Any]:
        path = self.instance_dir / ".builder_receipts.json"
        if not path.exists():
            return {"schema_version": 1, "receipts": {}}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("receipts"), dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
        raise BuilderError("invalid_receipts", 500, message="发布回执不可读，请恢复备份")

    def recover_unpublished(self) -> Optional[Dict[str, Any]]:
        if not (self.instance_dir / ".builder_publish.txn").exists():
            return None
        with self._builder_lock():
            return self._recover_locked()

    def _recover_locked(self) -> Optional[Dict[str, Any]]:
        txn = self.instance_dir / ".builder_publish.txn"
        if not txn.exists():
            return None
        marker = json.loads(txn.read_text(encoding="utf-8"))
        app_id = marker["app_id"]
        if not APP_ID_RE.fullmatch(app_id):
            raise BuilderError("invalid_journal", 500)
        prior = self._read_receipts_locked()["receipts"].get(marker.get("key"))
        # The atomic receipt replacement is the commit point.
        if prior and prior["plan_id"] == marker["plan_id"]:
            if "staged_datasets" in marker:
                self._finish_delete(marker, committed=True)
            txn.unlink()
            return {"recovered": True, "committed": True, "app_id": app_id}

        if marker.get("mode") in ("patch", "patch_two_page", "rollback", "overview"):
            for ds_id in marker.get("evolved_datasets") or []:
                if isinstance(ds_id, str) and DATASET_ID_RE.fullmatch(ds_id):
                    b_schema = self.datasets_dir / ds_id / ".backup" / "schema.json"
                    if b_schema.is_file():
                        _atomic_write(self.datasets_dir / ds_id / "schema.json", b_schema.read_text(encoding="utf-8"))
            for page in marker["pages"]:
                if page not in (app_id, "overview"):
                    raise BuilderError("invalid_journal", 500)
                with page_txn.page_lock(self.pages_dir, page):
                    if not (self.pages_dir / page / page_txn.BACKUP_DIR / "OK").exists():
                        raise BuilderError("missing_backup", 500)
                    page_txn.restore_backup(self.pages_dir, page)
                    (self.pages_dir / page / page_txn.TXN_NAME).unlink(missing_ok=True)
        elif marker.get("mode") == "delete":
            if "staged_datasets" in marker:
                self._finish_delete(marker, committed=False)
            for page in marker.get("pages") or []:
                if page == "overview":
                    with page_txn.page_lock(self.pages_dir, "overview"):
                        if (self.pages_dir / "overview" / page_txn.BACKUP_DIR / "OK").exists():
                            page_txn.restore_backup(self.pages_dir, "overview")
                            (self.pages_dir / "overview" / page_txn.TXN_NAME).unlink(missing_ok=True)
        elif marker.get("mode") == "create":
            # Only undo directories moved from our staging area. Never remove
            # pre-existing datasets or records added by another writer.
            for ds_id, inode in marker["created_datasets"].items():
                if not DATASET_ID_RE.fullmatch(ds_id):
                    raise BuilderError("invalid_journal", 500)
                directory = self.datasets_dir / ds_id
                if directory.exists() and directory.lstat().st_ino == inode:
                    with self._dataset_store()._locked(directory, exclusive=True):
                        records = json.loads((directory / "records.json").read_text(encoding="utf-8"))
                        if not records["dataset_revision"] and not records["records"]:
                            shutil.rmtree(directory)
            directory = self.pages_dir / app_id
            if directory.exists() and directory.lstat().st_ino == marker["page_inode"]:
                shutil.rmtree(directory)
            if "overview" in (marker.get("pages") or []):
                with page_txn.page_lock(self.pages_dir, "overview"):
                    if (self.pages_dir / "overview" / page_txn.BACKUP_DIR / "OK").exists():
                        page_txn.restore_backup(self.pages_dir, "overview")
                        (self.pages_dir / "overview" / page_txn.TXN_NAME).unlink(missing_ok=True)
        else:
            # Original create journals did not record ownership or a commit point.
            # Keep existing datasets even if they are empty.
            page_txn.recover(self.pages_dir, app_id)
        txn.unlink()
        return {"recovered": True, "app_id": app_id}

    def _save_app_history(self, app_id: str, rev: str) -> None:
        app_path = self.pages_dir / app_id / "app.json"
        if not app_path.is_file():
            return
        hist_dir = self.pages_dir / app_id / ".history"
        hist_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(hist_dir / f"{rev}.json", app_path.read_text(encoding="utf-8"))
        snaps = sorted(hist_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in snaps[10:]:
            old.unlink(missing_ok=True)

    def publish(
        self,
        plan_id: Optional[str],
        request_id: Optional[str],
        principal: Principal,
        *,
        fault_hook: Optional[Callable[[str], None]] = None,
        confirm_delete_datasets: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise BuilderError("validation_failed", 422, field="request_id", message="发布必须提供 request_id")
        if not isinstance(plan_id, str) or not plan_id.strip():
            raise BuilderError("validation_failed", 422, field="plan_id", message="发布必须提供 plan_id")
        if "write" not in principal.permissions:
            raise BuilderError("forbidden", 403, message="当前凭据无权发布应用")
        req_id = request_id.strip()
        pid = plan_id.strip()

        with self._builder_lock():
            self._recover_locked()
            receipts_doc = self._read_receipts_locked()
            rkey = f"{principal.principal_id}:{req_id}"
            prior = receipts_doc["receipts"].get(rkey)
            if prior is not None:
                if prior.get("plan_id") != pid:
                    raise BuilderError("idempotency_conflict", 409, request_id=req_id)
                return dict(prior["response"])

            with self._plans_lock:
                plan = self._plans.get(pid)
            if plan is None:
                raise BuilderError("plan_not_found", 404, plan_id=pid, message="预览计划不存在或已失效")
            if plan["principal_id"] != principal.principal_id or plan["workspace_root"] != str(self.instance_dir.resolve()):
                raise BuilderError("plan_mismatch", 403, plan_id=pid, message="预览计划与当前主体或工作空间不匹配")
            if time.time() > float(plan["expires_at"]):
                with self._plans_lock:
                    self._plans.pop(pid, None)
                raise BuilderError("plan_expired", 410, plan_id=pid, message="预览计划已过期，请重新预览")

            compiled = plan["compiled"]
            app_id = compiled["app_id"]
            mode = plan.get("mode") or "create"
            overview_only = mode == "overview"
            patch = mode in ("patch", "rollback", "overview")
            is_delete = mode == "delete"
            overview = plan.get("overview_patch")
            pages = ["overview"] if overview_only else ([app_id, "overview"] if overview else [app_id])
            if overview and not principal.allows("write", "page:overview"):
                raise BuilderError("forbidden", 403, resource="page:overview")
            if not patch and not is_delete:
                if compiled["datasets_to_create"] and not can_create_dataset(principal):
                    raise BuilderError("forbidden", 403)
                if (self.pages_dir / app_id).exists():
                    raise BuilderError("app_exists", 409, app_id=app_id)
            for requirement in compiled["permissions_required"]:
                resource, perm = requirement.rsplit(":", 1)
                if not principal.allows(perm, resource):
                    raise BuilderError("forbidden", 403, resource=resource)
            for rid, digest in compiled["source_contracts"].items():
                if not principal.allows("read", rid):
                    raise BuilderError("forbidden", 403, resource=rid)
                try:
                    current = self._dataset_store().describe(rid[len(RESOURCE_PREFIX):])
                except DatasetError as exc:
                    raise BuilderError(exc.reason, exc.status, **exc.details) from exc
                if _sha256(current) != digest:
                    raise BuilderError("revision_conflict", 409, resource=rid, message="数据契约已变化，请重新预览")
            for entry in compiled.get("provider_contracts") or []:
                resource_id = entry["resource_id"]
                if not principal.allows("read", resource_id):
                    raise BuilderError("forbidden", 403, resource=resource_id)
                try:
                    binding = resolve_capability_binding(
                        self.provider_registry,
                        self._provider_context(),
                        capability_id=entry.get("capability_id"),
                        resource_id=resource_id,
                        local_id=entry.get("local_id"),
                        params=entry.get("params") or {},
                    )
                except ProviderError as exc:
                    if exc.reason == "incompatible_version":
                        raise BuilderError(
                            "incompatible_version", 409, resource=entry.get("capability_id"),
                            message="来源能力版本不兼容，请重新预览",
                        ) from exc
                    raise BuilderError(
                        "revision_conflict", 409, resource=entry.get("capability_id"),
                        reason=exc.reason, message="来源能力契约已变化，请重新预览",
                    ) from exc
                if (
                    binding.api_version != entry.get("api_version")
                    or binding.contract_version != entry.get("contract_version")
                    or binding_contract_digest(binding) != entry.get("digest")
                ):
                    raise BuilderError(
                        "revision_conflict", 409, resource=entry.get("capability_id"),
                        message="来源能力契约已变化，请重新预览",
                    )

            txn = self.instance_dir / ".builder_publish.txn"
            evolved_ds_ids = [ev["dataset_id"] for ev in compiled.get("dataset_evolutions") or []]
            marker = {
                "mode": mode,
                "app_id": app_id,
                "pages": pages,
                "evolved_datasets": evolved_ds_ids,
                "key": rkey,
                "plan_id": pid,
            }
            try:
                with contextlib.ExitStack() as stack:
                    if is_delete:
                        for page in sorted(pages):
                            stack.enter_context(page_txn.page_lock(self.pages_dir, page))
                            expected = plan if page == app_id else overview
                            rev = page_editor.revision(self.pages_dir, page)
                            if rev != expected["expected_revision"]:
                                raise BuilderError("revision_conflict", 409, page_id=page, current_revision=rev)
                        targets = plan["datasets_target"]
                        if targets:
                            if confirm_delete_datasets != [RESOURCE_PREFIX + cid for cid in targets]:
                                raise BuilderError("confirmation_required", 409, field="confirm_delete_datasets")
                            self._check_shared(app_id, targets)
                            store = self._dataset_store()
                            for cid in sorted(targets):
                                stack.enter_context(store._locked(store._existing_dir(cid), exclusive=True))
                        marker["staged_datasets"] = targets
                        moves = self._delete_paths(marker)
                        if any(dest.exists() or src.is_symlink() for src, dest in moves):
                            raise BuilderError("recovery_conflict", 409)
                        if overview:
                            page_txn.backup_state(self.pages_dir, "overview")
                        _atomic_write(txn, json.dumps(marker))
                        if overview:
                            page_txn.commit_state(self.pages_dir, "overview", overview["compiled_files"])
                        for src, dest in moves:
                            src.rename(dest)
                            if fault_hook:
                                fault_hook("after_delete_stage")
                        if overview:
                            self.page_store.get_def("overview")
                        response = {
                            "ok": True,
                            "mode": "delete",
                            "app_id": app_id,
                            "affected_pages": pages,
                            "datasets_preserved": [RESOURCE_PREFIX + c for c in (plan.get("datasets_preserved") or [])],
                            "datasets_deleted": [RESOURCE_PREFIX + c for c in (plan.get("datasets_target") or [])],
                            "summary": f"已移除应用 {compiled['label']}",
                            "request_id": req_id,
                        }
                        receipts_doc["receipts"][rkey] = {"plan_id": pid, "response": response}
                        _atomic_write(self.instance_dir / ".builder_receipts.json",
                                      json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n")
                        if fault_hook:
                            fault_hook("after_receipt")
                        self._finish_delete(marker, committed=True)
                        txn.unlink()
                        if getattr(self.db, "event_bus", None) is not None:
                            self.db._publish("pages_changed", {"app_id": app_id, "affected_pages": pages, "deleted": True})
                        return response

                    if patch:
                        for page in sorted(pages):
                            stack.enter_context(page_txn.page_lock(self.pages_dir, page))
                            expected = overview if (page == "overview" and overview is not None) else plan
                            rev = page_editor.revision(self.pages_dir, page)
                            if rev != expected["expected_revision"]:
                                raise BuilderError("revision_conflict", 409, page_id=page, current_revision=rev)
                        for page in pages:
                            page_txn.backup_state(self.pages_dir, page)
                        _atomic_write(txn, json.dumps(marker))
                        ds_store = self._dataset_store()
                        for ev in compiled.get("dataset_evolutions") or []:
                            ds_store.evolve_schema(
                                ev["dataset_id"],
                                ev["changes"],
                                expected_schema_version=ev["expected_schema_version"],
                            )
                        if not overview_only:
                            self._save_app_history(app_id, plan["expected_revision"])
                            page_txn.commit_state(self.pages_dir, app_id, compiled["compiled_files"])
                            if fault_hook:
                                fault_hook("after_app_commit")
                        if overview:
                            page_txn.commit_state(self.pages_dir, "overview", overview["compiled_files"])
                            if fault_hook:
                                fault_hook("after_overview_commit")
                    else:
                        stage = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=self.instance_dir)))
                        staged_store = DatasetStore(stage / "datasets")
                        self._dataset_store()._ensure_root()
                        self.pages_dir.mkdir(parents=True, exist_ok=True)
                        if overview:
                            stack.enter_context(page_txn.page_lock(self.pages_dir, "overview"))
                            ov_rev = page_editor.revision(self.pages_dir, "overview")
                            if ov_rev != overview["expected_revision"]:
                                raise BuilderError("revision_conflict", 409, page_id="overview", current_revision=ov_rev)
                            page_txn.backup_state(self.pages_dir, "overview")
                        owned = {}
                        for schema in compiled["datasets_to_create"]:
                            ds_id = schema["id"]
                            if (self.datasets_dir / ds_id).exists():
                                raise BuilderError("dataset_exists", 409, dataset_id=ds_id)
                            staged_store.create_dataset(schema)
                            owned[ds_id] = (stage / "datasets" / ds_id).stat().st_ino
                        with page_txn.page_lock(stage / "pages", app_id):
                            page_txn.commit_state(stage / "pages", app_id, compiled["compiled_files"])
                        staged_page = stage / "pages" / app_id
                        marker.update(created_datasets=owned, page_inode=staged_page.stat().st_ino)
                        _atomic_write(txn, json.dumps(marker))
                        for ds_id in owned:
                            (stage / "datasets" / ds_id).rename(self.datasets_dir / ds_id)
                        if fault_hook:
                            fault_hook("after_datasets")
                        staged_page.rename(self.pages_dir / app_id)
                        if fault_hook:
                            fault_hook("after_page_commit")
                        if overview:
                            page_txn.commit_state(self.pages_dir, "overview", overview["compiled_files"])
                            if fault_hook:
                                fault_hook("after_overview_commit")

                    for page in pages:
                        self.page_store.get_def(page)
                    if overview_only:
                        response = {
                            "ok": True,
                            "mode": "overview",
                            "affected_pages": ["overview"],
                            "overview_revision": page_editor.revision(self.pages_dir, "overview"),
                            "summary": plan.get("summary") or "已更新总览卡片",
                            "request_id": req_id,
                        }
                        if plan.get("instances") is not None:
                            response["instances"] = plan["instances"]
                    else:
                        response = {
                            "ok": True, "app_id": app_id, "route": compiled["route"], "label": compiled["label"],
                            "config_revision": page_editor.revision(self.pages_dir, app_id),
                            "summary": f"已{'回退' if mode == 'rollback' else ('更新' if patch else '发布')}应用 {compiled['label']}（{compiled['route']}）",
                            "request_id": req_id,
                        }
                        if patch:
                            response.update(mode=mode, affected_pages=pages)
                            if evolved_ds_ids:
                                response["evolved_datasets"] = [RESOURCE_PREFIX + d for d in evolved_ds_ids]
                            if overview:
                                response.update(overview_revision=page_editor.revision(self.pages_dir, "overview"),
                                                summary=f"已原子更新 {compiled['label']} 与总览")
                        else:
                            response["view_ids"] = [v["id"] for v in compiled["compiled_files"]["app.json"]["views"]]
                            response["datasets"] = [RESOURCE_PREFIX + key for key in owned] + compiled["datasets_reused"]
                            if overview:
                                response["affected_pages"] = pages
                                response["overview_revision"] = page_editor.revision(self.pages_dir, "overview")
                    receipts_doc["receipts"][rkey] = {"plan_id": pid, "response": response}
                    _atomic_write(self.instance_dir / ".builder_receipts.json",
                                  json.dumps(receipts_doc, ensure_ascii=False, indent=2) + "\n")
                    if fault_hook:
                        fault_hook("after_receipt")
                    txn.unlink()
            except Exception as exc:
                self._recover_locked()
                if isinstance(exc, BuilderError):
                    raise
                if isinstance(exc, DatasetError):
                    raise BuilderError(exc.reason, exc.status, **exc.details) from exc
                raise BuilderError("publish_failed", 500, message="发布异常，请使用原请求 ID 重试") from exc

            if getattr(self.db, "event_bus", None) is not None:
                if overview_only:
                    self.db._publish("pages_changed", {"app_id": "overview", "route": "/", "affected_pages": ["overview"]})
                else:
                    self.db._publish("pages_changed", {"app_id": app_id, "route": compiled["route"], "affected_pages": pages})
                    for ds_id in evolved_ds_ids:
                        self.db._publish("dataset_changed", {"resource": RESOURCE_PREFIX + ds_id, "dataset_id": ds_id, "operation": "evolve_schema"})
            return response
