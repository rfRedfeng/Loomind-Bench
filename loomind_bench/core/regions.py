"""区域级布局。

一个页面由若干区域从上往下排列，每个区域内部是一种布局模式：

    {
      "revision": 4,
      "desktop": [
        { "id": "summary", "mode": "grid",    "items":   [{"id":"count","x":0,"y":0,"w":6,"h":2}] },
        { "id": "main",    "mode": "columns", "columns": [{"width":7,"items":[{"id":"focus","h":"auto"}]}] }
      ]
    }

不支持嵌套：区域里不能再套区域。

旧的平布局 `{"desktop": [{id,x,y,w,h}, ...]}` 仍然能读，会包成 id 为 "default"
的单个 grid 区域；写回时如果只有一个 default grid，仍写成平的，避免把每个旧
文件都改写一遍。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .layout import COLUMNS, DEFAULT_SIZE, check_layout, mobile_min_width

DEFAULT_REGION_ID = "default"
MODES = ("grid", "columns")


# ── 结构判断 ─────────────────────────────────────────────────────────────────


def is_regional(raw: Any) -> bool:
    """一个断点的值是不是区域数组。"""
    if not isinstance(raw, list) or not raw:
        return False
    return all(isinstance(r, dict) and "mode" in r for r in raw)


def normalize(layout: Dict[str, Any]) -> Dict[str, Any]:
    """把任意布局统一成区域结构。"""
    out: Dict[str, Any] = {"revision": layout.get("revision", 0)}
    for bp in ("desktop", "mobile"):
        raw = layout.get(bp)
        if is_regional(raw):
            out[bp] = [dict(r) for r in raw]
        elif isinstance(raw, list):
            out[bp] = [
                {
                    "id": DEFAULT_REGION_ID,
                    "mode": "grid",
                    "items": [dict(b) for b in raw if isinstance(b, dict)],
                }
            ] if raw else []
        else:
            out[bp] = []
    for key, value in layout.items():
        if key not in out:
            out[key] = value
    return out


def flatten(layout: Dict[str, Any]) -> Dict[str, Any]:
    """如果布局只有一个 default grid 区域，写回成旧的平结构。

    这样没用到区域的页面，文件内容保持原样。
    """
    out: Dict[str, Any] = {"revision": layout.get("revision", 0)}
    for bp in ("desktop", "mobile"):
        regions = layout.get(bp) or []
        if (
            len(regions) == 1
            and regions[0].get("mode") == "grid"
            and regions[0].get("id") == DEFAULT_REGION_ID
            and set(regions[0]) <= {"id", "mode", "items"}
        ):
            out[bp] = regions[0].get("items") or []
        else:
            out[bp] = regions
    for key, value in layout.items():
        if key not in out:
            out[key] = value
    return out


# ── 摊平 ─────────────────────────────────────────────────────────────────────


def all_boxes(regions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """取出所有盒子，不管它在哪种区域里。"""
    out: List[Dict[str, Any]] = []
    for region in regions:
        if region.get("mode") == "columns":
            for col in region.get("columns") or []:
                for item in col.get("items") or []:
                    if isinstance(item, dict):
                        out.append(item)
        else:
            for item in region.get("items") or []:
                if isinstance(item, dict):
                    out.append(item)
    return out


def box_ids(regions: List[Dict[str, Any]]) -> List[str]:
    return [str(b["id"]) for b in all_boxes(regions) if b.get("id")]


def find_region(regions: List[Dict[str, Any]], region_id: str) -> Optional[Dict[str, Any]]:
    for r in regions:
        if r.get("id") == region_id:
            return r
    return None


# ── 校验 ─────────────────────────────────────────────────────────────────────


def check_regions(
    components: List[Dict[str, Any]],
    regions: List[Dict[str, Any]],
    breakpoint: str = "desktop",
) -> List[Dict[str, Any]]:
    """校验一个断点的区域结构。

    grid 区域交给 layout.check_layout 做二维检查；columns 区域只查列宽、重复、
    尺寸上下限和高度合法性——流式排列不需要碰撞计算。
    """
    errors: List[Dict[str, Any]] = []
    sizes = {c.get("id"): (c.get("minSize"), c.get("maxSize")) for c in components}
    declared = {c.get("id") for c in components if c.get("id")}
    by_id = {c.get("id"): c for c in components}
    seen_ids: Dict[str, str] = {}
    seen_regions: set = set()

    if not isinstance(regions, list):
        return [{
            "rule": "bad-breakpoint",
            "message": "%r must be a list of regions, got %s"
                       % (breakpoint, type(regions).__name__),
            "fix": "use [{\"id\": ..., \"mode\": \"grid\"|\"columns\", ...}]",
        }]

    for ri, region in enumerate(regions):
        where = "%s[%d]" % (breakpoint, ri)
        if not isinstance(region, dict):
            errors.append({"rule": "bad-region", "message": "%s must be an object" % where})
            continue

        rid = region.get("id")
        if not rid:
            errors.append({
                "rule": "missing-region-id",
                "message": "%s has no id" % where,
                "fix": "give each region an id, e.g. \"summary\"",
            })
        elif rid in seen_regions:
            errors.append({
                "rule": "duplicate-region-id",
                "message": "%s repeats region id %r" % (where, rid),
            })
        else:
            seen_regions.add(rid)

        mode = region.get("mode")
        if mode not in MODES:
            errors.append({
                "rule": "unknown-mode",
                "message": "%s has mode %r; expected one of %s" % (where, mode, list(MODES)),
                "fix": "use \"grid\" for fixed coordinates or \"columns\" for flowed columns",
            })
            continue

        if mode == "grid":
            boxes = region.get("items")
            if not isinstance(boxes, list):
                errors.append({
                    "rule": "bad-items",
                    "message": "%s.items must be a list" % where,
                })
                continue
            # 二维检查复用现有实现
            for problem in check_layout(
                components, boxes, breakpoint,
                enforce_width=(breakpoint == "desktop"),
            ):
                problem = dict(problem)
                problem["region"] = rid
                errors.append(problem)
            for b in boxes:
                if isinstance(b, dict) and b.get("id"):
                    _note_seen(seen_ids, str(b["id"]), rid, where, errors)
            continue

        # ── columns ──
        cols = region.get("columns")
        if not isinstance(cols, list) or not cols:
            errors.append({
                "rule": "bad-columns",
                "message": "%s.columns must be a non-empty list" % where,
                "fix": "use [{\"width\": 7, \"items\": [...]}]",
            })
            continue

        if breakpoint == "mobile" and (
            len(cols) > 2 or any(type(c.get("width")) is not int or c.get("width", 0) < 6 for c in cols if isinstance(c, dict))
        ):
            errors.append({
                "rule": "mobile-columns",
                "message": "%s 窄屏分列区域仅支持单列（12）或等宽双列（6, 6）" % where,
                "fix": "use [{\"width\": 12, ...}] or [{\"width\": 6, ...}, {\"width\": 6, ...}]",
            })

        total = 0
        valid_widths = True
        for ci, col in enumerate(cols):
            cwhere = "%s.columns[%d]" % (where, ci)
            if not isinstance(col, dict):
                errors.append({"rule": "bad-column", "message": "%s must be an object" % cwhere})
                valid_widths = False
                continue

            width = col.get("width")
            if type(width) is not int or width <= 0:
                valid_widths = False
                errors.append({
                    "rule": "column-width-positive",
                    "message": "%s.width must be a positive integer, got %r" % (cwhere, width),
                    "fix": "columns share the 12-column grid; use 1–12",
                })
            else:
                total += width

            items = col.get("items")
            if not isinstance(items, list):
                errors.append({
                    "rule": "bad-column-items",
                    "message": "%s.items must be a list" % cwhere,
                })
                continue

            for ii, item in enumerate(items):
                iwhere = "%s.items[%d]" % (cwhere, ii)
                if not isinstance(item, dict):
                    errors.append({"rule": "bad-box", "message": "%s must be an object" % iwhere})
                    continue

                if "hidden" in item and type(item["hidden"]) is not bool:
                    errors.append({"rule": "bad-hidden", "message": "%s.hidden must be a boolean" % iwhere})

                if "align" in item and item["align"] is not None and item["align"] not in ("start", "center", "end"):
                    errors.append({"rule": "bad-align", "message": "%s.align must be start, center or end" % iwhere})

                cid = item.get("id")
                if not cid:
                    errors.append({
                        "rule": "missing-id",
                        "message": "%s has no id" % iwhere,
                    })
                    continue
                if cid not in declared:
                    errors.append({
                        "rule": "unknown-component",
                        "message": "%s refers to %r which is not in page.json components"
                                   % (iwhere, cid),
                        "fix": "declare it under components, or remove this item",
                    })
                _note_seen(seen_ids, str(cid), rid, iwhere, errors)

                comp = by_id.get(cid, {})
                minimum, maximum = sizes.get(cid, (None, None))

                item_w = item.get("w")
                effective_w = width
                if "w" in item and item_w is not None:
                    if type(item_w) is not int or item_w < 1 or (type(width) is int and item_w > width):
                        errors.append({
                            "rule": "invalid-width",
                            "message": "%s.w 必须是 1–%s 之间的整数" % (iwhere, width if type(width) is int else COLUMNS),
                        })
                    else:
                        effective_w = item_w

                if type(effective_w) is int:
                    if breakpoint == 'desktop':
                        if minimum and effective_w < minimum[0] or maximum and effective_w > maximum[0]:
                            errors.append({'rule': 'column-component-width', 'message': '%s 宽度 %s 不符合组件宽度约束' % (iwhere, effective_w)})
                    else:
                        min_mob = mobile_min_width(minimum[0]) if minimum else 6
                        if effective_w < min_mob:
                            errors.append({'rule': 'column-component-width', 'message': '%s 窄屏宽度 %s 低于最小要求 %s' % (iwhere, effective_w, min_mob)})

                limit = item.get('maxH')
                if limit is not None:
                    if type(limit) is not int or limit < 1:
                        errors.append({'rule': 'invalid-auto-limit', 'message': '%s.maxH 必须是正整数或 null' % iwhere})
                    else:
                        _check_auto_limit(iwhere, limit, comp, minimum, errors)
                h = item.get("h")
                if h == "auto":
                    if 'auto' not in comp.get('heightModes', ['fixed', 'auto']):
                        errors.append({'rule': 'unsupported-height-mode', 'message': '%s 不支持自然高度' % cid})
                elif type(h) is not int or h <= 0:
                    errors.append({
                        "rule": "invalid-height",
                        "message": "%s.h must be a positive integer or \"auto\", got %r"
                                   % (iwhere, h),
                        "fix": "use a number of grid rows, or \"auto\" to follow content",
                    })
                else:
                    _check_height(iwhere, h, sizes.get(cid), errors)

        if valid_widths and total != COLUMNS:
            errors.append({
                "rule": "column-width-sum",
                "message": "%s column widths total %d, expected %d" % (where, total, COLUMNS),
                "fix": "adjust widths so they add up to %d" % COLUMNS,
            })

    return errors


def _note_seen(
    seen: Dict[str, str],
    comp_id: str,
    region_id: Any,
    where: str,
    errors: List[Dict[str, Any]],
) -> None:
    if comp_id in seen:
        errors.append({
            "rule": "duplicate-component",
            "message": "%s repeats component %r (already in region %r)"
                       % (where, comp_id, seen[comp_id]),
            "fix": "a component belongs to exactly one region",
        })
        return
    seen[comp_id] = str(region_id)


def _check_height(where: str, h: int, size: Optional[Tuple[Any, Any]],
                  errors: List[Dict[str, Any]]) -> None:
    if not size:
        return
    min_size, max_size = size
    if isinstance(min_size, list) and len(min_size) == 2 and h < min_size[1]:
        errors.append({
            "rule": "below-min-size",
            "message": "%s.h = %d is below the component minimum height %d"
                       % (where, h, min_size[1]),
            "fix": "raise h to at least %d" % min_size[1],
        })
    if isinstance(max_size, list) and len(max_size) == 2 and max_size[1] is not None and h > max_size[1]:
        errors.append({
            "rule": "above-max-size",
            "message": "%s.h = %d is above the component maximum height %d"
                       % (where, h, max_size[1]),
            "fix": "lower h to at most %d" % max_size[1],
        })


def _check_auto_limit(
    where: str,
    limit: int,
    comp: Dict[str, Any],
    min_size: Any,
    errors: List[Dict[str, Any]],
) -> None:
    """Validate optional auto-height cap separately from fixed maxSize[1]."""
    min_h = int(min_size[1]) if isinstance(min_size, (list, tuple)) and len(min_size) == 2 else 1
    if limit < min_h:
        errors.append({
            "rule": "below-min-size",
            "message": "%s.maxH = %d is below the component minimum height %d" % (where, limit, min_h),
            "fix": "raise maxH to at least %d" % min_h,
        })
    auto_max = comp.get("autoMaxHeight")
    if isinstance(auto_max, int) and limit > auto_max:
        errors.append({
            "rule": "above-max-size",
            "message": "%s.maxH = %d exceeds autoMaxHeight %d" % (where, limit, auto_max),
            "fix": "lower maxH to at most %d" % auto_max,
        })


def derive_mobile_regions(desktop_regions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deterministically generate a readable single-column mobile layout from desktop."""
    out: List[Dict[str, Any]] = []
    for region in desktop_regions or []:
        if not isinstance(region, dict):
            continue
        rid = str(region.get("id") or DEFAULT_REGION_ID)
        mode = region.get("mode")
        if mode == "grid":
            items = sorted(
                (dict(b) for b in (region.get("items") or []) if isinstance(b, dict)),
                key=lambda b: (int(b.get("y", 0)), int(b.get("x", 0))),
            )
            y = 0
            mobile_items: List[Dict[str, Any]] = []
            for box in items:
                h = int(box.get("h") or DEFAULT_SIZE[1])
                entry: Dict[str, Any] = {"id": box["id"], "x": 0, "y": y, "w": COLUMNS, "h": h}
                if box.get("hidden"):
                    entry["hidden"] = True
                else:
                    y += h
                mobile_items.append(entry)
            out.append({"id": rid, "mode": "grid", "items": mobile_items})
        elif mode == "columns":
            collected: List[Dict[str, Any]] = []
            for col in region.get("columns") or []:
                if not isinstance(col, dict):
                    continue
                for item in col.get("items") or []:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    entry = {"id": item["id"], "h": item.get("h", "auto")}
                    if "maxH" in item and item["maxH"] is not None:
                        entry["maxH"] = item["maxH"]
                    if item.get("hidden"):
                        entry["hidden"] = True
                    collected.append(entry)
            new_region: Dict[str, Any] = {
                "id": rid,
                "mode": "columns",
                "columns": [{"width": COLUMNS, "items": collected}],
            }
            if region.get("placement") == "header":
                new_region["placement"] = "header"
            out.append(new_region)
    return out


