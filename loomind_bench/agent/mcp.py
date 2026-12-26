"""Official MCP server (v2 MCPServer primary, v1 FastMCP fallback)."""
from __future__ import annotations

import importlib.metadata as importlib_metadata
import inspect
import json
import os
import uuid
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Tuple

import mcp.types as mcp_types
from pydantic import StrictBool
from mcp.server.transport_security import TransportSecuritySettings

from loomind_bench import __version__
from loomind_bench.config import SiteConfig
from loomind_bench.core.domain_codes import IdeaStageCode
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal, principal_for_role
from loomind_bench.core.operations import OperationService
from loomind_bench.i18n import LocaleContext
from loomind_bench.i18n.messages import present_result

try:
    from mcp.server import MCPServer as _MCPServerCls

    _USING_V2 = True
except ImportError:  # pragma: no cover - fallback for mcp 1.x environments
    from mcp.server.fastmcp import FastMCP as _MCPServerCls  # type: ignore[assignment]

    _USING_V2 = False

auth_role_var: ContextVar[str] = ContextVar("loomind_role", default="write")
auth_actor_var: ContextVar[str] = ContextVar("loomind_actor", default="")
auth_principal_var: ContextVar[Optional[Principal]] = ContextVar("loomind_principal", default=None)


def _require_write() -> None:
    if auth_role_var.get() != "write":
        raise PermissionError("Write token required for mutating Loomind tools.")


def _resolve_actor(by: str = "") -> str:
    return (by or "").strip() or auth_actor_var.get() or os.environ.get("LOOMIND_ACTOR") or "agent"


def _current_principal(config: SiteConfig) -> Principal:
    principal = auth_principal_var.get()
    if principal is not None:
        return principal
    source = "open" if not config.auth.enabled else "bearer"
    return principal_for_role(auth_role_var.get(), source, auth_actor_var.get()) or Principal(
        "legacy:writer", "agent", frozenset({"read", "write"}), frozenset({"*"}), source, "agent"
    )


def _build_security_settings(config: SiteConfig) -> TransportSecuritySettings:
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=bool(config.allowed_hosts),
        allowed_hosts=list(config.allowed_hosts),
    )


def get_mcp_runtime_info() -> Dict[str, Any]:
    """Return active MCP SDK version, server class, and supported protocol versions."""
    try:
        sdk_version = importlib_metadata.version("mcp")
    except Exception:
        sdk_version = "unknown"

    major_str = sdk_version.split(".")[0] if sdk_version else ""
    sdk_major = int(major_str) if major_str.isdigit() else (2 if _USING_V2 else 1)
    latest_proto = str(getattr(mcp_types, "LATEST_PROTOCOL_VERSION", "2025-11-25"))

    supported: List[str] = []
    try:
        from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS  # type: ignore

        supported = [str(v) for v in SUPPORTED_PROTOCOL_VERSIONS]
    except ImportError:
        try:
            from mcp.server.streamable_http_manager import HANDSHAKE_PROTOCOL_VERSIONS

            supported.extend(str(v) for v in HANDSHAKE_PROTOCOL_VERSIONS)
        except Exception:
            pass
        try:
            from mcp.server.lowlevel.server import MODERN_PROTOCOL_VERSIONS

            for v in MODERN_PROTOCOL_VERSIONS:
                sv = str(v)
                if sv not in supported:
                    supported.append(sv)
        except Exception:
            pass

    if latest_proto and latest_proto not in supported:
        supported.append(latest_proto)

    return {
        "sdk_version": sdk_version,
        "sdk_major": sdk_major,
        "server_class": _MCPServerCls.__name__,
        "latest_protocol_version": latest_proto,
        "supported_protocol_versions": supported,
    }


