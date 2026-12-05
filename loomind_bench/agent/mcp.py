"""Official MCP server (v2 MCPServer primary, v1 FastMCP fallback)."""
from __future__ import annotations

import importlib.metadata as importlib_metadata
import inspect
import json
import os
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Tuple

import mcp.types as mcp_types
from mcp.server.transport_security import TransportSecuritySettings

from loomind_bench import __version__
from loomind_bench.config import SiteConfig
from loomind_bench.core.domain_codes import IdeaStageCode
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.validator import StyleValidationError
from loomind_bench.i18n import LocaleContext
from loomind_bench.i18n.messages import operation_response, validation_response, present_result

try:
    from mcp.server import MCPServer as _MCPServerCls

    _USING_V2 = True
except ImportError:  # pragma: no cover - fallback for mcp 1.x environments
    from mcp.server.fastmcp import FastMCP as _MCPServerCls  # type: ignore[assignment]

    _USING_V2 = False

auth_role_var: ContextVar[str] = ContextVar("loomind_role", default="write")
auth_actor_var: ContextVar[str] = ContextVar("loomind_actor", default="")


def _require_write() -> None:
    if auth_role_var.get() != "write":
        raise PermissionError("Write token required for mutating Loomind tools.")


def _resolve_actor(by: str = "") -> str:
    return (by or "").strip() or auth_actor_var.get() or os.environ.get("LOOMIND_ACTOR") or "agent"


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


def create_mcp_server(db: LoomindDB, config: SiteConfig) -> Any:
    """Build an MCPServer (v2) or FastMCP (v1 fallback) bound to LoomindDB and SiteConfig."""
    instructions = (
        "Loomind collaborative workspace MCP server. "
        "Call loomind_status before picking up work, loomind_claim to lock a project "
        "(30-minute lease by default), loomind_progress to record validated status updates, "
        "and loomind_release when finished."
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

    @mcp.tool()
    def loomind_pages() -> Dict[str, Any]:
        """List every page: what it is for, when to update it, and how much data it holds.

        Call this first. `purpose` and `when` tell you which page an event belongs
        to without the user naming one. `shape` shows how much is already there
        (e.g. "sessions[12] {date, name, sets}") so you do not have to read it all.
        """
        store = _page_store()
        return {"pages": store.summary()}

    @mcp.tool()
    def loomind_page(page_id: str) -> Dict[str, Any]:
        """Read one page: definition, data schema, current data and revision.

        Use the revision you get back when writing, so a concurrent change is
        rejected instead of silently overwritten.
        """
        store = _page_store()
        from loomind_bench.core.page_store import PageError

        try:
            rec = store.get_def(page_id)
            data = store.read_data(page_id)
            layout = store.read_layout(page_id)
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
    ) -> Dict[str, Any]:
        """Add, change or remove one component on a page.

        This is the only way to change a page's structure. It writes page.json,
        binding.json and layout.json together — a component with no box, or a
        box pointing at a missing component, never reaches the user.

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
              height inside a columns region; {"x","y","w","h"} moves it in a
              grid region.

        action="remove"
            component: {"id": "fund-1"}

        Read the page first with loomind_page() to get its component ids.
        """
        _require_write()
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
                )

            if action == "remove":
                cid = component.get("id")
                if not isinstance(cid, str) or not cid:
                    return {
                        "ok": False,
                        "reason": "missing_id",
                        "message": "remove needs component.id",
                    }
                return page_components.remove_component(pages_dir, page_id, cid)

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
        return present_result(db.get_status(), lc)

    @mcp.tool()
    def loomind_claim(
        slug: str,
        note: str = "",
        by: str = "",
        ttl_min: int = 30,
    ) -> Dict[str, Any]:
        """Claim a project slug atomically so concurrent agents do not collide."""
        _require_write()
        return operation_response(db.claim(slug=slug, note=note, by=_resolve_actor(by), ttl_min=ttl_min), lc)

    @mcp.tool()
    def loomind_release(
        slug: str,
        by: str = "",
        force: bool = False,
    ) -> Dict[str, Any]:
        """Release an active project claim."""
        _require_write()
        return operation_response(db.release(slug=slug, by=_resolve_actor(by), force=force), lc)

    @mcp.tool()
    def loomind_progress(
        slug: str,
        text: str,
        next: Optional[str] = None,
        by: str = "",
        release: bool = False,
    ) -> Dict[str, Any]:
        """Record validated project progress (updates projects.doing and appends an event)."""
        _require_write()
        try:
            return operation_response(db.record_progress(
                slug=slug,
                text=text,
                next_step=next,
                by=_resolve_actor(by),
                release=release,
            ), lc)
        except StyleValidationError as exc:
            return validation_response(exc.error_details, lc)

    @mcp.tool()
    def loomind_timeline(slug: str = "", days: int = 7) -> Dict[str, Any]:
        """Retrieve merged workspace events and git commits over the past N days."""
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
        try:
            return db.upsert_idea(
                title=title,
                type=type,
                stage=stage,
                stage_code=stage_code,
                body=body,
                project=project,
                summary=summary,
                by=_resolve_actor(by),
            )
        except StyleValidationError as exc:
            return validation_response(exc.error_details, lc)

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
        try:
            return db.create_decision(
                question=question,
                options=options,
                project=project,
                evidence=evidence,
                impact=impact,
                blocking=blocking,
                by=_resolve_actor(by),
            )
        except StyleValidationError as exc:
            return validation_response(exc.error_details, lc)

    @mcp.tool()
    def loomind_connections() -> Dict[str, Any]:
        """Read collector health, freshness, source bindings and diagnostics before using collected data."""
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
        try:
            return db.append_schedule(date=date, title=title, time=time, note=note,
                                      by=_resolve_actor(by))
        except Exception as exc:
            return {"ok": False, "reason": "schedule_failed",
                    "message_code": "operation.schedule_failed", "error": str(exc)}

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
        try:
            return db.upsert_project_detail(
                slug=slug, blocks=blocks, issues=issues, resources=resources,
                next_step=next_step, by=_resolve_actor(by),
            )
        except Exception as exc:
            return {"ok": False, "reason": "detail_failed",
                    "message_code": "operation.detail_failed", "error": str(exc)}

    @mcp.resource("loomind://now")
    def resource_now() -> str:
        """Live JSON snapshot of current focus, available, claimed, blocked, and recent events."""
        return json.dumps(present_result(db.get_status(), lc), ensure_ascii=False, indent=2)

    @mcp.resource("loomind://connections")
    def resource_connections() -> str:
        """Collector and registered-source health as JSON."""
        return json.dumps(db.get_connections(), ensure_ascii=False, indent=2)

    @mcp.resource("loomind://llms.txt")
    def resource_llms() -> str:
        """Full plain-text export of workspace knowledge and live state."""
        return db.render_llms_txt()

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
    auth_role_var.set("write")
    auth_actor_var.set(os.environ.get("LOOMIND_ACTOR", "mcp-stdio"))
    mcp = create_mcp_server(db, config)
    mcp.run(transport="stdio")
