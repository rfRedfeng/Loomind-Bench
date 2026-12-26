"""Shared, transactional business operations for HTTP, MCP and SDK adapters."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any

import jsonschema

from loomind_bench.core.identity import Principal, can_confirm
from loomind_bench.core.data_shape import shape_of
from loomind_bench.core.datasets import (
    ALL_OPERATIONS as DATASET_ALL_OPERATIONS,
    READ_OPERATIONS as DATASET_READ_OPERATIONS,
    WRITE_OPERATIONS as DATASET_WRITE_OPERATIONS,
    DatasetError,
    DatasetStore,
    is_dataset_resource,
    parse_dataset_id,
)
from loomind_bench.core.resources import READING_RESOURCE_SCHEMA, get_resource, list_resources, public_definition
from loomind_bench.core.validator import StyleValidationError, validate_progress_text
from loomind_bench.core.db import iso_from_ts


RECEIPT_TTL_SECONDS = 30 * 24 * 60 * 60
READING_KEY = "resource:custom.reading"


class OperationFailure(Exception):
    def __init__(self, reason: str, status: int, **details: Any):
        self.reason = reason
        self.status = status
        self.details = details
        super().__init__(reason)


def _error(reason: str, status: int, **details: Any) -> dict[str, Any]:
    return {"ok": False, "reason": reason, "status": status, **details}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class OperationService:
    """Dispatches explicitly registered business operations through shared policy."""

    def __init__(self, db, page_store=None, locale: str | None = None, provider_registry=None):
        self.db = db
        self.page_store = page_store
        self.locale = locale or db.config.agent_locale
        self.provider_registry = provider_registry

    def _providers(self):
        if self.provider_registry is None:
            from loomind_bench.core.providers import default_provider_registry
            self.provider_registry = default_provider_registry()
        return self.provider_registry

    def _provider_context(self):
        from pathlib import Path
        from loomind_bench.core.providers import ProviderContext
        ds_dir = self._dataset_store().datasets_dir
        return ProviderContext(
            db=self.db,
            datasets_dir=ds_dir,
            config=getattr(self.db, "config", None),
            workspace_root=ds_dir.parent if isinstance(ds_dir, Path) else Path("instance"),
            locale=self.locale,
        )

    def _dataset_store(self) -> DatasetStore:
        from pathlib import Path
        if self.page_store is not None:
            datasets_dir = self.page_store.pages_dir.parent / "datasets"
        elif getattr(self.db.config, "config_file", None):
            datasets_dir = Path(self.db.config.config_file).parent / "datasets"
        else:
            datasets_dir = Path("instance/datasets")
        return DatasetStore(datasets_dir)

    def _task_reference_error(self, resource_id, values, principal):
        from .r5_store import R5Store
        with self.db._connect() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='r7_bindings'").fetchone():
                return None
            rows = conn.execute("SELECT * FROM r7_bindings WHERE json_extract(config,'$.source')=?", (resource_id,)).fetchall()
            for row in rows:
                cfg = json.loads(row["config"])
                ref = values.get(cfg["task_ref_field"])
                if ref is None or ref == "":
                    continue
                store = R5Store(self.db, self._dataset_store().datasets_dir.parent)
                if not isinstance(ref, str) or not store.can(principal, row["project_slug"], "read"):
                    return _error("invalid_task_reference", 422)
                key = (row["project_slug"], row["workflow_id"])
                if cfg.get("revision"):
                    valid = conn.execute("SELECT 1 FROM r6_workflow_versions v, json_each(v.graph_json,'$.tasks') t "
                                         "WHERE v.project_slug=? AND v.workflow_id=? AND v.revision=? "
                                         "AND json_extract(t.value,'$.id')=?", (*key,cfg["revision"],ref)).fetchone()
                else:
                    valid = conn.execute("SELECT 1 FROM r6_tasks WHERE project_slug=? AND workflow_id=? AND task_id=? "
                                         "AND status!='removed'", (*key, ref)).fetchone()
                if not valid:
                    return _error("invalid_task_reference", 422, field=cfg["task_ref_field"])
        return None

    def _execute_dataset(self, resource_id: str, request: dict[str, Any], principal: Principal) -> dict[str, Any]:
        operation = str(request.get("operation") or "").strip()
        if operation not in DATASET_ALL_OPERATIONS:
            return _error("invalid_operation", 422, resource=resource_id, operation=operation)
        permission = "read" if operation in DATASET_READ_OPERATIONS else "write"
        if not principal.allows(permission, resource_id) and not (
            permission == "write" and principal.allows("write_only", resource_id)
        ):
            return _error("forbidden", 403, resource=resource_id, operation=operation)
        try:
            self._check_fields(request, {"operation", "id", "expected_revision", "request_id", "data", "match_by"})
            dataset_id = parse_dataset_id(resource_id)
            store = self._dataset_store()
            if operation == "describe":
                definition = store.describe(dataset_id)
                definition["availableOperations"] = [
                    op for op in definition["operations"]
                    if op in DATASET_READ_OPERATIONS or principal.allows("write", resource_id)
                ]
                return {"ok": True, "resource": definition}
            if operation == "read":
                params = request.get("data")
                if params is not None and not isinstance(params, dict):
                    return _error("validation_failed", 422, message="read data 必须是对象")
                opts = params or {}
                if not isinstance(opts.get("filter", {}), dict) or not isinstance(opts.get("q", ""), str):
                    return _error("validation_failed", 422, message="filter 应为对象，q 应为文本")
                if type(opts.get("offset", 0)) is not int or opts.get("offset", 0) < 0 or (
                    "limit" in opts and opts["limit"] is not None and (type(opts["limit"]) is not int or not 1 <= opts["limit"] <= 500)
                ):
                    return _error("validation_failed", 422, message="分页参数无效")
                if "expected_dataset_revision" in opts and opts["expected_dataset_revision"] is not None and type(opts["expected_dataset_revision"]) is not int:
                    return _error("validation_failed", 422, field="expected_dataset_revision", message="expected_dataset_revision 必须是整数")
                if "after_id" in opts and opts["after_id"] is not None and not isinstance(opts["after_id"], str):
                    return _error("validation_failed", 422, field="after_id", message="after_id 必须是字符串")
                return store.read(
                    dataset_id,
                    record_id=request.get("id"),
                    filter_map=opts.get("filter") if isinstance(opts.get("filter"), dict) else None,
                    sort=opts.get("sort") if isinstance(opts.get("sort"), list) else None,
                    q=opts.get("q") if isinstance(opts.get("q"), str) else None,
                    offset=int(opts.get("offset") or 0),
                    limit=opts.get("limit"),
                    view=str(opts.get("view") or "full"),
                    snippet_chars=opts.get("snippet_chars", 180),
                    max_bytes=opts.get("max_bytes"),
                    section=opts.get("section"),
                    fields=opts.get("fields"),
                    after_id=opts.get("after_id"),
                    expected_dataset_revision=opts.get("expected_dataset_revision"),
                    principal=principal,
                )
            if operation == "relations":
                rec_id = request.get("id")
                if not isinstance(rec_id, str) or not rec_id.strip():
                    return _error("validation_failed", 422, field="id", message="relations 必须提供目标记录 id")
                params = request.get("data")
                if params is not None and not isinstance(params, dict):
                    return _error("validation_failed", 422, message="relations data 必须是对象")
                opts = params or {}
                if "target_resources" in opts and opts["target_resources"] is not None and not isinstance(opts["target_resources"], list):
                    return _error("validation_failed", 422, field="target_resources", message="target_resources 必须是数组")
                if "include_aggregates" in opts and type(opts["include_aggregates"]) is not bool:
                    return _error("validation_failed", 422, field="include_aggregates", message="include_aggregates 必须是布尔值")
                if "expected_dataset_revision" in opts and opts["expected_dataset_revision"] is not None and type(opts["expected_dataset_revision"]) is not int:
                    return _error("validation_failed", 422, field="expected_dataset_revision", message="expected_dataset_revision 必须是整数")
                return store.relations(
                    dataset_id,
                    rec_id.strip(),
                    principal,
                    direction=str(opts.get("direction") or "both"),
                    depth=opts.get("depth", 1),
                    target_resources=opts.get("target_resources"),
                    limit_per_relation=opts.get("limit_per_relation", 5),
                    offset=opts.get("offset", 0),
                    after_id=opts.get("after_id"),
                    sort=opts.get("sort") if isinstance(opts.get("sort"), list) else None,
                    max_bytes=opts.get("max_bytes", 8192),
                    snippet_chars=opts.get("snippet_chars", 180),
                    include_aggregates=opts.get("include_aggregates", True),
                    expected_dataset_revision=opts.get("expected_dataset_revision"),
                )
            if operation == "aggregate":
                params = request.get("data")
                if not isinstance(params, dict) or not params.get("op"):
                    return _error("validation_failed", 422, field="data.op", message="aggregate 必须提供 data.op")
                return store.aggregate(
                    dataset_id,
                    op=str(params["op"]),
                    field=params.get("field"),
                    filter_map=params.get("filter") if isinstance(params.get("filter"), dict) else None,
                    label=params.get("label"),
                    group_by=params.get("group_by"),
                    metric_op=str(params.get("metric_op") or "count"),
                    metric_field=params.get("metric_field"),
                )
            if operation in {"create", "update", "sync"} and isinstance(request.get("data"), dict):
                problem = self._task_reference_error(resource_id, request["data"], principal)
                if problem:
                    return problem
            if operation == "sync":
                if request.get("id") is not None:
                    return _error("invalid_operation", 422, message="sync 不接受 id，请通过 match_by 匹配记录")
                result = store.sync(
                    dataset_id,
                    request.get("data"),
                    match_by=request.get("match_by"),
                    principal_id=principal.principal_id,
                    request_id=request.get("request_id"),
                    expected_revision=request.get("expected_revision"),
                    principal=principal,
                )
            elif operation == "create":
                if request.get("id") is not None:
                    return _error("invalid_operation", 422, message="create ids are assigned by the server")
                result = store.create(
                    dataset_id,
                    request.get("data"),
                    principal_id=principal.principal_id,
                    request_id=request.get("request_id"),
                    principal=principal,
                )
            elif operation == "update":
                result = store.update(
                    dataset_id,
                    request.get("id"),
                    request.get("expected_revision"),
                    request.get("data"),
                    principal_id=principal.principal_id,
                    request_id=request.get("request_id"),
                )
            else:  # delete
                result = store.delete(
                    dataset_id,
                    request.get("id"),
                    request.get("expected_revision"),
                    principal_id=principal.principal_id,
                    request_id=request.get("request_id"),
                )
        except OperationFailure as exc:
            return _error(exc.reason, exc.status, **exc.details)
        except DatasetError as exc:
            return _error(exc.reason, exc.status, **exc.details)

        replayed = bool(result.pop("_replayed", False))
        unchanged = result.get("action") == "unchanged"
        if not replayed and not unchanged and getattr(self.db, "event_bus", None) is not None:
            self.db._publish("dataset_changed", {
                "resource": resource_id,
                "dataset_id": dataset_id,
                "operation": operation,
                "id": result.get("id"),
                "revision": result.get("revision"),
                "dataset_revision": result.get("dataset_revision"),
            })
        return result

    def definitions(self, principal: Principal) -> dict[str, Any]:
        from loomind_bench.core.business_ops.associations import can_review

        items = []
        for spec in list_resources():
            read = principal.allows("read", spec["id"])
            write = principal.allows("write", spec["id"])
            if read:
                definition = public_definition(spec["id"])
                definition["availableOperations"] = [
                    op for op in spec["operations"]
                    if op in ("read", "describe")
                    or (op == "override_release" and "admin" in principal.permissions and write)
                    or (op != "override_release" and write
                        and (not (spec["id"] == "decisions" and op == "resolve") or can_confirm(principal))
                        and (not (spec["id"] == "associations" and op in {"confirm", "reject"})
                             or can_review(principal)))
                ]
                items.append(definition)
        for spec in self._dataset_store().list_datasets():
            rid = spec["id"]
            if principal.allows("read", rid):
                write = principal.allows("write", rid)
                item = dict(spec)
                item["availableOperations"] = [
                    op for op in spec["operations"]
                    if op in DATASET_READ_OPERATIONS or (write and op in DATASET_WRITE_OPERATIONS)
                ]
                items.append(item)
        ctx = self._provider_context()
        seen_ids = {item["id"] for item in items}
        for provider in self._providers().providers():
            if provider.plugin_id in ("core.datasets", "usage"):
                continue
            try:
                entries, _ = provider.list_capabilities(ctx)
            except Exception:
                continue
            by_resource: dict[str, list[dict[str, Any]]] = {}
            for entry in entries:
                decl = entry.get("declaration") or {}
                rid = str(entry.get("resource_id") or decl.get("resource_id") or "")
                if rid:
                    by_resource.setdefault(rid, []).append(decl)
            for rid in sorted(by_resource):
                if rid in seen_ids or not principal.allows("read", rid):
                    continue
                decls = by_resource[rid]
                seen_ids.add(rid)
                items.append({
                    "id": rid,
                    "plugin_id": provider.plugin_id,
                    "description": decls[0].get("content_summary", ""),
                    "operations": ["describe", "read"],
                    "availableOperations": ["describe", "read"],
                })
        cfg = self.db.config.semantic_search
        if cfg.enabled and any(principal.allows("read", resource) for resource in cfg.resources):
            from loomind_bench.semantic.index import DEFINITION
            items.append(DEFINITION)
        return {"resources": items}

    def _discover(self, request, principal):
        from loomind_bench.semantic.index import DEFINITION, SemanticIndex
        operation = request.get("operation")
        try:
            if operation == "describe":
                self._check_fields(request, {"operation"})
                cfg = self.db.config.semantic_search
                if not cfg.enabled:
                    return _error("semantic_disabled", 503, mode="semantic")
                if not any(principal.allows("read", resource) for resource in cfg.resources):
                    return _error("forbidden", 403)
                return {"ok": True, "resource": DEFINITION}
            if operation not in ("search", "similar"):
                return _error("invalid_operation", 422, resource="context")
            self._check_fields(request, {"operation", "data"})
            return SemanticIndex(self.db).search(operation, request.get("data"), principal)
        except OperationFailure as exc:
            return _error(exc.reason, exc.status, **exc.details)

    def execute(self, resource_id: str, request: dict[str, Any], principal: Principal, *,
                source: str = "", actor_label: str | None = None) -> dict[str, Any]:
        if "write_only" in principal.permissions:
            if (not is_dataset_resource(resource_id) or not principal.allows("write_only", resource_id)
                    or request.get("operation") not in DATASET_WRITE_OPERATIONS):
                return _error("forbidden", 403)
            result = self._execute_dataset(resource_id, request, principal)
            # Neither successful writes nor CAS conflicts may disclose records.
            keys = ("ok", "status", "reason", "id", "revision", "request_id")
            return {key: result[key] for key in keys if key in result}
        if resource_id == "context":
            return self._discover(request, principal)
        if is_dataset_resource(resource_id):
            return self._execute_dataset(resource_id, request, principal)
        spec = get_resource(resource_id)
        if spec is None:
            return self._execute_provider(resource_id, request, principal)
        operation = str(request.get("operation") or "").strip()
        if operation not in spec["operations"]:
            return _error("invalid_operation", 422, resource=resource_id, operation=operation)
        permission = "read" if operation in ("read", "describe") else "write"
        if resource_id == "projects" and operation == "organization_update":
            # Project organization maintenance may be granted either globally
            # ("projects") or for one explicit project ("project:<slug>").
            slug = request.get("slug") or request.get("id")
            scoped = isinstance(slug, str) and slug.strip() and principal.allows("write", f"project:{slug.strip()}")
            if not (principal.allows("write", "projects") or scoped):
                return _error("forbidden", 403, resource=resource_id, operation=operation)
        elif not principal.allows(permission, resource_id):
            return _error("forbidden", 403, resource=resource_id, operation=operation)
        if resource_id == "decisions" and operation == "resolve" and not can_confirm(principal):
            return _error("human_confirmation_required", 403, resource=resource_id)
        if operation == "describe":
            known_catalog = None
            fields = {"operation"}
            options = request.get("data")
            if (resource_id in {"projects", "ideas"} and isinstance(options, dict)
                    and set(options) == {"cover_catalog_version"} and isinstance(options["cover_catalog_version"], str)):
                known_catalog = options["cover_catalog_version"]
                fields.add("data")
            try:
                self._check_fields(request, fields)
            except OperationFailure as exc:
                return _error(exc.reason, exc.status, **exc.details)
            return {"ok": True, "resource": public_definition(resource_id, known_catalog=known_catalog)}
        if resource_id == "custom.reading":
            try:
                reading_fields = {
                    "read": {"operation", "collection", "id"},
                    "create": {"operation", "collection", "request_id", "data"},
                    "update": {"operation", "collection", "id", "expected_revision", "request_id", "data"},
                    "delete": {"operation", "collection", "id", "expected_revision", "request_id"},
                }
                self._check_fields(request, reading_fields[operation])
                return self._reading(operation, request, principal, source or principal.source,
                                     actor_label if actor_label is not None else principal.actor_label)
            except OperationFailure as exc:
                return _error(exc.reason, exc.status, **exc.details)
            except jsonschema.ValidationError as exc:
                return _error("validation_failed", 422, errors=[{
                    "path": "/" + "/".join(str(p) for p in exc.absolute_path),
                    "message": exc.message,
                }])
        if resource_id in {"pages", "connections", "usage"}:
            if operation != "read":
                return _error("invalid_operation", 422, resource=resource_id, operation=operation)
            if not principal.allows("read", resource_id):
                return _error("forbidden", 403, resource=resource_id)
            if self._has_provider_selector(request):
                return self._execute_provider(resource_id, request, principal)
            try:
                from loomind_bench.core.business_ops.observability import read
                return read(self, resource_id, request)
            except OperationFailure as exc:
                return _error(exc.reason, exc.status, **exc.details)
        if resource_id in {"projects", "claims", "ideas", "decisions", "schedules", "actions",
                           "associations", "annotations"}:
            from loomind_bench.core import business_ops as business_operations
            if resource_id in {"projects", "ideas"} and operation == "read" and request.get("data") == {"view": "cover"}:
                from .r8_covers import compact_read
                try:
                    self._check_fields(request, {"operation", "slug", "id", "data"})
                    return compact_read(self.db, principal, resource_id, request)
                except OperationFailure as exc:
                    return _error(exc.reason, exc.status, **exc.details)
            result = business_operations.execute(
                self, resource_id, operation, request, principal,
                source or principal.source,
                actor_label if actor_label is not None else principal.actor_label,
            )
            if resource_id in {"projects", "ideas"} and operation in {"read", "create", "update"} and result.get("ok"):
                # Fresh projection after commit, including on receipt replay. Never publish it to SSE.
                from .r8_covers import project_result
                return project_result(self.db, principal, resource_id, result)
            return result
        return _error("resource_not_found", 404, resource=resource_id)

    @staticmethod
    def _has_provider_selector(request: dict[str, Any]) -> bool:
        data = request.get("data")
        return isinstance(data, dict) and any(
            key in data for key in ("capability_id", "capabilityId", "local_id", "localId", "projection", "params")
        )

    def _execute_provider(self, resource_id: str, request: dict[str, Any], principal: Principal) -> dict[str, Any]:
        from loomind_bench.core.providers import (
            ProviderError,
            read_capability_binding,
            resolve_capability_binding,
        )

        if not principal.allows("read", resource_id):
            return _error("forbidden", 403, resource=resource_id)
        ctx = self._provider_context()
        provider_registry = self._providers()
        operation = str(request.get("operation") or "").strip()
        if operation not in ("describe", "read"):
            return _error("invalid_operation", 422, resource=resource_id, operation=operation)
        try:
            self._check_fields(request, {"operation", "data"})
        except OperationFailure as exc:
            return _error(exc.reason, exc.status, **exc.details)

        if operation == "describe":
            found = provider_registry.find_by_resource(resource_id, ctx)
            if found is None:
                return _error("resource_not_found", 404, resource=resource_id)
            provider, enabled = found
            try:
                entries, _ = provider.list_capabilities(ctx)
            except Exception as exc:
                return _error("provider_unavailable", 503, resource=resource_id, message=str(exc))
            matching = [
                entry.get("declaration") or {}
                for entry in entries
                if (entry.get("resource_id") or (entry.get("declaration") or {}).get("resource_id")) == resource_id
            ]
            return {
                "ok": True,
                "resource": {
                    "id": resource_id,
                    "plugin_id": provider.plugin_id,
                    "api_version": provider.api_version,
                    "enabled": enabled,
                    "operations": ["describe", "read"],
                    "availableOperations": ["describe", "read"],
                    "capabilities": matching,
                },
            }

        opts = request.get("data")
        if opts is not None and not isinstance(opts, dict):
            return _error("validation_failed", 422, field="data", message="read data 必须是对象")
        opts = opts or {}
        cap_id = opts.get("capability_id") if "capability_id" in opts else opts.get("capabilityId")
        local_id = opts.get("local_id") if "local_id" in opts else opts.get("localId")
        if not local_id and isinstance(opts.get("projection"), str):
            local_id = opts.get("projection")
        if cap_id is not None and not isinstance(cap_id, str):
            return _error("validation_failed", 422, field="capability_id", message="capability_id 必须是字符串")
        if local_id is not None and not isinstance(local_id, str):
            return _error("validation_failed", 422, field="local_id", message="local_id 必须是字符串")
        if "params" in opts:
            params = opts.get("params")
        else:
            params = {
                key: value for key, value in opts.items()
                if key not in ("local_id", "capability_id", "localId", "capabilityId", "projection")
            }
        try:
            binding = resolve_capability_binding(
                provider_registry,
                ctx,
                capability_id=cap_id if isinstance(cap_id, str) and cap_id.strip() else None,
                resource_id=resource_id,
                local_id=local_id if isinstance(local_id, str) and local_id.strip() else None,
                params=params,
            )
            result = read_capability_binding(binding, ctx)
        except ProviderError as exc:
            return _error(exc.reason, exc.status, resource=resource_id, **exc.details)
        except Exception as exc:
            return _error("provider_error", 500, resource=resource_id, message=str(exc))
        return {
            "ok": True,
            "resource": binding.resource_id,
            "capability_id": binding.capability_id,
            "plugin_id": binding.plugin_id,
            "local_id": binding.local_id,
            "api_version": binding.api_version,
            "contract_version": binding.contract_version,
            "params": binding.params,
            "data": result,
        }

    def _check_fields(self, request: dict[str, Any], allowed: set[str]) -> None:
        unknown = sorted(key for key, value in request.items() if key not in allowed and value is not None)
        if unknown:
            raise OperationFailure("validation_failed", 422, errors=[{
                "path": "/" + key, "message": "unknown field",
            } for key in unknown])

    def _read_resource(self, conn: sqlite3.Connection) -> tuple[dict[str, Any], int]:
        row = conn.execute("SELECT value_json, revision FROM site_kv WHERE key=?", (READING_KEY,)).fetchone()
        if row is None:
            data, revision = {"records": []}, 0
        else:
            try:
                data = json.loads(row["value_json"])
            except (TypeError, json.JSONDecodeError):
                raise OperationFailure("resource_corrupt", 500, resource="custom.reading")
            revision = int(row["revision"])
        jsonschema.validate(data, READING_RESOURCE_SCHEMA)
        return data, revision

    def _reading(self, operation: str, request: dict[str, Any], principal: Principal,
                 source: str, actor_label: str) -> dict[str, Any]:
        collection = request.get("collection")
        if collection not in (None, "/records"):
            raise OperationFailure("invalid_collection", 422, collection=collection)
        if operation == "read":
            with self.db._connect() as conn:
                data, revision = self._read_resource(conn)
            record_id = request.get("id")
            if record_id:
                record = next((item for item in data["records"] if item["id"] == record_id), None)
                if record is None:
                    return _error("record_not_found", 404, resource="custom.reading", id=record_id)
                payload = record
            else:
                payload = data
            return {
                "ok": True, "resource": "custom.reading", "id": record_id,
                "revision": revision, "resource_revision": revision,
                "shape": shape_of(payload), "data": payload,
            }

        request_id = self._require_request_id(request)
        request_hash = self._request_hash("custom.reading", operation, request)
        now_ts = time.time()
        now_iso = iso_from_ts(now_ts)
        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = self._receipt(conn, principal.principal_id, request_id, request_hash)
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                data, revision = self._read_resource(conn)
                expected = request.get("expected_revision")
                if operation != "create" and type(expected) is not int:
                    raise OperationFailure("revision_required", 422, expected_revision=revision)
                if expected is not None and expected != revision:
                    raise OperationFailure("revision_conflict", 409, current_revision=revision)

                records = list(data["records"])
                changed = True
                if operation == "create":
                    if request.get("id") is not None:
                        raise OperationFailure("invalid_operation", 422, message="create ids are assigned by the server")
                    fields = request.get("data")
                    if not isinstance(fields, dict) or "title" not in fields:
                        raise OperationFailure("validation_failed", 422, errors=[{"path": "/data/title", "message": "required"}])
                    if set(fields) - {"title", "note"}:
                        raise OperationFailure("validation_failed", 422, errors=[{"path": "/data", "message": "unknown field"}])
                    record_id = self._next_reading_id(conn, records)
                    record = {"id": record_id, "title": fields["title"]}
                    if "note" in fields:
                        record["note"] = fields["note"]
                    records.append(record)
                    result_record = record
                elif operation == "update":
                    record_id = str(request.get("id") or "")
                    index = next((i for i, record in enumerate(records) if record["id"] == record_id), None)
                    if index is None:
                        raise OperationFailure("record_not_found", 404, id=record_id)
                    fields = request.get("data")
                    if not isinstance(fields, dict) or not fields or set(fields) - {"title", "note"}:
                        raise OperationFailure("validation_failed", 422, errors=[{"path": "/data", "message": "expected title and/or note"}])
                    result_record = dict(records[index])
                    result_record.update(fields)
                    changed = result_record != records[index]
                    records[index] = result_record
                else:  # delete
                    record_id = str(request.get("id") or "")
                    index = next((i for i, record in enumerate(records) if record["id"] == record_id), None)
                    if index is None:
                        raise OperationFailure("record_not_found", 404, id=record_id)
                    result_record = records.pop(index)

                new_data = {"records": records}
                jsonschema.validate(new_data, READING_RESOURCE_SCHEMA)
                new_revision = revision + 1 if changed else revision
                event_id = None
                if changed:
                    conn.execute(
                        "INSERT INTO site_kv (key,value_json,updated_at,revision) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at,revision=excluded.revision",
                        (READING_KEY, _json(new_data), now_iso, new_revision),
                    )
                    event_cursor = conn.execute(
                        "INSERT INTO events (slug,kind,actor,summary,detail,created_at,created_ts,source,actor_label) "
                        "VALUES ('','resource',?,?,?, ?,?,?,?)",
                        (principal.principal_id, "Reading record " + operation, record_id,
                         now_iso, now_ts, source, actor_label),
                    )
                    event_id = int(event_cursor.lastrowid)
                result = {
                    "ok": True, "resource": "custom.reading", "id": record_id,
                    "revision": new_revision, "resource_revision": new_revision,
                    "data": result_record if operation != "delete" else None,
                    "shape": shape_of(result_record), "changed": changed,
                    "effects": ([{"resource": "events", "id": str(event_id)}] if event_id else []),
                    "affected_pages": [], "duplicate": False,
                }
                self._store_receipt(conn, principal.principal_id, request_id, request_hash, result, now_iso, now_ts)
                conn.execute("COMMIT")
            except OperationFailure:
                conn.execute("ROLLBACK")
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        if changed:
            self.db._publish("resource", {"resource": "custom.reading", "id": record_id, "revision": new_revision})
        return result

    def _read_project(self, request: dict[str, Any]) -> dict[str, Any]:
        slug = str(request.get("slug") or request.get("id") or "").strip()
        if not slug:
            raise OperationFailure("validation_failed", 422, errors=[{"path": "/slug", "message": "required"}])
        with self.db._connect() as conn:
            row = conn.execute("SELECT slug,name,doing,next,revision FROM projects WHERE slug=?", (slug,)).fetchone()
        if row is None:
            return _error("record_not_found", 404, resource="projects", id=slug)
        record = dict(row)
        return {"ok": True, "resource": "projects", "id": slug, "revision": record["revision"], "data": record}

    def _project_progress(self, request: dict[str, Any], principal: Principal,
                          source: str, actor_label: str) -> dict[str, Any]:
        request_id = self._require_request_id(request)
        expected = request.get("expected_revision")
        if type(expected) is not int:
            raise OperationFailure("revision_required", 422)
        slug = str(request.get("slug") or "").strip()
        text = str(request.get("text") or "")
        next_step = request.get("next_step")
        if not slug:
            raise OperationFailure("validation_failed", 422, errors=[{"path": "/slug", "message": "required"}])
        validate_progress_text(text, self.db.config, next_step)
        clean_text = text.strip()
        clean_next = next_step.strip() if isinstance(next_step, str) and next_step.strip() else None
        request_hash = self._request_hash("projects", "progress", request)
        now_ts = time.time()
        now_iso = iso_from_ts(now_ts)

        with self.db._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = self._receipt(conn, principal.principal_id, request_id, request_hash,
                                      replay_request=("projects", "progress", request))
                if prior is not None:
                    conn.execute("ROLLBACK")
                    return prior
                project = conn.execute("SELECT slug,doing,next,revision,extra_json FROM projects WHERE slug=?", (slug,)).fetchone()
                if project is None:
                    raise OperationFailure("record_not_found", 404, resource="projects", id=slug)
                try:
                    archived = bool(json.loads(project["extra_json"] or "{}").get("archived"))
                except (TypeError, json.JSONDecodeError, AttributeError):
                    archived = False
                if archived:
                    raise OperationFailure("project_archived", 409, resource="projects", id=slug)
                current_revision = int(project["revision"])
                if expected != current_revision:
                    raise OperationFailure("revision_conflict", 409, current_revision=current_revision)

                conn.execute("DELETE FROM claims WHERE expires_at<=?", (now_ts,))
                claim = conn.execute("SELECT claimed_by,principal_id FROM claims WHERE slug=?", (slug,)).fetchone()
                if principal.kind == "agent" and (claim is None or claim["principal_id"] != principal.principal_id):
                    raise OperationFailure("claim_required", 403, resource="projects", id=slug)
                if claim and claim["principal_id"] and claim["principal_id"] != principal.principal_id:
                    raise OperationFailure("held_by_other", 409, resource="projects", id=slug)
                if claim and not claim["principal_id"] and principal.kind == "agent":
                    raise OperationFailure("claim_required", 403, resource="projects", id=slug)
                if (claim and not claim["principal_id"] and principal.kind == "human"
                        and claim["claimed_by"] not in {"web", "workspace-user"}):
                    raise OperationFailure("held_by_other", 409, resource="projects", id=slug)
                target_next = clean_next if clean_next is not None else project["next"]
                changed = project["doing"] != clean_text or project["next"] != target_next
                new_revision = current_revision
                event_id = None
                if changed:
                    new_revision += 1
                    conn.execute(
                        "UPDATE projects SET doing=?,next=?,updated_at=?,revision=? WHERE slug=? AND revision=?",
                        (clean_text,target_next,now_iso,new_revision,slug,current_revision),
                    )
                    event_cursor = conn.execute(
                        "INSERT INTO events (slug,kind,actor,summary,detail,created_at,created_ts,source,actor_label) "
                        "VALUES (?,'progress',?,?,?,?,?,?,?)",
                        (slug, principal.principal_id, clean_text, clean_next or "", now_iso,
                         now_ts, source, actor_label),
                    )
                    event_id = int(event_cursor.lastrowid)
                result = {
                    "ok": True, "resource": "projects", "id": slug,
                    "revision": new_revision, "resource_revision": new_revision,
                    "data": {"slug": slug, "doing": clean_text, "next": target_next},
                    "changed": changed,
                    "effects": ([{"resource": "events", "id": str(event_id)}] if event_id else []),
                    "affected_pages": ["overview", "projects", "activity"],
                    "duplicate": False,
                }
                self._store_receipt(conn, principal.principal_id, request_id, request_hash, result, now_iso, now_ts)
                conn.execute("COMMIT")
            except OperationFailure:
                conn.execute("ROLLBACK")
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        if changed:
            self.db._publish("progress", result)
        return result

    def _next_reading_id(self, conn: sqlite3.Connection, records: list[dict[str, Any]]) -> str:
        row = conn.execute("SELECT next_value FROM resource_sequences WHERE resource_id='custom.reading'").fetchone()
        value = int(row["next_value"]) if row else 1
        largest_existing = 0
        for record in records:
            record_id = record.get("id")
            if isinstance(record_id, str) and record_id.startswith("reading-"):
                suffix = record_id.removeprefix("reading-")
                if suffix.isdigit():
                    largest_existing = max(largest_existing, int(suffix))
        value = max(value, largest_existing + 1)
        conn.execute(
            "INSERT INTO resource_sequences(resource_id,next_value) VALUES('custom.reading',?) "
            "ON CONFLICT(resource_id) DO UPDATE SET next_value=excluded.next_value",
            (value + 1,),
        )
        return f"reading-{value:04d}"

    def _require_request_id(self, request: dict[str, Any]) -> str:
        value = request.get("request_id")
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise OperationFailure("request_id_required", 422)
        return value.strip()

    def _request_hash(self, resource_id: str, operation: str, request: dict[str, Any]) -> str:
        collection = request.get("collection")
        if resource_id == "custom.reading" and collection is None:
            collection = "/records"
        canonical = {
            "resource": resource_id,
            "operation": operation,
            "collection": collection,
            "id": request.get("id"),
            "expected_revision": request.get("expected_revision"),
            "data": request.get("data"),
            "slug": request.get("slug"),
            "text": request.get("text"),
            "next_step": request.get("next_step"),
        }
        target = {key: request[key] for key in (
            "project_slug", "source_resource", "record_id", "author_id",
            "include_cleared", "note", "flagged",
        ) if key in request}
        if target:
            canonical["target"] = target
        return hashlib.sha256(_json(canonical).encode("utf-8")).hexdigest()

    def _receipt(self, conn, principal_id: str, request_id: str, request_hash: str, *,
                 replay_request: tuple[str, str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT request_hash,result_json,expires_at FROM operation_receipts WHERE principal_id=? AND request_id=?",
            (principal_id, request_id),
        ).fetchone()
        if row is None:
            return None
        if float(row["expires_at"]) <= time.time():
            conn.execute(
                "DELETE FROM operation_receipts WHERE principal_id=? AND request_id=?",
                (principal_id, request_id),
            )
            return None
        if row["request_hash"] != request_hash and replay_request:
            # Legacy MCP always supplies project_slug=None, while HTTP omits that unused selector.
            # Accept either existing digest for these two resources. Never normalize data.cover=null.
            resource, operation, request = replay_request
            if resource in {"projects", "ideas"} and request.get("project_slug") is None:
                alternate = dict(request)
                if "project_slug" in alternate:
                    del alternate["project_slug"]
                else:
                    alternate["project_slug"] = None
                request_hash = self._request_hash(resource, operation, alternate)
        if row["request_hash"] != request_hash:
            raise OperationFailure("request_id_conflict", 409, request_id=request_id)
        result = json.loads(row["result_json"])
        result["duplicate"] = True
        return result

    def _store_receipt(self, conn, principal_id, request_id, request_hash, result, now_iso, now_ts) -> None:
        conn.execute("DELETE FROM operation_receipts WHERE expires_at<=?", (now_ts,))
        conn.execute(
            "INSERT INTO operation_receipts(principal_id,request_id,request_hash,result_json,committed_at,expires_at) VALUES(?,?,?,?,?,?)",
            (principal_id, request_id, request_hash, _json(result), now_iso, now_ts + RECEIPT_TTL_SECONDS),
        )
