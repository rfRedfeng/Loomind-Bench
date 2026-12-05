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

from .layout import COLUMNS, DEFAULT_SIZE, check_layout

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

        total = 0
        for ci, col in enumerate(cols):
            cwhere = "%s.columns[%d]" % (where, ci)
            if not isinstance(col, dict):
                errors.append({"rule": "bad-column", "message": "%s must be an object" % cwhere})
                continue

            width = col.get("width")
            if type(width) is not int or width <= 0:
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

                h = item.get("h")
                if h == "auto":
                    pass
                elif type(h) is not int or h <= 0:
                    errors.append({
                        "rule": "invalid-height",
                        "message": "%s.h must be a positive integer or \"auto\", got %r"
                                   % (iwhere, h),
                        "fix": "use a number of grid rows, or \"auto\" to follow content",
                    })
                else:
                    _check_height(iwhere, h, sizes.get(cid), errors)

        if total > COLUMNS:
            errors.append({
                "rule": "column-width-sum",
                "message": "%s column widths total %d, more than %d" % (where, total, COLUMNS),
                "fix": "reduce widths so they add up to %d or less" % COLUMNS,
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
    if isinstance(max_size, list) and len(max_size) == 2 and h > max_size[1]:
        errors.append({
            "rule": "above-max-size",
            "message": "%s.h = %d is above the component maximum height %d"
                       % (where, h, max_size[1]),
            "fix": "lower h to at most %d" % max_size[1],
        })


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