def create_mcp_server(db: LoomindDB, config: SiteConfig, builder: Any = None, provider_registry: Any = None,
                      r5_store: Any = None, r6_store: Any = None) -> Any:
    """Build an MCPServer (v2) or FastMCP (v1 fallback) bound to LoomindDB and SiteConfig."""
    instructions = (
        "Use existing records for one-off requests. Recommend a panel for recurring work. "
        "To discover what authorized datasets, projections, and panel capabilities exist, call "
        "loomind_app(action='discover', view='catalog') first — it returns a compact self-describing "
        "catalog with content_summary, field_roles, unit/time_window, allowed_actions, and read_entrypoint. "
        "Drill down with capability_id=... only when full schemas are needed. "
        "Use loomind_data to describe, read, aggregate, or mutate a specific resource_id (for usage, read returns data.projections). "
        "Before changing an existing record, read its exact revision and preserve request_id across retries. "
        "For requests registered on the collaboration page, use loomind_requests to list, claim, and submit proposals for human confirmation. "
        "Use loomind://context only when broad workspace context is needed. "
        "Never bypass permissions or human review. Project claims apply only to project work."
    )
    security = _build_security_settings(config)

    sig_params = inspect.signature(_MCPServerCls.__init__).parameters
    init_kwargs: Dict[str, Any] = {"name": "loomind", "instructions": instructions}
    if "version" in sig_params:
        init_kwargs["version"] = __version__
    if "streamable_http_path" in sig_params:
        init_kwargs["streamable_http_path"] = "/mcp"
    if "stateless_http" in sig_params:
        init_kwargs["stateless_http"] = True
    if "json_response" in sig_params:
        init_kwargs["json_response"] = True
    if "transport_security" in sig_params:
        init_kwargs["transport_security"] = security

    mcp = _MCPServerCls(**init_kwargs)
    lc = LocaleContext(config.agent_locale, config.display_time_zone)

    # ── pages ────────────────────────────────────────────────────────────────
    # Every one of these goes through PageStore. Schema validation and version
    # checks live there, so an agent cannot bypass them by calling a different
    # tool.

    def _page_store():
        from loomind_bench.core.page_store import PageStore
        from pathlib import Path

        cfg_path = getattr(config, "config_file", None)
        base = Path(cfg_path).parent if cfg_path else Path("instance")
        return PageStore(db, base / "pages")

    def _require_workspace():
        if "*" not in _current_principal(config).resource_grants:
            raise PermissionError(
                "Scoped credentials cannot access legacy workspace page lists; "
                "use loomind_app(action='discover', view='catalog') and loomind_data instead."
            )

    @mcp.tool()
    def loomind_requests(
        action: str = "list",
        project_slug: Optional[str] = None,
        request_id: Optional[str] = None,
        proposal: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """List open collaboration requests, claim one, or submit a structured proposal.

        Use action="list" with an optional project_slug. Use action="claim" with request_id.
        For action="propose", provide request_id and a proposal containing kind
        (create_project, update_project, or reschedule), project_slug for existing projects,
        fields, and optional sources and missing fields. A human confirms the proposal.
        """
        nonlocal r5_store
        if action not in {"list", "claim", "propose"}:
            raise ValueError("Unknown request action")
        if action != "list":
            _require_write()
            if not request_id:
                raise ValueError("request_id is required")
        principal = _current_principal(config)
        if r5_store is None:
            from loomind_bench.core.r5_store import R5Store

            r5_store = R5Store(db, _page_store().pages_dir.parent)
        if action == "list":
            return {"requests": r5_store.requests(slug=project_slug, principal=principal)}
        if action == "claim":
            result = {"request": r5_store.claim_request(request_id, principal)}
        else:
            if proposal is None:
                raise ValueError("proposal is required")
            result = {
                "proposal": r5_store.create_proposal({**proposal, "request_id": request_id}, principal, source="agent")
            }
        db._publish("r5_requests", {})
        return result

    @mcp.tool()
    def loomind_pages() -> Dict[str, Any]:
        """List legacy workspace-wide pages (requires wildcard '*' workspace credentials).

        For discovering datasets, usage projections, or panel capabilities (especially with
        scoped credentials), call loomind_app(action="discover", view="catalog") instead.
        """
        _require_workspace()
        store = _page_store()
        return {"pages": store.summary()}

    @mcp.tool()
    def loomind_page(page_id: str) -> Dict[str, Any]:
        """Read one page: definition, data schema, current data and revision.

        Use the revision you get back when writing, so a concurrent change is
        rejected instead of silently overwritten.
        """
        _require_workspace()
        store = _page_store()
        from loomind_bench.core.page_store import PageError

        try:
            rec = store.get_def(page_id)
            data = store.read_data(page_id, locale=lc)
            layout = store.read_layout(page_id)
            from loomind_bench.core.page_editor import revision as config_revision
            configuration_revision = config_revision(store.pages_dir, page_id)
        except PageError as exc:
            return exc.as_dict()

        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": "read_failed", "message": str(exc)}

        return {
            "id": rec["id"],
            "label": rec["label"],
            "route": rec["route"],
            "purpose": rec.get("purpose", ""),
            "when": rec.get("when", ""),
            "schema": rec.get("schema") or {},
            "components": rec.get("components") or [],
            "data": data["data"],
            "revision": data["revision"],
            "shape": data["shape"],
            "updated": data.get("updated", ""),
            "layout": layout.get("layout"),
            "layout_revision": layout.get("revision"),
            "config_revision": configuration_revision,
        }

    def _registry():
        from pathlib import Path

        from loomind_bench.core.component_registry import ComponentRegistry

        cfg = getattr(db, "config", config)
        cfg_path = getattr(cfg, "config_file", None)
        base = Path(cfg_path).parent if cfg_path else Path("instance")
        root = Path(__file__).resolve().parents[2]
        return ComponentRegistry(
            web_src=root / "web" / "src" / "page-system",
            components_dir=base / "components",
        )

    @mcp.tool()
    def loomind_components() -> Dict[str, Any]:
        """List every component type you can put on a page.

        Standard components ship with the app; custom ones live in
        `instance/components/`. Each entry tells you what inputs it expects, so
        you know how to write its binding.

        Call this before adding a component — the `id` you pass as `type` must
        be one of these.
        """
        _require_workspace()
        try:
            reg = _registry()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": "registry_failed", "message": str(exc)}
        items = reg.listing()
        return {
            "components": items,
            "count": len(items),
            "standard": sum(1 for c in items if c["source"] == "standard"),
            "custom": sum(1 for c in items if c["source"] == "custom"),
        }

    @mcp.tool()
    def loomind_page_component(
        page_id: str,
        action: str,
        component: Optional[Dict[str, Any]] = None,
        binding: Optional[Dict[str, str]] = None,
        layout: Optional[Dict[str, Any]] = None,
        revision: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add, change or remove one component on a page.

        Read the page first and pass config_revision as revision. This tool commits
        one change to page.json, binding.json and layout.json together.
        Separate calls are independent. Prefer automatic placement.

        action="add"
            component: {"id": "fund-1", "type": "List", "props": {"heading": "基金"}}
              `type` must exist in loomind_components(). `id` is optional; one is
              generated if you leave it out.
            binding: {"data": "/funds"}  — paths only, relative to page data.
              Omit it and the component stays blank on purpose.
            layout: {"region": "main"} — region id to append into; defaults to
              the first region.

        action="update"
            component: {"id": "fund-1", "props": {...}} — only the fields you pass
              change. binding={} clears the binding. layout={"h": "auto"} sets
              height inside a columns region. Leave physical placement to the host.

        action="remove"
            component: {"id": "fund-1"}

        Read the page first with loomind_page() to get its component ids.
        """
        _require_workspace()
        _require_write()
        if not isinstance(revision, str) or not revision:
            return {"ok": False, "reason": "revision_required", "message": "提供 loomind_page 返回的 config_revision"}
        from pathlib import Path

        from loomind_bench.core import page_components
        from loomind_bench.core.page_txn import TxnError

        cfg = getattr(db, "config", config)
        cfg_path = getattr(cfg, "config_file", None)
        base = Path(cfg_path).parent if cfg_path else Path("instance")
        pages_dir = base / "pages"

        if not isinstance(component, dict):
            return {
                "ok": False,
                "reason": "missing_component",
                "message": "component is required: {\"id\": ..., \"type\": ...}",
            }

        try:
            if action == "add":
                type_name = component.get("type")
                if not isinstance(type_name, str) or not type_name:
                    return {
                        "ok": False,
                        "reason": "missing_type",
                        "message": "add needs component.type",
                    }
                # 类型必须在注册表里，否则前端加载不到这个组件。
                _registry().require(type_name)
                return page_components.add_component(
                    pages_dir,
                    page_id,
                    type_name,
                    props=component.get("props"),
                    size=component.get("defaultSize"),
                    binding=binding,
                    region=(layout or {}).get("region"),
                    component_id=component.get("id"),
                    note=component.get("note"),
                    expected_revision=revision,
                )

            if action == "update":
                cid = component.get("id")
                if not isinstance(cid, str) or not cid:
                    return {
                        "ok": False,
                        "reason": "missing_id",
                        "message": "update needs component.id",
                    }
                return page_components.update_component(
                    pages_dir,
                    page_id,
                    cid,
                    props=component.get("props"),
                    note=component.get("note"),
                    binding=binding,
                    layout=layout,
                    expected_revision=revision,
                )

            if action == "remove":
                cid = component.get("id")
                if not isinstance(cid, str) or not cid:
                    return {
                        "ok": False,
                        "reason": "missing_id",
                        "message": "remove needs component.id",
                    }
                return page_components.remove_component(pages_dir, page_id, cid, expected_revision=revision)

            return {
                "ok": False,
                "reason": "unknown_action",
                "message": "action must be add, update or remove",
            }
        except TxnError as exc:
            return exc.as_dict()
        except page_components.ComponentError as exc:
            return exc.as_dict()
        except Exception as exc:
            # RegistryError 等也走这里，保留它自己的 reason
            if hasattr(exc, "as_dict"):
                return exc.as_dict()
            raise
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": "write_failed", "message": str(exc)}

    @mcp.tool()
    def loomind_page_write(
        page_id: str,
        data: Dict[str, Any],
        revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Replace a page's data after validating it against the page schema.

        Pass the `revision` you read. If the stored revision has moved on, the
        write is rejected as a conflict — re-read, merge, and try again. Use
        revision 0 for the first write of a brand new page.

        Returns the new revision and `shape`, so you can confirm what landed
        without another read.
        """
        _require_workspace()
        _require_write()
        store = _page_store()
        from loomind_bench.core.page_store import PageError

        try:
            return store.write_data(page_id, data, revision=revision)
        except PageError as exc:
            return exc.as_dict()

    @mcp.tool()
    def loomind_page_layout(
        page_id: str,
        layout: Optional[Dict[str, Any]] = None,
        revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Read or write a page's grid layout.

        Omit `layout` to read it. To write, pass boxes on a 12-column grid:
        `{"desktop": [{"id": "count", "x": 0, "y": 0, "w": 3, "h": 2}], "mobile": [...]}`.

        Overlaps, out-of-bounds boxes and sizes that break a component's min/max
        are rejected with a fix suggestion — a layout that would render two cards
        on top of each other never reaches the user.

        Layout is separate from data on purpose: writing data never moves a card
        the user has arranged.
        """
        _require_workspace()
        store = _page_store()
        from loomind_bench.core.page_store import PageError
        from loomind_bench.core.layout import LayoutError

        if layout is None:
            try:
                return {"ok": True, "page": page_id, **store.read_layout(page_id)}
            except PageError as exc:
                return exc.as_dict()

        _require_write()
        try:
            return store.write_layout(page_id, layout, revision=revision)
        except PageError as exc:
            return exc.as_dict()
        except LayoutError as exc:
            return {
                "ok": False,
                "reason": "invalid_layout",
                "message": str(exc),
                "errors": exc.errors,
            }

    @mcp.tool()
    def loomind_status() -> Dict[str, Any]:
        """Get current workspace focus, available projects, active claims, blocked decisions, and recent events."""
        _require_workspace()
        principal = _current_principal(config)
        status = present_result(db.get_status(), lc)
        svc = _r6()
        collab = svc.collaboration_view(principal)
        if collab.get("ok"):
            existing_claimed = list(status.get("claimed") or [])
            for run in collab.get("active_runs") or []:
                timing = run.get("timing") or {}
                existing_claimed.append({
                    "slug": run["project_slug"],
                    "task": run["task_id"],
                    "workflow_id": run["workflow_id"],
                    "run_id": run["run_id"],
                    "name": run.get("project_name") or run["project_slug"],
                    "by": run["actor_label"],
                    "action": run.get("current_action") or run.get("goal") or "",
                    "started_at": run.get("started_at") or "",
                    "since_min": int(timing.get("claimed_elapsed_seconds", 0)) // 60,
                    "expires_in_min": int(timing.get("lease_remaining_seconds", 0)) // 60,
                    "liveness": run.get("liveness") or "unmonitored",
                })
            status["claimed"] = existing_claimed
        return status

    @mcp.tool()
    async def loomind_data(
        resource_id: str,
        operation: str,
        collection: Optional[str] = None,
        id: Optional[str] = None,
        expected_revision: Optional[int] = None,
        request_id: Optional[str] = None,
        match_by: Optional[Any] = None,
        data: Optional[Dict[str, Any]] = None,
        capability_id: Optional[str] = None,
        local_id: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        slug: Optional[str] = None,
        status: Optional[str] = None,
        project_slug: Optional[str] = None,
        text: Optional[str] = None,
        next_step: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Read or change one registered business resource using its declared operation schema.

        Call with resource_id="*" and operation="list" to list permitted raw resources, or prefer
        loomind_app(action="discover", view="catalog") to inspect self-describing capabilities and
        read_entrypoint contracts. Use operation="describe" for schema, "read" to fetch records or
        projections (for datasets, pass data={"view": "compact", "q": ...} for bounded snippets or
        id=... with data={"section": ...} for on-demand section readback; for a provider-backed
        capability pass capability_id/local_id and optional params to read only that metric,
        e.g. capability_id="usage:projection:today_tokens"), "relations" with id=... to expand
        authorized one-hop forward/reverse relations, and resource-specific write operations for
        changes. Writes return revision and idempotent receipt. When a capability is in an
        unavailable/denied state, report its status and reason instead of substituting another source.
        """
        if capability_id is not None or local_id is not None or params is not None:
            merged_data = dict(data or {})
            if capability_id is not None:
                merged_data["capability_id"] = capability_id
            if local_id is not None:
                merged_data["local_id"] = local_id
            if params is not None:
                merged_data["params"] = params
            data = merged_data
        request = {
            "operation": operation, "collection": collection, "id": id,
            "expected_revision": expected_revision, "request_id": request_id,
            "match_by": match_by,
            "data": data, "slug": slug, "status": status, "project_slug": project_slug,
            "text": text, "next_step": next_step,
        }
        principal = _current_principal(config)
        eff_registry = provider_registry if provider_registry is not None else getattr(builder, "provider_registry", None)
        service = OperationService(db, _page_store(), provider_registry=eff_registry)
        if resource_id == "*" and operation == "list":
            if "write_only" in principal.permissions:
                return {"ok": False, "reason": "forbidden", "status": 403}
            return service.definitions(principal)
        if resource_id == "context" and operation in {"search", "similar"}:
            import asyncio
            return await asyncio.to_thread(service.execute, resource_id, request, principal, source="mcp")
        return service.execute(resource_id, request, principal, source="mcp")

    _builder_holder: Dict[str, Any] = {"instance": builder}

    def _builder():
        if _builder_holder["instance"] is None:
            from loomind_bench.core.builder import BuilderService
            _builder_holder["instance"] = BuilderService(db, _page_store(), provider_registry=provider_registry)
        return _builder_holder["instance"]

    @mcp.tool()
    def loomind_app(
        action: str,
        spec: Optional[Dict[str, Any]] = None,
        plan_id: Optional[str] = None,
        request_id: Optional[str] = None,
        mode: Optional[str] = None,
        app_id: Optional[str] = None,
        expected_revision: Optional[str] = None,
        operations: Optional[List[Dict[str, Any]]] = None,
        source_patch: Optional[Dict[str, Any]] = None,
        target_revision: Optional[str] = None,
        delete_datasets: StrictBool = False,
        confirm_delete_datasets: Optional[List[str]] = None,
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
    ) -> Dict[str, Any]:
        """Discover authorized capabilities, preview an app create/patch/rollback/delete, or publish a plan.

        For action="discover":
        - Pass view="catalog" (plus optional structured filters: plugin_id, kind, object_type,
          component, required_action, required_roles, unit, time_window, limit, offset, max_bytes)
          to get authorized capabilities. Keep filters when advancing continuation.offset.
          On budget_too_small retry with min_bytes or narrower filters. For detail_required
          fetch the selected capability_id before binding. Never auto-pick ambiguous matches.
        - Pass capability_id="..." (or view="detail", capability_id="...") to inspect one full contract.
        - Pass app_id="..." to inspect an existing published app's views and config_revision.
        - Omit all optional parameters for the legacy full discovery payload.
        - Pass view="overview" to inspect overview card instances, legacy cards and authorized views.
        - Pass view="project_compact" (plus optional project_slug, known_revision, known_authorization)
          for authorized organization rules and area_access. Use describe for a source's fields.
          Check setup.can_update and setup.blocked_reason before a confirmed organization write.
          view="project" returns the legacy detailed shape. Both omit inaccessible areas.

        For overview card instances: preview with mode="overview" and operations for add/update/remove/move/
        reorder/migrate_legacy; optional source_patch atomically combines an app view patch. Publishing uses
        the returned plan_id and request_id. Instances arrange by semantic order and width (third/half/full), not
        coordinates. Remove only drops the overview instance, never source views or data.

        Deletion preserves data by default. For permanent deletion ask the user to confirm
        the exact datasets_to_delete, then pass that list as confirm_delete_datasets on publish.
        """
        from loomind_bench.core.builder import BuilderError
        principal = _current_principal(config)
        svc = _builder()
        try:
            if action == "discover":
                return svc.discover(
                    principal,
                    app_id,
                    view=view,
                    project_slug=project_slug,
                    known_revision=known_revision,
                    known_authorization=known_authorization,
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
                )
            if action == "preview":
                if mode == "overview":
                    return svc.preview_overview(
                        operations,
                        principal,
                        expected_revision=expected_revision,
                        source_patch=source_patch,
                    )
                if mode == "patch":
                    return svc.preview_patch(app_id, expected_revision, operations, principal)
                if mode == "rollback":
                    return svc.preview_rollback(app_id, expected_revision, principal, target_revision=target_revision)
                if mode == "delete":
                    return svc.preview_delete(app_id, expected_revision, principal, delete_datasets=delete_datasets)
                if not isinstance(spec, dict):
                    return {"ok": False, "reason": "validation_failed", "status": 422, "message": "preview 需要 spec 对象"}
                return svc.preview(spec, principal)
            if action == "publish":
                return svc.publish(plan_id, request_id, principal, confirm_delete_datasets=confirm_delete_datasets)
            return {"ok": False, "reason": "invalid_action", "status": 422, "message": f"未知 action: {action!r}"}
        except BuilderError as exc:
            return exc.as_dict()

    def _r6():
        nonlocal r6_store, r5_store
        if r6_store is None:
            from loomind_bench.core.r6_collab import R6Service
            if r5_store is None:
                from loomind_bench.core.r5_store import R5Store
                r5_store = R5Store(db, _page_store().pages_dir.parent)
            r6_store = R6Service(db, _page_store().pages_dir.parent, r5_store=r5_store)
        return r6_store

    @mcp.tool()
    def loomind_register(
        action: str, project_slug: str = "", app: Optional[Dict[str, Any]] = None,
        workflow: Optional[Dict[str, Any]] = None, bindings: Optional[List[Dict[str, Any]]] = None,
        registration_id: str = "", request_id: str = "", plan_id: str = "",
    ) -> Dict[str, Any]:
        """discover(project_slug), preview(app?, workflow?, bindings?), apply(registration_id, request_id),
        status(registration_id). Retry apply with the same key after approval. Never accepts deliverables."""
        from loomind_bench.core.r7_registration import Registration
        if action not in ("discover", "status"):
            _require_write()
        return Registration(_r6(), _builder(), _current_principal(config)).call(
            action, project_slug, app or {}, workflow or {}, bindings or [], registration_id or plan_id, request_id)

    @mcp.tool()
    def loomind_claim(
        slug: str,
        note: str = "",
        by: str = "",
        ttl_min: int = 30,
        task: str = "",
        workflow_id: str = "",
        instance_id: str = "",
        goal: str = "",
        eta: str = "",
        writes: Optional[List[str]] = None,
        reads: Optional[List[str]] = None,
        read_only: Optional[bool] = None,
        instruction_id: str = "",
        request_id: str = "",
        heartbeat_enabled: bool = False,
    ) -> Dict[str, Any]:
        """Claim a project slug (exclusive) or a task inside it (parallel when scopes do not overlap)."""
        _require_write()
        principal = _current_principal(config)
        if task.strip():
            return _r6().claim_task(
                slug, task.strip(), principal,
                workflow_id=workflow_id, instance_id=instance_id, by=_resolve_actor(by),
                note=note, goal=goal, eta=eta, ttl_min=ttl_min,
                writes=writes, reads=reads, read_only=read_only,
                instruction_id=instruction_id, heartbeat_enabled=heartbeat_enabled,
                request_id=request_id,
            )
        from loomind_bench.core.legacy_operations import execute_compat
        return execute_compat(db, principal, "claims", "claim", slug=slug,
                              data={"note": note, "ttl_min": ttl_min}, source="mcp",
                              actor_label=_resolve_actor(by))

    @mcp.tool()
    def loomind_release(
        slug: str,
        by: str = "",
        force: bool = False,
        task: str = "",
        workflow_id: str = "",
        run_id: str = "",
        instance_id: str = "",
        lease_epoch: Optional[int] = None,
        reason: str = "",
        recovery_note: str = "",
    ) -> Dict[str, Any]:
        """Release an active project claim or task run."""
        _require_write()
        principal = _current_principal(config)
        if task.strip() or run_id.strip():
            return _r6().release_task(
                slug, task.strip(), principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, force=force, reason=reason,
                recovery_note=recovery_note, by=_resolve_actor(by),
            )
        if force and "admin" not in principal.permissions:
            return {"ok": False, "reason": "forbidden", "status": 403}
        from loomind_bench.core.legacy_operations import execute_compat
        return execute_compat(db, principal, "claims", "override_release" if force else "release",
                              slug=slug, source="mcp", actor_label=_resolve_actor(by))

    @mcp.tool()
    def loomind_progress(
        slug: str,
        text: str,
        next: Optional[str] = None,
        by: str = "",
        release: bool = False,
        expected_revision: Optional[int] = None,
        request_id: Optional[str] = None,
        task: str = "",
        workflow_id: str = "",
        run_id: str = "",
        instance_id: str = "",
        lease_epoch: Optional[int] = None,
        eta: Optional[str] = None,
        state: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record validated project progress or task-run progress (task progress never overwrites project brief)."""
        _require_write()
        principal = _current_principal(config)
        if task.strip() or run_id.strip():
            if release:
                return {"ok": False, "reason": "invalid_operation", "status": 422,
                        "message": "Release the task claim with loomind_release as a separate operation."}
            return _r6().progress_task(
                slug, task.strip(), text, principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, next_step=next, eta=eta,
                by=_resolve_actor(by), state=state, request_id=request_id or "",
            )
        if principal.kind == "agent":
            if release:
                return {"ok": False, "reason": "invalid_operation", "status": 422,
                        "message": "Release the claim with loomind_release as a separate operation."}
            return OperationService(db).execute("projects", {
                "operation": "progress", "slug": slug, "text": text, "next_step": next,
                "expected_revision": expected_revision, "request_id": request_id,
            }, principal, source="mcp", actor_label=_resolve_actor(by))
        from loomind_bench.core.legacy_operations import execute_progress_compat
        return execute_progress_compat(db, principal, slug, text, next_step=next,
                                       release=release, source="mcp",
                                       actor_label=_resolve_actor(by))

    @mcp.tool()
    def loomind_workflow(
        action: str,
        project_slug: str = "",
        workflow_id: str = "",
        expected_revision: int = 0,
        request_id: str = "",
        format: str = "",
        diagram: Optional[str] = None,
        graph: Optional[Dict[str, Any]] = None,
        task_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        edge_fields: Optional[Dict[str, Dict[str, Any]]] = None,
        changes: Optional[List[Dict[str, Any]]] = None,
        draft_id: str = "",
        revision: Optional[int] = None,
        title: str = "",
        timezone: str = "Asia/Shanghai",
        source_ref: Optional[Dict[str, Any]] = None,
        instance_id: str = "",
        note: str = "",
        by: str = "",
    ) -> Dict[str, Any]:
        """Register tasks, feature requirements, components and execution gates. describe gives the graph example.
        preview(graph or workflow_id + expected_revision, changes?) checks layout input without writes.
        validate, propose new graph or patch existing revision (add_task/add_edge/set_architecture or add/update/remove_component, _link, _feature, _requirement(feature_id,id,set)).
        Human approve/reject. Read architecture(project_slug, optional workflow_id), get, export.
        Use loomind_work(action="plan") before claiming. Component links do not impose execution order.
        """
        svc = _r6()
        principal = _current_principal(config)
        if action == "describe":
            return svc.describe_workflow_tool()
        if action == "preview":
            return svc.preview_workflow(project_slug, principal, graph=graph, workflow_id=workflow_id,
                                        expected_revision=expected_revision, changes=changes, compact=True)
        if action == "validate":
            return svc.validate_workflow(
                project_slug, principal, input_format=format, diagram=diagram, graph=graph,
                task_fields=task_fields, edge_fields=edge_fields, title=title,
                timezone_name=timezone, source_ref=source_ref,
            )
        if action == "architecture":
            return svc.project_architecture(project_slug, principal, workflow_id)
        if action in {"get", "export"}:
            return svc.get_workflow(
                project_slug, workflow_id, principal, revision=revision,
                fmt="mermaid" if action == "export" or format == "mermaid" else "graph",
            )
        _require_write()
        if action == "propose":
            return svc.propose_workflow(
                project_slug, workflow_id, principal,
                expected_revision=expected_revision, request_id=request_id,
                instance_id=instance_id, input_format=format, diagram=diagram, graph=graph,
                task_fields=task_fields, edge_fields=edge_fields, title=title,
                timezone_name=timezone, source_ref=source_ref, by=_resolve_actor(by),
            )
        if action == "patch":
            return svc.patch_workflow(
                project_slug, workflow_id, changes or [], principal,
                expected_revision=expected_revision, request_id=request_id,
                instance_id=instance_id, by=_resolve_actor(by),
            )
        if action == "approve":
            return svc.approve_draft(draft_id, principal, note=note, by=_resolve_actor(by))
        if action == "reject":
            return svc.reject_draft(draft_id, principal, note=note, by=_resolve_actor(by))
        return {"ok": False, "reason": "invalid_action", "status": 422, "message": f"未知 action: {action!r}"}

    @mcp.tool()
    def loomind_work(
        action: str,
        project_slug: str = "",
        feature_id: str = "",
        component_id: str = "",
        offset: int = 0,
        compact: bool = False,
        panels: Optional[Dict[str, Any]] = None,
        release_after: bool = True,
        impact: str = "info",
        changed_by: str = "",
        occurred_at: str = "",
        change_seq: Optional[int] = None,
        expected_revision: Optional[int] = None,
        workflow_id: str = "",
        task_id: str = "",
        run_id: str = "",
        instance_id: str = "",
        lease_epoch: Optional[int] = None,
        cursor: str = "",
        request_id: str = "",
        text: str = "",
        note: str = "",
        next_step: Optional[str] = None,
        eta: Optional[str] = None,
        state: Optional[str] = None,
        ttl_min: int = 30,
        writes: Optional[List[str]] = None,
        reads: Optional[List[str]] = None,
        read_only: Optional[bool] = None,
        from_task: str = "",
        kind: str = "info",
        expected_action: str = "",
        dependency_ref: str = "",
        basis_version: str = "",
        reply_to: str = "",
        message_id: str = "",
        message_status: str = "read",
        submission_id: str = "",
        handoff_id: str = "",
        outputs: Optional[Dict[str, Any]] = None,
        artifacts: Optional[List[Dict[str, Any]]] = None,
        verification_evidence: str = "",
        mark_verified: bool = False,
        untested: Optional[List[str]] = None,
        risks: Optional[List[str]] = None,
        decision: str = "accepted",
        query: str = "",
        source_project: str = "",
        source_artifact_id: str = "",
        source_version: str = "",
        relation_id: str = "",
        rationale: str = "",
        limitations: str = "",
        verification: str = "",
        scope: str = "",
        capability_name: str = "",
        tags: Optional[List[str]] = None,
        artifact_label: str = "",
        artifact_mime: str = "",
        artifact_kind: str = "report",
        artifact_version: str = "1",
        ref_uri: str = "",
        git_repo: str = "",
        git_commit: str = "",
        content_base64: str = "",
        idea_slug: str = "",
        due: str = "",
        force: bool = False,
        reason: str = "",
        recovery_note: str = "",
        max_bytes: int = 2048,
        heartbeat_enabled: bool = False,
        by: str = "",
    ) -> Dict[str, Any]:
        """directory(project_slug), plan(workflow_id, component_id, offset?) for local design. progress(compact=true)
        for a short receipt. record_change(text,expected_revision,impact=info|input|acceptance,changed_by?,request_id);
        recheck(text,expected_revision,change_seq,run_id,lease_epoch) after reviewing new inputs.
        Use plan(project_slug) for the index; add workflow_id for live gates and a conflict-checked
        parallel_candidates batch, feature_id for all its requirements, or task_id for its component contract.
        Use loomind_workflow to register tasks. For one task: resume_pack, preflight, then claim with unique
        instance_id and expected_revision from plan. Only claim_granted=true authorizes work. Pass run_id and lease_epoch for progress(text,
        next_step), renew, submit(outputs, verification_evidence) or release. Also changes(cursor,panels? from register discover), submit releases unless release_after=false,, message,
        acknowledge, verify, human accept/return, inbox, discover, reuse and artifacts.
        """
        svc = _r6()
        principal = _current_principal(config)
        actor = _resolve_actor(by)

        if action == "directory" or (action == "plan" and component_id):
            return svc.directory(project_slug, principal, workflow_id=workflow_id, component_id=component_id,
                                 offset=offset, max_bytes=max_bytes)
        if action == "plan":
            return svc.work_plan(project_slug, principal, workflow_id=workflow_id, feature_id=feature_id, task_id=task_id)
        if action == "inbox":
            return svc.collaboration_view(principal, project_slug=project_slug)
        if action == "preflight":
            return svc.preflight(project_slug, task_id, principal, workflow_id=workflow_id, instance_id=instance_id)
        if action == "changes":
            delta = svc.get_changes(project_slug, principal, cursor=cursor, workflow_id=workflow_id, task_id=task_id, max_bytes=max_bytes)
            if panels is not None and delta.get("ok"):
                from loomind_bench.core.r7_registration import panel_versions
                current = panel_versions(svc, _builder(), principal, project_slug)
                if current != panels:
                    delta.update(unchanged=False, panels=current, replace_panels=True)
            return delta
        if action == "resume_pack":
            return svc.task_resume_pack(project_slug, task_id, principal, workflow_id=workflow_id, instance_id=instance_id)
        if action == "discover":
            return svc.discover_projects(principal, query=query, exclude_project=project_slug, max_bytes=max(max_bytes, 4096))

        _require_write()
        if action == "claim":
            return svc.claim_task(
                project_slug, task_id, principal,
                workflow_id=workflow_id, instance_id=instance_id, by=actor,
                note=note or text, goal=text, eta=eta or "", ttl_min=ttl_min,
                writes=writes, reads=reads, read_only=read_only,
                heartbeat_enabled=heartbeat_enabled, request_id=request_id, expected_revision=expected_revision,
            )
        if action == "renew":
            return svc.renew_task(
                project_slug, task_id, principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, ttl_min=ttl_min,
                heartbeat=heartbeat_enabled,
            )
        if action in ("record_change", "recheck"):
            return svc.change_basis(project_slug, workflow_id, task_id, principal, action=action, text=text,
                                    impact=impact, changed_by=changed_by, occurred_at=occurred_at, change_seq=change_seq,
                                    expected_revision=expected_revision, instance_id=instance_id, run_id=run_id,
                                    lease_epoch=lease_epoch, request_id=request_id, expected_action=expected_action,
                                    basis_version=basis_version)
        if action == "progress":
            receipt = svc.progress_task(
                project_slug, task_id, text or note, principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, next_step=next_step, eta=eta, by=actor,
                state=state, request_id=request_id,
            )
            if compact and receipt.get("ok"):
                run = receipt["run"]
                return dict(ok=True, cursor=receipt["cursor"], event=receipt["cursor"][1:], duplicate=receipt["duplicate"],
                            **{k: run[k] for k in ("run_id","lease_epoch","status","input_changed","expires_at")})
            return receipt
        if action in {"release", "cancel"}:
            return svc.release_task(
                project_slug, task_id, principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, force=force, reason=reason,
                recovery_note=recovery_note, by=actor, cancel=(action == "cancel"),
            )
        if action == "message":
            return svc.send_message(
                project_slug, task_id, text or note, principal,
                workflow_id=workflow_id, from_task=from_task, kind=kind,
                dependency_ref=dependency_ref, basis_version=basis_version,
                expected_action=expected_action, reply_to=reply_to,
                instance_id=instance_id, by=actor, request_id=request_id,
            )
        if action == "mark_message":
            return svc.mark_message_status(message_id, message_status, principal)
        if action == "submit":
            return svc.submit_task(
                project_slug, task_id, principal,
                workflow_id=workflow_id, run_id=run_id, instance_id=instance_id,
                lease_epoch=lease_epoch, summary=text or note, outputs=outputs,
                artifacts=artifacts, verification_evidence=verification_evidence,
                mark_verified=mark_verified, untested=untested, risks=risks,
                next_action=next_step or "", by=actor, request_id=request_id, release_after=release_after,
            )
        if action == "verify":
            return svc.verify_submission(submission_id, principal, evidence=verification_evidence or text or note, by=actor)
        if action in {"accept", "return"}:
            return svc.accept_submission(
                submission_id, "returned" if action == "return" else decision,
                principal, note=note or text, by=actor,
            )
        if action == "acknowledge":
            return svc.acknowledge_handoff(
                handoff_id, task_id, principal, instance_id=instance_id,
                run_id=run_id, note=note or text, by=actor, request_id=request_id,
            )
        if action == "register_artifact":
            return svc.register_artifact(
                project_slug, principal, label=artifact_label or text, kind=artifact_kind,
                version=artifact_version, workflow_id=workflow_id, task_id=task_id,
                ref_uri=ref_uri, git_repo=git_repo, git_commit=git_commit,
                content_base64=content_base64, mime=artifact_mime, note=note, by=actor, artifact_id=source_artifact_id,
            )
        if action == "revoke_artifact":
            return svc.revoke_artifact(project_slug, source_artifact_id, principal, reason=reason or note)
        if action == "register_capability":
            return svc.register_capability(
                project_slug, principal, name=capability_name or text, summary=note,
                tags=tags, artifact_id=source_artifact_id, artifact_version=source_version,
                scope=scope, limitations=limitations, verification=verification,
            )
        if action == "propose_reuse":
            return svc.propose_reuse(
                source_project, source_artifact_id, source_version, project_slug, principal,
                target_workflow=workflow_id, target_task=task_id, rationale=rationale or text,
                scope=scope, limitations=limitations, verification=verification,
            )
        if action in {"confirm_reuse", "reject_reuse"}:
            return svc.review_reuse(
                relation_id, "confirm" if action == "confirm_reuse" else "reject",
                principal, note=note or text,
            )
        if action == "convert_idea":
            return svc.convert_idea_to_task(idea_slug, project_slug, principal, workflow_id=workflow_id or "adhoc", task_id=task_id, due=due)
        return {"ok": False, "reason": "invalid_action", "status": 422, "message": f"未知 action: {action!r}"}

    @mcp.tool()
    def loomind_timeline(slug: str = "", days: int = 7) -> Dict[str, Any]:
        """Retrieve merged workspace events and git commits over the past N days."""
        _require_workspace()
        return present_result(db.get_timeline(slug=slug, days=days), lc)

    @mcp.tool()
    def loomind_idea(
        title: str,
        type: str = "",
        stage: Optional[str] = None,
        body: str = "",
        project: str = "",
        summary: str = "",
        by: str = "",
        stage_code: Optional[IdeaStageCode] = None,
    ) -> Dict[str, Any]:
        """Create or update an idea. Prefer stage_code: idea, developing, proposal, drafted, untriaged. Legacy Chinese stage values remain accepted."""
        _require_write()
        from loomind_bench.core.db import _slugify
        principal = _current_principal(config)
        slug = _slugify(title, "idea")
        with db._connect() as conn:
            row = conn.execute("SELECT revision FROM ideas WHERE slug=?", (slug,)).fetchone()
        fields = {"title": title}
        for key, value in (("type", type), ("stage", stage), ("stage_code", stage_code),
                           ("body", body), ("project_slug", project), ("summary", summary)):
            if value not in (None, ""):
                fields[key] = value
        if row:
            from loomind_bench.core.legacy_operations import execute_compat
            result = execute_compat(db, principal, "ideas", "update", id=slug, data=fields,
                                    source="mcp", actor_label=_resolve_actor(by))
        else:
            result = OperationService(db).execute("ideas", {
                "operation": "create", "request_id": str(uuid.uuid4()), "data": fields,
            }, principal, source="mcp", actor_label=_resolve_actor(by))
        return result

    @mcp.tool()
    def loomind_decision(
        question: str,
        options: List[str],
        project: str,
        evidence: str = "",
        impact: str = "",
        blocking: bool = False,
        by: str = "",
    ) -> Dict[str, Any]:
        """Register an open decision with explicit options, evidence, and optional project blocking."""
        _require_write()
        principal = _current_principal(config)
        return OperationService(db).execute("decisions", {
            "operation": "create", "request_id": str(uuid.uuid4()),
            "data": {"question": question, "options": options, "project_slug": project,
                     "evidence": evidence, "impact": impact, "blocking": blocking},
        }, principal, source="mcp", actor_label=_resolve_actor(by))

    @mcp.tool()
    def loomind_connections() -> Dict[str, Any]:
        """Read collector health, freshness, source bindings and diagnostics before using collected data."""
        _require_workspace()
        return db.get_connections()

    @mcp.tool()
    def loomind_schedule(
        date: str,
        title: str,
        time: str = "",
        note: str = "",
        by: str = "",
    ) -> Dict[str, Any]:
        """Add or update a confirmed schedule entry (date YYYY-MM-DD + title)."""
        _require_write()
        principal = _current_principal(config)
        service = OperationService(db)
        current = service.execute("schedules", {"operation": "read"}, principal)
        items = current.get("data", {}).get("items", [])
        matches = [item for item in items if item.get("date") == date and item.get("title") == title
                   and item.get("status", "scheduled") == "scheduled"]
        if len(matches) > 1:
            return {"ok": False, "reason": "ambiguous_schedule", "status": 409,
                    "matches": [item.get("id") for item in matches]}
        request = {"request_id": str(uuid.uuid4()), "expected_revision": current.get("revision", 0),
                   "data": {"date": date, "title": title, "time": time, "note": note}}
        if matches:
            request.update({"operation": "update", "id": matches[0]["id"]})
        else:
            request["operation"] = "create"
        return service.execute("schedules", request, principal, source="mcp", actor_label=_resolve_actor(by))

    @mcp.tool()
    def loomind_project_detail(
        slug: str,
        blocks: Optional[Dict[str, Any]] = None,
        issues: Optional[List[Dict[str, Any]]] = None,
        resources: Optional[List[Dict[str, Any]]] = None,
        next_step: Optional[str] = None,
        by: str = "",
    ) -> Dict[str, Any]:
        """Merge project detail blocks (modules / issues / resources) and optionally update next step."""
        _require_write()
        principal = _current_principal(config)
        service = OperationService(db)
        current = service.execute("projects", {"operation": "read", "slug": slug}, principal)
        if not current.get("ok"):
            return current
        data = {}
        if blocks is not None:
            data["blocks"] = blocks
        if issues is not None:
            data["issues"] = issues
        if resources is not None:
            data["resources"] = resources
        if next_step is not None:
            data["next"] = next_step
        return service.execute("projects", {
            "operation": "detail_update", "slug": slug,
            "expected_revision": current["revision"], "request_id": str(uuid.uuid4()), "data": data,
        }, principal, source="mcp", actor_label=_resolve_actor(by))

    @mcp.resource("loomind://now")
    def resource_now() -> str:
        """Live JSON snapshot of current focus, available, claimed, blocked, and recent events."""
        _require_workspace()
        return json.dumps(present_result(db.get_status(), lc), ensure_ascii=False, indent=2)

    @mcp.resource("loomind://connections")
    def resource_connections() -> str:
        """Collector and registered-source health as JSON."""
        _require_workspace()
        return json.dumps(db.get_connections(), ensure_ascii=False, indent=2)

    @mcp.resource("loomind://llms.txt")
    def resource_llms() -> str:
        """Permission-filtered full plain-text context with explicit omissions."""
        from loomind_bench.core.context_snapshot import build_context, render_context_text
        principal = _current_principal(config)
        context = build_context(db, _page_store(), principal, mode="full", locale=lc.locale)
        return render_context_text(context, config.site_title, full=True)

    @mcp.resource("loomind://context")
    def resource_context() -> str:
        """Permission-filtered JSON snapshot with source revisions and pagination."""
        from loomind_bench.core.context_snapshot import build_context
        principal = _current_principal(config)
        context = build_context(db, _page_store(), principal, mode="summary", locale=lc.locale)
        return json.dumps(context, ensure_ascii=False, indent=2)

    return mcp


def build_mcp_http_app(mcp_server: Any, config: SiteConfig) -> Tuple[Any, Any]:
    """Create the public Streamable HTTP Starlette sub-app and return (asgi_app, session_manager)."""
    security = _build_security_settings(config)
    sig_params = inspect.signature(mcp_server.streamable_http_app).parameters
    http_kwargs: Dict[str, Any] = {}
    if "streamable_http_path" in sig_params:
        http_kwargs["streamable_http_path"] = "/mcp"
    if "json_response" in sig_params:
        http_kwargs["json_response"] = True
    if "stateless_http" in sig_params:
        http_kwargs["stateless_http"] = True
    if "transport_security" in sig_params:
        http_kwargs["transport_security"] = security
    if "host" in sig_params:
        http_kwargs["host"] = config.host

    sub_app = mcp_server.streamable_http_app(**http_kwargs)
    return sub_app, mcp_server.session_manager


def run_stdio(db: LoomindDB, config: SiteConfig) -> None:
    """Run the Loomind MCP server over stdio."""
    from loomind_bench.semantic.updates import background_updates

    auth_role_var.set("write")
    actor = os.environ.get("LOOMIND_ACTOR", "mcp-stdio")
    auth_actor_var.set(actor)
    auth_principal_var.set(principal_for_role(
        "write", "open" if not config.auth.enabled else "bearer", actor
    ))
    mcp = create_mcp_server(db, config)
    with background_updates(db):
        mcp.run(transport="stdio")
