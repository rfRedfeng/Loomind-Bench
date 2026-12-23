"""Project organization rules and authorization-aware discovery.

The organization definition is stored at ``Project.extra.organization``.  It
describes purpose and mappings only; concrete fields and executable operations
always come from the owning Dataset and the caller's current permissions.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

from loomind_bench.core.datasets import (
    ALL_OPERATIONS,
    DATASET_ID_RE,
    READ_OPERATIONS,
    RESOURCE_PREFIX,
    WRITE_OPERATIONS,
    DatasetError,
    DatasetStore,
)
from loomind_bench.core.identity import Principal


ORGANIZATION_VERSION = 1
PROJECT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
AREA_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
AREA_RESOURCE_RE = re.compile(r"^dataset\.[a-z][a-z0-9_]*$")
MAX_SYNC_RULES_BYTES = 8192

_ORGANIZATION_KEYS = {"version", "revision", "project_slug", "purpose", "areas", "sync_rules"}
_UPDATE_KEYS = {"version", "revision", "project_slug", "purpose", "areas", "sync_rules"}
_AREA_KEYS = {"id", "label", "purpose", "app", "view", "resource", "match_by", "sync"}


class OrganizationError(Exception):
    """Validation / authorization error with a stable API reason."""

    def __init__(self, reason: str, status: int, *, message: Optional[str] = None, **details: Any):
        super().__init__(message or reason)
        self.reason = reason
        self.status = int(status)
        self.message = message or reason
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "reason": self.reason,
            "status": self.status,
            "message": self.message,
        }
        payload.update(self.details)
        return payload


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_string_list(value: Any, path: str, errors: list[dict[str, str]], *, minimum: int = 1) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or len(value) < minimum:
        errors.append({"path": path, "message": "必须是非空字符串数组"})
        return []
    out: list[str] = []
    for idx, item in enumerate(value):
        if not _is_nonempty_str(item):
            errors.append({"path": f"{path}/{idx}", "message": "必须是非空字符串"})
            continue
        out.append(item.strip())
    if len(set(out)) != len(out):
        errors.append({"path": path, "message": "匹配键不能重复"})
    return out


def validate_definition(raw: Any, *, project_slug: Optional[str] = None) -> dict[str, Any]:
    """Validate and normalize an incoming organization definition.

    Raises ``OrganizationError("validation_failed", 422, errors=[...])`` when
    fields are missing, malformed or inconsistent.
    """
    errors: list[dict[str, str]] = []
    if not isinstance(raw, dict):
        raise OrganizationError(
            "validation_failed", 422,
            errors=[{"path": "/data", "message": "组织定义必须是对象"}],
            message="组织定义必须是对象",
        )

    unknown = sorted(set(raw) - _UPDATE_KEYS)
    for key in unknown:
        errors.append({"path": f"/data/{key}", "message": "unknown field"})

    version = raw.get("version")
    if type(version) is not int:
        errors.append({"path": "/data/version", "message": "必须为整数"})
    elif version != ORGANIZATION_VERSION:
        errors.append({"path": "/data/version", "message": f"仅支持版本 {ORGANIZATION_VERSION}"})

    if "revision" in raw and raw["revision"] is not None:
        if type(raw["revision"]) is not int or raw["revision"] < 1:
            errors.append({"path": "/data/revision", "message": "revision 必须为正整数"})
        # revision is managed by the server and intentionally ignored here.

    if "project_slug" in raw and raw["project_slug"] is not None:
        incoming_slug = raw["project_slug"]
        if not isinstance(incoming_slug, str) or not PROJECT_SLUG_RE.fullmatch(incoming_slug):
            errors.append({"path": "/data/project_slug", "message": "无效项目 slug"})
        elif project_slug is not None and incoming_slug != project_slug:
            errors.append({"path": "/data/project_slug", "message": "必须与请求项目一致"})

    purpose = raw.get("purpose")
    if not _is_nonempty_str(purpose):
        errors.append({"path": "/data/purpose", "message": "必须是非空字符串"})
        purpose_norm = ""
    else:
        purpose_norm = purpose.strip()
        if len(purpose_norm) > 4000:
            errors.append({"path": "/data/purpose", "message": "长度不能超过 4000"})

    raw_areas = raw.get("areas")
    areas: list[dict[str, Any]] = []
    if not isinstance(raw_areas, list) or not raw_areas:
        errors.append({"path": "/data/areas", "message": "必须是非空数组"})
    else:
        seen_area_ids: set[str] = set()
        for idx, raw_area in enumerate(raw_areas):
            base = f"/data/areas/{idx}"
            if not isinstance(raw_area, dict):
                errors.append({"path": base, "message": "区域定义必须是对象"})
                continue
            for key in sorted(set(raw_area) - _AREA_KEYS):
                errors.append({"path": f"{base}/{key}", "message": "unknown field"})

            area_id = raw_area.get("id")
            if not isinstance(area_id, str) or not AREA_ID_RE.fullmatch(area_id):
                errors.append({"path": f"{base}/id", "message": "区域 ID 必须以小写字母开头，仅含小写字母/数字/_/-"})
                area_id_norm = ""
            else:
                area_id_norm = area_id
                if area_id in seen_area_ids:
                    errors.append({"path": f"{base}/id", "message": "区域 ID 重复"})
                seen_area_ids.add(area_id)

            label = raw_area.get("label")
            if not _is_nonempty_str(label):
                errors.append({"path": f"{base}/label", "message": "必须是非空字符串"})
                label_norm = ""
            else:
                label_norm = label.strip()

            area_purpose = raw_area.get("purpose")
            if not _is_nonempty_str(area_purpose):
                errors.append({"path": f"{base}/purpose", "message": "必须是非空字符串"})
                area_purpose_norm = ""
            else:
                area_purpose_norm = area_purpose.strip()

            app = raw_area.get("app")
            if not _is_nonempty_str(app) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", app):
                errors.append({"path": f"{base}/app", "message": "无效的 App ID"})
                app_norm = ""
            else:
                app_norm = app

            view = raw_area.get("view")
            if not _is_nonempty_str(view):
                errors.append({"path": f"{base}/view", "message": "必须是非空字符串"})
                view_norm = ""
            else:
                view_norm = view.strip()

            resource = raw_area.get("resource")
            if not isinstance(resource, str) or not AREA_RESOURCE_RE.fullmatch(resource):
                errors.append({"path": f"{base}/resource", "message": "来源必须是 dataset.<id>"})
                resource_norm = ""
            else:
                resource_norm = resource

            match_by = _validate_string_list(raw_area.get("match_by"), f"{base}/match_by", errors)

            sync = raw_area.get("sync")
            if _is_nonempty_str(sync):
                if len(sync.strip()) > 2000:
                    errors.append({"path": f"{base}/sync", "message": "长度不能超过 2000"})
                sync_norm: Any = sync.strip()
            elif isinstance(sync, dict) and sync:
                try:
                    encoded = json.dumps(sync, ensure_ascii=False, sort_keys=True)
                except (TypeError, ValueError):
                    encoded = ""
                if not encoded or len(encoded.encode("utf-8")) > 2000:
                    errors.append({"path": f"{base}/sync", "message": "同步规则必须可序列化且不超过 2000 字节"})
                    sync_norm = {}
                else:
                    sync_norm = copy.deepcopy(sync)
            else:
                errors.append({"path": f"{base}/sync", "message": "必须是非空字符串或对象"})
                sync_norm = ""

            areas.append({
                "id": area_id_norm,
                "label": label_norm,
                "purpose": area_purpose_norm,
                "app": app_norm,
                "view": view_norm,
                "resource": resource_norm,
                "match_by": match_by,
                "sync": sync_norm,
            })

    raw_sync_rules = raw.get("sync_rules", {})
    if raw_sync_rules is None:
        raw_sync_rules = {}
    if not isinstance(raw_sync_rules, dict):
        errors.append({"path": "/data/sync_rules", "message": "必须是对象"})
        sync_rules: dict[str, Any] = {}
    else:
        try:
            encoded_rules = json.dumps(raw_sync_rules, ensure_ascii=False)
        except (TypeError, ValueError):
            errors.append({"path": "/data/sync_rules", "message": "必须可序列化"})
            encoded_rules = ""
        if len(encoded_rules.encode("utf-8")) > MAX_SYNC_RULES_BYTES:
            errors.append({"path": "/data/sync_rules", "message": f"不能超过 {MAX_SYNC_RULES_BYTES} 字节"})
        sync_rules = copy.deepcopy(raw_sync_rules)

    if errors:
        raise OrganizationError(
            "validation_failed", 422,
            errors=errors,
            message="组织定义校验失败: " + errors[0]["message"],
        )

    return {
        "version": ORGANIZATION_VERSION,
        "purpose": purpose_norm,
        "areas": areas,
        "sync_rules": sync_rules,
    }


def merge_organization(
    previous: Optional[dict[str, Any]],
    raw: Any,
    *,
    project_slug: str,
) -> tuple[dict[str, Any], bool]:
    """Return ``(stored_organization, changed)`` with managed revision."""
    normalized = validate_definition(raw, project_slug=project_slug)
    if previous is None:
        stored = {
            "version": ORGANIZATION_VERSION,
            "revision": 1,
            "project_slug": project_slug,
            **normalized,
        }
        return stored, True

    prev_core = {key: previous.get(key) for key in ("project_slug", "version", "purpose", "areas", "sync_rules")}
    next_core = {
        "project_slug": previous.get("project_slug", project_slug),
        "version": normalized["version"],
        "purpose": normalized["purpose"],
        "areas": normalized["areas"],
        "sync_rules": normalized["sync_rules"],
    }
    if prev_core == next_core:
        # Keep the previously stored object (normalized shape) unchanged.
        return copy.deepcopy(previous), False

    try:
        prev_rev = int(previous.get("revision", 0))
    except (TypeError, ValueError):
        prev_rev = 0
    stored = {
        "version": ORGANIZATION_VERSION,
        "revision": max(1, prev_rev + 1),
        "project_slug": project_slug,
        **normalized,
    }
    return stored, True


def validate_stored_organization(raw: Any, *, project_slug: str) -> dict[str, Any]:
    """Validate an organization read back from a project record."""
    if not isinstance(raw, dict):
        raise OrganizationError(
            "organization_invalid", 409,
            errors=[{"path": "/extra/organization", "message": "组织规则必须是对象"}],
            project_slug=project_slug,
            message="项目组织规则损坏",
        )
    error_list: list[dict[str, str]] = []
    version = raw.get("version")
    if type(version) is not int or version != ORGANIZATION_VERSION:
        error_list.append({"path": "/extra/organization/version", "message": "不受支持的规则版本"})
    revision = raw.get("revision")
    if type(revision) is not int or revision < 1:
        error_list.append({"path": "/extra/organization/revision", "message": "revision 必须为正整数"})
    stored_slug = raw.get("project_slug")
    if stored_slug is None:
        error_list.append({"path": "/extra/organization/project_slug", "message": "缺少项目归属"})
    elif stored_slug != project_slug:
        error_list.append({"path": "/extra/organization/project_slug", "message": "项目归属不一致"})
    if error_list:
        raise OrganizationError(
            "organization_invalid", 409,
            errors=error_list,
            project_slug=project_slug,
            message="项目组织规则损坏或版本不受支持",
        )
    try:
        definition = validate_definition(raw, project_slug=project_slug)
    except OrganizationError as exc:
        raise OrganizationError(
            "organization_invalid", 409,
            errors=exc.details.get("errors") or [{"path": "/extra/organization", "message": str(exc)}],
            project_slug=project_slug,
            message="项目组织规则损坏: " + exc.message,
        ) from exc
    return {
        "version": ORGANIZATION_VERSION,
        "revision": revision,
        "project_slug": project_slug,
        "purpose": definition["purpose"],
        "areas": definition["areas"],
        "sync_rules": definition["sync_rules"],
    }


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def inspect_area_target(
    area: dict[str, Any],
    *,
    project_slug: str,
    pages_dir: Path,
    datasets_dir: Path,
) -> dict[str, Any]:
    """Check the real App/View/Dataset and logical ownership for one area."""
    problems: list[dict[str, str]] = []
    app_doc: Optional[dict[str, Any]] = None
    view_info: Optional[dict[str, Any]] = None
    app_owner: Optional[str] = None
    app_id = area.get("app") if isinstance(area.get("app"), str) else ""
    view_id = area.get("view") if isinstance(area.get("view"), str) else ""
    resource = area.get("resource") if isinstance(area.get("resource"), str) else ""

    app_path = pages_dir / app_id / "app.json" if app_id else Path("/nonexistent")
    if not app_id or not app_path.is_file():
        problems.append({
            "path": "/app", "code": "target_missing",
            "message": f"App {app_id!r} 不存在",
        })
    else:
        app_doc = _read_json(app_path)
        if app_doc is None:
            problems.append({
                "path": "/app", "code": "target_missing",
                "message": f"App {app_id!r} 的 app.json 无法读取",
            })
        else:
            owner = app_doc.get("project_slug")
            if not isinstance(owner, str) or not owner.strip():
                problems.append({
                    "path": "/app", "code": "ownership_missing",
                    "message": f"App {app_id!r} 未声明 project_slug 归属",
                })
            else:
                app_owner = owner
                if owner != project_slug:
                    problems.append({
                        "path": "/app", "code": "ownership_mismatch",
                        "message": f"App {app_id!r} 归属项目 {owner!r}，不属于 {project_slug!r}",
                    })
            for raw_view in app_doc.get("views") or []:
                if isinstance(raw_view, dict) and raw_view.get("id") == view_id:
                    view_info = {
                        "id": raw_view.get("id"),
                        "type": raw_view.get("type"),
                        "source": raw_view.get("source"),
                        "heading": raw_view.get("heading"),
                        "instance_id": raw_view.get("instance_id"),
                        "actions": list(raw_view.get("actions") or []),
                    }
                    break
            if view_info is None:
                problems.append({
                    "path": "/view", "code": "target_missing",
                    "message": f"App {app_id!r} 中不存在视图 {view_id!r}",
                })
            else:
                mapped_source = view_info.get("source")
                if mapped_source != resource:
                    problems.append({
                        "path": "/view",
                        "code": "mapping_mismatch",
                        "message": (
                            f"视图 {view_id!r} 的来源 {mapped_source!r} "
                            f"与区域配置的来源 {resource!r} 不一致"
                        ),
                    })

    dataset_info: Optional[dict[str, Any]] = None
    source_operations: list[str] = []
    dataset_owner: Optional[str] = None
    if not resource.startswith(RESOURCE_PREFIX):
        problems.append({
            "path": "/resource", "code": "target_missing",
            "message": "来源必须是 dataset.<id>",
        })
    else:
        dataset_id = resource[len(RESOURCE_PREFIX):]
        store = DatasetStore(datasets_dir)
        try:
            desc = store.describe(dataset_id)
        except DatasetError as exc:
            problems.append({
                "path": "/resource",
                "code": "target_missing",
                "message": f"数据集 {resource} 不存在: {exc.reason}",
            })
        else:
            dataset_info = dict(desc)
            source_operations = list(desc.get("operations") or [])
            owner = desc.get("project_slug")
            if not isinstance(owner, str) or not owner.strip():
                problems.append({
                    "path": "/resource", "code": "ownership_missing",
                    "message": f"数据集 {resource} 未声明 project_slug 归属",
                })
            else:
                dataset_owner = owner
                if owner != project_slug:
                    problems.append({
                        "path": "/resource", "code": "ownership_mismatch",
                        "message": f"数据集 {resource} 归属项目 {owner!r}，不属于 {project_slug!r}",
                    })
            field_ids = {str(f.get("id")) for f in desc.get("fields") or [] if isinstance(f, dict)}
            for idx, key in enumerate(area.get("match_by") or []):
                if key not in field_ids:
                    problems.append({
                        "path": f"/match_by/{idx}", "code": "field_missing",
                        "message": f"匹配键 {key!r} 不在数据集 {resource} 的字段中",
                    })

    codes = {p["code"] for p in problems}
    if "ownership_mismatch" in codes:
        status = "ownership_mismatch"
    elif "ownership_missing" in codes:
        status = "ownership_missing"
    elif "target_missing" in codes:
        status = "target_missing"
    elif "mapping_mismatch" in codes:
        status = "mapping_mismatch"
    elif "field_missing" in codes:
        status = "field_missing"
    else:
        status = "ready"

    return {
        "status": status,
        "available": status == "ready",
        "problems": problems,
        "app": app_doc,
        "view": view_info,
        "dataset": dataset_info,
        "source_operations": source_operations,
        "ownership": {"app": app_owner, "dataset": dataset_owner},
    }


def validate_definition_targets(
    definition: dict[str, Any],
    *,
    project_slug: str,
    pages_dir: Path,
    datasets_dir: Path,
) -> list[dict[str, Any]]:
    """Validate every area target, raising a precise error on failure."""
    inspections: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    codes: set[str] = set()

    for idx, area in enumerate(definition["areas"]):
        meta = inspect_area_target(area, project_slug=project_slug, pages_dir=pages_dir, datasets_dir=datasets_dir)
        inspections.append(meta)
        for problem in meta["problems"]:
            codes.add(problem["code"])
            errors.append({
                "path": f"/data/areas/{idx}{problem['path']}",
                "message": f"{problem['message']} ({problem['code']})",
            })

    if not errors:
        return inspections
    if "ownership_mismatch" in codes:
        reason, status = "ownership_mismatch", 409
    elif "ownership_missing" in codes:
        reason, status = "ownership_missing", 409
    elif "target_missing" in codes:
        reason, status = "target_missing", 422
    elif "mapping_mismatch" in codes:
        reason, status = "mapping_mismatch", 422
    else:
        reason, status = "field_missing", 422
    raise OrganizationError(
        reason, status,
        errors=errors,
        project_slug=project_slug,
        message="区域目标校验失败: " + errors[0]["message"],
    )


def _project_summary(project: dict[str, Any]) -> dict[str, Any]:
    keys = ("slug", "name", "kind", "status", "domain", "visibility", "parent", "is_main", "revision")
    out = {key: project.get(key) for key in keys if key in project}
    out.setdefault("slug", project.get("slug"))
    return out


def _organization_revision(extra: Any) -> Optional[int]:
    if not isinstance(extra, dict):
        return None
    org = extra.get("organization")
    if not isinstance(org, dict):
        return None
    rev = org.get("revision")
    return rev if type(rev) is int and rev >= 1 else 0


def _authorized_project_grant(principal: Principal, slug: str) -> bool:
    return bool(
        principal.allows("read", "projects")
        or principal.allows("read", f"project:{slug}")
    )


def _owned_resource_readable(
    principal: Principal,
    slug: str,
    *,
    org: Optional[dict[str, Any]],
    pages_dir: Path,
    datasets_dir: Path,
) -> bool:
    if org is not None:
        for area in org.get("areas") or []:
            resource = area.get("resource")
            if isinstance(resource, str) and principal.allows("read", resource):
                return True
        return False
    # Rules missing: a caller with an explicit grant on one of the project's
    # owned resources may enter the rule-building flow.
    try:
        for desc in DatasetStore(datasets_dir).list_datasets():
            if desc.get("project_slug") == slug and principal.allows("read", desc["id"]):
                return True
    except DatasetError:
        pass
    if pages_dir.exists():
        for entry in sorted(pages_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            app_doc = _read_json(entry / "app.json")
            if not app_doc or app_doc.get("project_slug") != slug:
                continue
            if principal.allows("read", f"page:{app_doc.get('id') or entry.name}"):
                return True
            for raw_view in app_doc.get("views") or []:
                source = raw_view.get("source") if isinstance(raw_view, dict) else None
                if isinstance(source, str) and source.startswith(RESOURCE_PREFIX) and principal.allows("read", source):
                    return True
    return False


def _can_view_project(
    principal: Principal,
    project: dict[str, Any],
    *,
    org: Optional[dict[str, Any]],
    pages_dir: Path,
    datasets_dir: Path,
) -> bool:
    slug = str(project.get("slug") or "")
    if _authorized_project_grant(principal, slug):
        return True
    return _owned_resource_readable(
        principal, slug, org=org, pages_dir=pages_dir, datasets_dir=datasets_dir,
    )


def _visible_area(
    area: dict[str, Any],
    meta: dict[str, Any],
    principal: Principal,
) -> dict[str, Any]:
    resource = area["resource"]
    can_read = bool(principal.allows("read", resource))
    can_write = bool(principal.allows("write", resource))
    source_ops = list(meta.get("source_operations") or [])
    read_ops = [op for op in source_ops if op in READ_OPERATIONS and can_read] if meta["available"] else []
    write_ops = [op for op in source_ops if op in WRITE_OPERATIONS and can_write] if meta["available"] else []
    operations = read_ops + write_ops

    source_payload: Optional[dict[str, Any]] = None
    if meta["available"] and meta.get("dataset") is not None:
        desc = meta["dataset"]
        source_payload = {
            "resource": desc["id"],
            "dataset_id": desc["dataset_id"],
            "label": desc.get("label"),
            "description": desc.get("description"),
            "storage": desc.get("storage"),
            "storage_kind": desc.get("storage_kind"),
            "version": desc.get("version"),
            "fields": desc.get("fields") or [],
            "operations": source_ops,
        }

    app_payload = None
    if meta["available"] and meta.get("app") is not None:
        app_payload = {
            "id": meta["app"].get("id"),
            "label": meta["app"].get("label"),
            "route": meta["app"].get("route"),
            "purpose": meta["app"].get("purpose"),
            "project_slug": meta["app"].get("project_slug"),
        }

    payload: dict[str, Any] = {
        "id": area["id"],
        "label": area["label"],
        "purpose": area["purpose"],
        "app": area["app"],
        "view": area["view"],
        "resource": resource,
        "match_by": list(area["match_by"]),
        "sync": area["sync"],
        "status": meta["status"],
        "available": bool(meta["available"]),
        "operations": operations,
        "allowed_operations": operations,
        "read_operations": read_ops,
        "write_operations": write_ops,
        "can_read": can_read,
        "can_write": bool(can_write and meta["available"]),
        "app_info": app_payload,
        "view_info": meta.get("view") if meta["available"] else None,
        "source": source_payload,
        "feedback": {
            "resource": "annotations",
            "scope": "record",
            "match_by": list(area["match_by"]),
            "available": bool(meta["available"]),
            "agent_can_read": bool(principal.allows("read", "annotations")),
            "agent_can_write": bool(principal.allows("write", "annotations")),
            "human_can_write": bool(meta["available"]),
        },
    }
    if not meta["available"]:
        payload["problems"] = meta.get("problems") or []
    return payload


def _signature(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def project_claim_blocker(principal: Principal, claim: Optional[dict[str, Any]]) -> Optional[str]:
    """Report the blocker for project mutations using the current active claim."""
    if principal.kind == "agent" and (claim is None or claim["principal_id"] != principal.principal_id):
        return "claim_required"
    if claim and claim["principal_id"] and claim["principal_id"] != principal.principal_id:
        return "held_by_other"
    if (claim and not claim["principal_id"] and principal.kind == "human"
            and claim["claimed_by"] not in {"web", "workspace-user"}):
        return "held_by_other"
    return None


def _setup(
    project: dict[str, Any], principal: Principal, active_claim: Optional[dict[str, Any]],
    *, complete: bool,
) -> dict[str, Any]:
    slug = str(project["slug"])
    extra = project.get("extra")
    if not (principal.allows("write", "projects") or principal.allows("write", f"project:{slug}")):
        reason = "project_write_required"
    elif isinstance(extra, dict) and extra.get("archived"):
        reason = "project_archived"
    elif not complete:
        reason = "incomplete_visibility"
    else:
        reason = project_claim_blocker(principal, active_claim)
        if reason == "claim_required" and not principal.allows("write", "claims"):
            reason = "claim_permission_required"
    return {
        "resource": "projects",
        "operation": "organization_update",
        "slug": slug,
        "expected_revision": project.get("revision"),
        "can_update": reason is None,
        "blocked_reason": reason,
    }


def discover_project(
    project: dict[str, Any],
    principal: Principal,
    *,
    pages_dir: Path,
    datasets_dir: Path,
    known_revision: Optional[int] = None,
    known_authorization: Optional[str] = None,
    compact: bool = False,
    active_claim: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build the authorized project view for an existing project record."""
    slug = str(project.get("slug") or "")
    if known_revision is not None and (type(known_revision) is not int or known_revision < 0):
        raise OrganizationError(
            "validation_failed", 422,
            errors=[{"path": "/known_revision", "message": "必须是非负整数"}],
            message="known_revision 必须是非负整数",
        )
    if known_authorization is not None and not isinstance(known_authorization, str):
        raise OrganizationError(
            "validation_failed", 422,
            errors=[{"path": "/known_authorization", "message": "必须是字符串"}],
            message="known_authorization 必须是字符串",
        )

    extra = project.get("extra")
    if not isinstance(extra, dict):
        extra = {}
    raw_org = extra.get("organization")
    org_probe: Optional[dict[str, Any]] = raw_org if isinstance(raw_org, dict) else None

    if not _can_view_project(
        principal, project, org=org_probe, pages_dir=pages_dir, datasets_dir=datasets_dir,
    ):
        raise OrganizationError(
            "forbidden", 403,
            resource="projects",
            project_slug=slug,
            message="无权查看该项目组织规则",
        )

    project_summary = _project_summary(project)
    view = "project_compact" if compact else "project"
    if raw_org is None:
        return {
            "ok": True,
            "view": view,
            "status": "organization_missing",
            "reason": "organization_missing",
            "organization_missing": True,
            "needs_organization": True,
            "changed": True,
            "unchanged": False,
            "project": project_summary,
            "organization": None,
            "rules_version": None,
            "organization_revision": None,
            "purpose": None,
            "sync_rules": None,
            "areas": [],
            "visible_areas": [],
            "operations": [],
            "feedback": {
                "resource": "annotations",
                "available": False,
                "agent_can_read": bool(principal.allows("read", "annotations")),
            },
            "setup": _setup(project, principal, active_claim, complete=True),
            "authorization_signature": None,
        }

    org = validate_stored_organization(raw_org, project_slug=slug)

    visible_areas: list[dict[str, Any]] = []
    for area in org["areas"]:
        resource = area["resource"]
        if not principal.allows("read", resource):
            continue
        meta = inspect_area_target(
            area, project_slug=slug, pages_dir=pages_dir, datasets_dir=datasets_dir,
        )
        visible_areas.append(_visible_area(area, meta, principal))

    operations_union: list[str] = []
    for area in visible_areas:
        for op in area["operations"]:
            if op not in operations_union:
                operations_union.append(op)

    setup = None
    if compact:
        setup = _setup(project, principal, active_claim, complete=len(visible_areas) == len(org["areas"]))
    auth_sig = _signature({
        "project": slug,
        "organization_revision": org["revision"],
        "areas": visible_areas,
        "feedback": {"resource": "annotations", "read": bool(principal.allows("read", "annotations"))},
        **({"view": view, "setup_blocker": setup["blocked_reason"]} if setup is not None else {}),
    })

    if known_revision == org["revision"] and known_authorization == auth_sig:
        return {
            "ok": True,
            "view": view,
            "status": "organization_ready",
            "reason": "not_modified",
            "changed": False,
            "unchanged": True,
            "project": project_summary,
            "organization": {
                "version": org["version"],
                "revision": org["revision"],
                "project_slug": slug,
                "purpose": org["purpose"],
                "sync_rules": org["sync_rules"],
                "unchanged": True,
            },
            "rules_version": org["revision"],
            "organization_revision": org["revision"],
            "purpose": org["purpose"],
            "sync_rules": org["sync_rules"],
            "authorization_signature": auth_sig,
            **({"setup": setup} if setup is not None else {}),
        }

    if compact:
        visible_ids = {area["id"] for area in visible_areas}
        return {
            "ok": True,
            "view": view,
            "status": "organization_ready",
            "reason": "ok",
            "changed": bool(known_revision is not None and known_revision != org["revision"]),
            "unchanged": False,
            "project": project_summary,
            "organization": {**org, "areas": [area for area in org["areas"] if area["id"] in visible_ids]},
            "rules_version": org["revision"],
            "area_access": {
                area["id"]: {
                    "available": area["available"],
                    "status": area["status"],
                    "operations": area["operations"],
                    **({"problems": area["problems"]} if not area["available"] else {}),
                }
                for area in visible_areas
            },
            "feedback": {
                "resource": "annotations",
                "agent_can_read": bool(principal.allows("read", "annotations")),
                "agent_can_write": bool(principal.allows("write", "annotations")),
            },
            "setup": setup,
            "authorization_signature": auth_sig,
        }

    org_payload = {
        "version": org["version"],
        "revision": org["revision"],
        "project_slug": slug,
        "purpose": org["purpose"],
        "sync_rules": org["sync_rules"],
        "areas": visible_areas,
    }
    return {
        "ok": True,
        "view": "project",
        "status": "organization_ready",
        "reason": "ok",
        "changed": bool(known_revision is not None and known_revision != org["revision"]),
        "unchanged": False,
        "known_revision": known_revision,
        "project": project_summary,
        "organization": org_payload,
        "rules_version": org["revision"],
        "organization_revision": org["revision"],
        "purpose": org["purpose"],
        "sync_rules": org["sync_rules"],
        "areas": visible_areas,
        "visible_areas": visible_areas,
        "operations": operations_union,
        "feedback": {
            "resource": "annotations",
            "available": all(a["feedback"]["available"] for a in visible_areas) if visible_areas else False,
            "agent_can_read": bool(principal.allows("read", "annotations")),
            "agent_can_write": bool(principal.allows("write", "annotations")),
        },
        "authorization_signature": auth_sig,
    }