# ── 编辑辅助 ─────────────────────────────────────────────────────────────────


def add_to_first_region(
    regions: List[Dict[str, Any]],
    comp_id: str,
    size: Optional[List[int]] = None,
) -> List[Dict[str, Any]]:
    """把组件放到第一个区域末尾。没有区域就建一个 grid 区域。"""
    w, h = (size or list(DEFAULT_SIZE))
    regions = [dict(r) for r in regions]

    if not regions:
        regions = [{
            "id": DEFAULT_REGION_ID,
            "mode": "grid",
            "items": [{"id": comp_id, "x": 0, "y": 0, "w": w, "h": h}],
        }]
        return regions

    target = regions[0]
    if target.get("mode") == "columns":
        cols = target.get("columns") or []
        if not cols:
            target["columns"] = [{"width": COLUMNS, "items": [{"id": comp_id, "h": h}]}]
        else:
            cols[0].setdefault("items", []).append({"id": comp_id, "h": h})
        return regions

    items = target.setdefault("items", [])
    bottom = max(
        (b.get("y", 0) + b.get("h", 0) for b in items if isinstance(b, dict)),
        default=0,
    )
    items.append({"id": comp_id, "x": 0, "y": bottom, "w": w, "h": h})
    return regions


def remove_from_regions(
    regions: List[Dict[str, Any]], comp_id: str
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for region in regions:
        region = dict(region)
        if region.get("mode") == "columns":
            cols = []
            for col in region.get("columns") or []:
                col = dict(col)
                col["items"] = [
                    it for it in (col.get("items") or [])
                    if not (isinstance(it, dict) and it.get("id") == comp_id)
                ]
                cols.append(col)
            region["columns"] = cols
        else:
            region["items"] = [
                b for b in (region.get("items") or [])
                if not (isinstance(b, dict) and b.get("id") == comp_id)
            ]
        out.append(region)
    return out


def format_problems(problems: List[Dict[str, Any]]) -> str:
    if not problems:
        return ""
    return "; ".join(
        "[%s] %s" % (p.get("rule", "?"), p.get("message", "")) for p in problems
    )
