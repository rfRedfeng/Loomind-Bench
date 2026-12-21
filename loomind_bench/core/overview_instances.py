"""Semantic overview card instances layered on the existing overview page layout."""
from __future__ import annotations

import copy
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from loomind_bench.core import regions

INSTANCE_REGION_ID = "overview-instances"
INSTANCE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
WIDTH_COLUMNS = {"third": 4, "half": 6, "full": 12}
WIDTH_ALIASES = {4: "third", 6: "half", 12: "full"}
DEFAULT_WIDTH_BY_TYPE = {"Metric": "third", "ChartCard": "half"}
HEIGHT_BY_TYPE = {"ChartCard": 4}


class InstanceError(Exception):
    def __init__(self, reason: str, message: str, **details: Any):
        self.reason = reason
        self.message = message
        self.details = details
        super().__init__(message)


def normalize_width(raw: Any, card_type: str = "Metric") -> str:
    if raw is None:
        return DEFAULT_WIDTH_BY_TYPE.get(card_type, "third")
    if isinstance(raw, int) and raw in WIDTH_ALIASES:
        return WIDTH_ALIASES[raw]
    if isinstance(raw, str) and raw in WIDTH_COLUMNS:
        return raw
    raise InstanceError("invalid_width", "宽度偏好必须是 third、half 或 full", width=raw)