def resolve_project_slug(
    principal: Principal,
    projects: list[dict[str, Any]],
    *,
    pages_dir: Path,
    datasets_dir: Path,
) -> Optional[str]:
    """Resolve a unique visible project when the caller did not pass a slug."""
    candidates: list[str] = []
    for project in projects:
        slug = str(project.get("slug") or "")
        if not slug:
            continue
        extra = project.get("extra") if isinstance(project.get("extra"), dict) else {}
        raw_org = extra.get("organization")
        org_probe = raw_org if isinstance(raw_org, dict) else None
        if _can_view_project(principal, project, org=org_probe, pages_dir=pages_dir, datasets_dir=datasets_dir):
            candidates.append(slug)
    if not candidates:
        raise OrganizationError(
            "project_not_found", 404,
            projects="projects",
            message="没有可识别的授权项目",
        )
    if len(candidates) > 1:
        raise OrganizationError(
            "project_ambiguous", 409,
            candidates=candidates,
            message="存在多个可见项目，请明确指定 project_slug",
        )
    return candidates[0]


__all__ = [
    "ORGANIZATION_VERSION",
    "OrganizationError",
    "validate_definition",
    "merge_organization",
    "validate_stored_organization",
    "inspect_area_target",
    "validate_definition_targets",
    "discover_project",
    "resolve_project_slug",
]