def normalize_instances(page: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = page.get("instances")
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        iid = item.get("id")
        if not isinstance(iid, str) or not INSTANCE_ID_RE.fullmatch(iid):
            continue
        inst = copy.deepcopy(item)
        inst.setdefault("params", {})
        inst.setdefault("hidden", False)
        inst["width"] = normalize_width(inst.get("width"), str(inst.get("card_type") or "Metric"))
        out.append(inst)
    return out


def _layout_order(component_id: str, desktop_regions: List[Dict[str, Any]]) -> Tuple[int, int, int, bool]:
    for ri, region in enumerate(desktop_regions or []):
        if not isinstance(region, dict):
            continue
        if region.get("mode") == "columns":
            for ci, column in enumerate(region.get("columns") or []):
                for ii, item in enumerate(column.get("items") or []):
                    if isinstance(item, dict) and item.get("id") == component_id:
                        return (ri, ci * 1000 + ii, 0, bool(item.get("hidden")))
        else:
            for item in region.get("items") or []:
                if isinstance(item, dict) and item.get("id") == component_id:
                    return (ri, int(item.get("y", 0)), int(item.get("x", 0)), bool(item.get("hidden")))
    return (len(desktop_regions or []), 999999, 999999, False)


def _legacy_width(component_id: str, desktop_regions: List[Dict[str, Any]]) -> str:
    for region in desktop_regions or []:
        if not isinstance(region, dict) or region.get("mode") == "columns":
            continue
        for item in region.get("items") or []:
            if isinstance(item, dict) and item.get("id") == component_id:
                w = item.get("w")
                if isinstance(w, int):
                    if w >= 9:
                        return "full"
                    if w >= 5:
                        return "half"
                return "third"
    return "full"


def _ordered(instances: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [copy.deepcopy(i) for i in instances]


def _move(instances: List[Dict[str, Any]], iid: str, position: Any) -> List[Dict[str, Any]]:
    idx = next((i for i, inst in enumerate(instances) if inst["id"] == iid), None)
    if idx is None:
        raise InstanceError("unknown_instance", f"总览实例 {iid!r} 不存在", instance_id=iid)
    item = instances.pop(idx)
    if position is None or position == "last":
        instances.append(item)
        return instances
    if position == "first":
        instances.insert(0, item)
        return instances
    if isinstance(position, int) and not isinstance(position, bool):
        if position < 0 or position > len(instances):
            raise InstanceError("invalid_position", "位置索引超出范围", position=position)
        instances.insert(position, item)
        return instances
    if isinstance(position, dict):
        if "before" in position:
            target = next((i for i, inst in enumerate(instances) if inst["id"] == position["before"]), None)
            if target is None:
                raise InstanceError("unknown_instance", f"目标实例 {position['before']!r} 不存在", instance_id=position["before"])
            instances.insert(target, item)
            return instances
        if "after" in position:
            target = next((i for i, inst in enumerate(instances) if inst["id"] == position["after"]), None)
            if target is None:
                raise InstanceError("unknown_instance", f"目标实例 {position['after']!r} 不存在", instance_id=position["after"])
            instances.insert(target + 1, item)
            return instances
    raise InstanceError("invalid_position", "position 必须为 first、last、整数或 {before/after: id}", position=position)


def _next_instance_id(existing: set[str]) -> str:
    n = 1
    while f"inst-{n}" in existing:
        n += 1
    if n > 9999:
        raise InstanceError("instance_limit", "无法生成新的实例 ID")
    return f"inst-{n}"


def _target(op: Dict[str, Any]) -> Tuple[str, str]:
    app = op.get("target_app") or op.get("app_id")
    view = op.get("target_view") or op.get("view_id")
    target = op.get("target") or op.get("card")
    if (not app or not view) and isinstance(target, str) and "." in target:
        app, view = target.split(".", 1)
    if not isinstance(app, str) or not app or not isinstance(view, str) or not view:
        raise InstanceError("invalid_target", "添加卡片需要 target_app 与 target_view（或 target=app.view）")
    return app, view


def apply_instance_operations(
    page: Dict[str, Any],
    layout: Dict[str, Any],
    operations: List[Dict[str, Any]],
    validate_card: Callable[[Dict[str, Any], bool], Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    if not isinstance(operations, list) or not operations:
        raise InstanceError("validation_failed", "operations 必须是非空数组")
    instances = _ordered(normalize_instances(page))
    base_page = copy.deepcopy(page)
    components = base_page.get("components") or []
    managed_ids = {inst["id"] for inst in normalize_instances(page)}
    desktop_regions = copy.deepcopy(layout.get("desktop") or [])
    existing_ids = {str(c.get("id")) for c in components if isinstance(c, dict)} | {i["id"] for i in instances}
    diff: List[str] = []
    validated: Dict[str, Dict[str, Any]] = {}
    changed_ids: set[str] = set()
    migrated: List[str] = []

    for idx, op in enumerate(operations):
        if not isinstance(op, dict):
            raise InstanceError("validation_failed", f"operations[{idx}] 必须是对象")
        action = str(op.get("action") or "").strip()
        try:
            if action == "add":
                app, view = _target(op)
                iid = op.get("instance_id") or op.get("id")
                if iid is not None:
                    if not isinstance(iid, str) or not INSTANCE_ID_RE.fullmatch(iid):
                        raise InstanceError("invalid_instance_id", "实例 ID 必须以小写字母开头，仅含小写字母/数字/_/-，不超过 40 字符", instance_id=iid)
                    if iid in existing_ids:
                        raise InstanceError("instance_exists", f"组件或实例 ID {iid!r} 已存在", instance_id=iid)
                else:
                    iid = _next_instance_id(existing_ids)
                params = op.get("params")
                if params is not None and not isinstance(params, dict):
                    raise InstanceError("validation_failed", "params 必须是对象")
                inst: Dict[str, Any] = {
                    "id": iid,
                    "target_app": app,
                    "target_view": view,
                    "heading": str(op.get("heading") or ""),
                    "params": copy.deepcopy(params or {}),
                    "hidden": bool(op.get("hidden", False)),
                    "width": op.get("width"),
                }
                meta = validate_card(inst, True)
                inst.update(meta.get("instance_fields") or {})
                if not inst["heading"]:
                    inst["heading"] = str(meta.get("heading") or meta.get("card_def") or view)
                inst["card_type"] = str(meta.get("card_type") or "Metric")
                inst["width"] = normalize_width(op.get("width"), inst["card_type"])
                position = op.get("position")
                if position is None or position == "last":
                    instances.append(inst)
                else:
                    instances.append(inst)
                    instances = _move(instances, iid, position)
                existing_ids.add(iid)
                validated[iid] = meta
                changed_ids.add(iid)
                diff.append(f"add_instance:{iid}->{app}.{view}")
            elif action == "remove":
                iid = str(op.get("instance_id") or op.get("id") or "")
                idx_i = next((i for i, inst in enumerate(instances) if inst["id"] == iid), None)
                if idx_i is None:
                    raise InstanceError("unknown_instance", f"总览实例 {iid!r} 不存在", instance_id=iid)
                instances.pop(idx_i)
                existing_ids.discard(iid)
                changed_ids.discard(iid)
                validated.pop(iid, None)
                diff.append(f"remove_instance:{iid}")
            elif action == "update":
                iid = str(op.get("instance_id") or op.get("id") or "")
                inst = next((i for i in instances if i["id"] == iid), None)
                if inst is None:
                    raise InstanceError("unknown_instance", f"总览实例 {iid!r} 不存在", instance_id=iid)
                if "heading" in op:
                    inst["heading"] = str(op["heading"] or "")
                if "hidden" in op:
                    if type(op["hidden"]) is not bool:
                        raise InstanceError("validation_failed", "hidden 必须是布尔值")
                    inst["hidden"] = op["hidden"]
                if "params" in op:
                    if op["params"] is not None and not isinstance(op["params"], dict):
                        raise InstanceError("validation_failed", "params 必须是对象")
                    inst["params"] = copy.deepcopy(op["params"] or {})
                if "width" in op:
                    inst["width"] = normalize_width(op["width"], str(inst.get("card_type") or "Metric"))
                meta = validate_card(inst, True)
                inst.update(meta.get("instance_fields") or {})
                inst["card_type"] = str(meta.get("card_type") or inst.get("card_type") or "Metric")
                if not inst.get("heading"):
                    inst["heading"] = str(meta.get("heading") or inst["id"])
                inst["width"] = normalize_width(inst.get("width"), inst["card_type"])
                validated[iid] = meta
                changed_ids.add(iid)
                diff.append(f"update_instance:{iid}")
            elif action in ("move", "reorder"):
                if action == "reorder" and isinstance(op.get("order"), list):
                    order = [str(x) for x in op["order"]]
                    if sorted(order) != sorted(i["id"] for i in instances):
                        raise InstanceError("invalid_order", "order 必须恰好包含全部实例 ID 各一次")
                    by_id = {i["id"]: i for i in instances}
                    instances = [by_id[i] for i in order]
                    diff.append("reorder_instances")
                else:
                    iid = str(op.get("instance_id") or op.get("id") or "")
                    instances = _move(instances, iid, op.get("position"))
                    diff.append(f"move_instance:{iid}")
            elif action == "migrate_legacy":
                requested = op.get("component_id") or op.get("id")
                all_legacy = bool(op.get("all"))
                legacy: List[Tuple[Tuple[int, int, int, bool], Dict[str, Any]]] = []
                for comp in components:
                    if not isinstance(comp, dict) or comp.get("type") != "ViewRef":
                        continue
                    cid = comp.get("id")
                    if cid in managed_ids:
                        continue
                    if any(inst["id"] == cid for inst in instances):
                        continue
                    if requested and not all_legacy and cid != requested:
                        continue
                    props = comp.get("props") or {}
                    app = props.get("targetApp")
                    view = props.get("targetView")
                    if not isinstance(app, str) or not isinstance(view, str):
                        continue
                    order_key = _layout_order(cid, desktop_regions)
                    legacy.append((order_key, comp))
                legacy.sort(key=lambda item: item[0])
                if not legacy:
                    raise InstanceError("unknown_component", f"没有可迁移的旧 ViewRef 组件 {requested!r}", component_id=requested)
                for order_key, comp in legacy:
                    cid = comp["id"]
                    props = comp.get("props") or {}
                    inst = {
                        "id": cid,
                        "target_app": props.get("targetApp"),
                        "target_view": props.get("targetView"),
                        "heading": str(props.get("heading") or ""),
                        "params": copy.deepcopy(props.get("params") if isinstance(props.get("params"), dict) else {}),
                        "hidden": bool(order_key[3]),
                        "width": _legacy_width(cid, desktop_regions),
                        "legacy_migrated": True,
                    }
                    meta = validate_card(inst, True)
                    inst.update(meta.get("instance_fields") or {})
                    inst["card_type"] = str(meta.get("card_type") or "Metric")
                    if not inst["heading"]:
                        inst["heading"] = str(meta.get("heading") or cid)
                    inst["width"] = normalize_width(inst["width"], inst["card_type"])
                    instances.append(inst)
                    existing_ids.add(cid)
                    managed_ids.add(cid)
                    validated[cid] = meta
                    changed_ids.add(cid)
                    migrated.append(cid)
                    diff.append(f"migrate_legacy:{cid}")
            else:
                raise InstanceError("invalid_action", f"不支持的总览操作: {action!r}", action=action)
        except InstanceError as exc:
            exc.details.setdefault("failed_index", idx)
            raise

    new_page, new_layout = materialize_overview(page, layout, instances)
    info = {
        "diff": diff,
        "changed_ids": sorted(changed_ids),
        "migrated": migrated,
        "validated": validated,
    }
    return instances, new_page, new_layout, info


def materialize_overview(page: Dict[str, Any], layout: Dict[str, Any], instances: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    new_page = copy.deepcopy(page)
    old_ids = {i["id"] for i in normalize_instances(page)}
    new_ids = {i["id"] for i in instances}
    components = []
    for comp in page.get("components") or []:
        if not isinstance(comp, dict):
            continue
        cid = comp.get("id")
        props = comp.get("props") or {}
        if cid in old_ids or props.get("managedInstance") is True or cid in new_ids:
            continue
        components.append(copy.deepcopy(comp))
    for inst in instances:
        props: Dict[str, Any] = {
            "heading": inst.get("heading") or inst.get("target_view"),
            "targetApp": inst["target_app"],
            "targetView": inst["target_view"],
            "frame": inst.get("frame") or "card",
            "instanceId": inst["id"],
            "width": inst["width"],
            "managedInstance": True,
        }
        if inst.get("params"):
            props["params"] = copy.deepcopy(inst["params"])
        components.append({"id": inst["id"], "type": "ViewRef", "props": props})
    new_page["components"] = components
    new_page["instances"] = copy.deepcopy(instances)

    new_layout = copy.deepcopy(layout)
    desk = [r for r in copy.deepcopy(layout.get("desktop") or []) if isinstance(r, dict) and r.get("id") != INSTANCE_REGION_ID]
    mob = [r for r in copy.deepcopy(layout.get("mobile") or []) if isinstance(r, dict) and r.get("id") != INSTANCE_REGION_ID]
    remove_ids = old_ids | new_ids

    def _clean(regs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for region in regs:
            if not isinstance(region, dict):
                continue
            if region.get("mode") == "columns":
                cols = []
                for col in region.get("columns") or []:
                    if not isinstance(col, dict):
                        continue
                    items = [it for it in (col.get("items") or []) if isinstance(it, dict) and it.get("id") not in remove_ids]
                    if items:
                        cols.append({**col, "items": items})
                if cols:
                    out.append({**region, "columns": cols})
            else:
                items = [it for it in (region.get("items") or []) if isinstance(it, dict) and it.get("id") not in remove_ids]
                if items:
                    out.append({**region, "items": items})
        return out

    desk = _clean(desk)
    mob = _clean(mob)
    if instances:
        boxes: List[Dict[str, Any]] = []
        x = y = row_h = 0
        for inst in instances:
            w = WIDTH_COLUMNS[inst["width"]]
            h = HEIGHT_BY_TYPE.get(inst.get("card_type") or "Metric", 2)
            if x + w > 12:
                x = 0
                y += row_h
                row_h = 0
            box: Dict[str, Any] = {"id": inst["id"], "x": x, "y": y, "w": w, "h": h}
            if inst.get("hidden"):
                box["hidden"] = True
            boxes.append(box)
            x += w
            row_h = max(row_h, h)
        desk.append({"id": INSTANCE_REGION_ID, "mode": "grid", "items": boxes})
        mob_items: List[Dict[str, Any]] = []
        for inst in instances:
            item: Dict[str, Any] = {"id": inst["id"], "h": "auto"}
            if inst.get("hidden"):
                item["hidden"] = True
            mob_items.append(item)
        mob.append({"id": INSTANCE_REGION_ID, "mode": "columns", "columns": [{"width": 12, "items": mob_items}]})
    new_layout = {"revision": layout.get("revision", "0"), "desktop": desk, "mobile": mob}
    return new_page, new_layout


def summary_view(page: Dict[str, Any], layout: Dict[str, Any]) -> Dict[str, Any]:
    instances = normalize_instances(page)
    managed_ids = {i["id"] for i in instances}
    legacy_cards = []
    legacy_components = []
    for comp in page.get("components") or []:
        if not isinstance(comp, dict):
            continue
        cid = comp.get("id")
        if cid in managed_ids:
            continue
        props = comp.get("props") or {}
        if comp.get("type") == "ViewRef":
            legacy_cards.append({
                "id": cid,
                "target_app": props.get("targetApp"),
                "target_view": props.get("targetView"),
                "heading": props.get("heading"),
                "managed": False,
                "hidden": _layout_order(cid, layout.get("desktop") or [])[3],
            })
        else:
            legacy_components.append({
                "id": cid,
                "type": comp.get("type"),
                "hidden": _layout_order(cid, layout.get("desktop") or [])[3],
            })
    return {"instances": instances, "legacy_cards": legacy_cards, "legacy_components": legacy_components}
