"""Grid layout validation and auto-placement.

A layout is a list of boxes on a fixed 12-column grid. Agents write layouts by
hand, so every rule that can be violated has to be caught at write time with an
error that says exactly what to change — a page that renders two cards on top of
each other is worse than a rejected write.

Rules enforced:

    1. every box refers to a component declared in page.json
    2. no duplicate ids
    3. x, y >= 0 and x + w <= COLUMNS
    4. w, h within the component's min/max
    5. no two boxes overlap

`auto_place()` builds a valid layout from scratch, so an agent that just wants a
sensible starting point never has to compute coordinates by hand.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

COLUMNS = 12
DEFAULT_SIZE = (4, 2)  # w, h used when a component declares nothing


def mobile_min_width(min_w: int) -> int:
    """Narrow breakpoint minimum width: compact cards allow 2-up (6 cols); wider cards take full 12."""
    return 6 if min_w <= 4 else COLUMNS


class LayoutError(Exception):
    """One or more rules were violated. Message is meant for an agent to read."""

    def __init__(self, errors: List[Dict[str, Any]]):
        self.errors = errors
        super().__init__(format_errors(errors))


def format_errors(errors: List[Dict[str, Any]]) -> str:
    lines = ["layout rejected (%d problem%s):" % (len(errors), "" if len(errors) == 1 else "s")]
    for e in errors:
        lines.append("  - [%s] %s" % (e["rule"], e["message"]))
        if e.get("fix"):
            lines.append("    fix: %s" % e["fix"])
    return "\n".join(lines)


def _box(item: Dict[str, Any]) -> Optional[Tuple[int, int, int, int]]:
    if not isinstance(item, dict) or any(type(item.get(k)) is not int for k in ('x', 'y', 'w', 'h')):
        return None
    try:
        return (
            int(item.get("x", 0)),
            int(item.get("y", 0)),
            int(item.get("w", 0)),
            int(item.get("h", 0)),
        )
    except (TypeError, ValueError):
        return None


def overlaps(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


def check_layout(
    components: List[Dict[str, Any]],
    boxes: List[Dict[str, Any]],
    breakpoint: str = "desktop",
    columns: int = COLUMNS,
    enforce_width: bool = True,
) -> List[Dict[str, Any]]:
    """Return a list of problems. Empty list means the layout is valid."""
    errors: List[Dict[str, Any]] = []

    declared = {c.get("id") for c in components if c.get("id")}
    seen: Dict[str, Tuple[int, int, int, int]] = {}
    hidden = set()

    for idx, item in enumerate(boxes):
        if not isinstance(item, dict):
            errors.append({'rule': 'bad-box', 'message': '%s[%d] must be an object' % (breakpoint, idx)})
            continue
        bid = item.get("id")
        where = "%s[%d]" % (breakpoint, idx)
        if 'hidden' in item and type(item['hidden']) is not bool:
            errors.append({'rule': 'bad-hidden', 'message': '%s hidden must be a boolean' % where})
        if item.get('hidden') is True:
            hidden.add(bid)

        if not bid:
            errors.append({
                "rule": "missing-id",
                "message": "%s has no id" % where,
                "fix": "give the box the id of a component declared in page.json",
            })
            continue

        if bid in seen:
            errors.append({
                "rule": "duplicate-id",
                "message": "%s repeats id %r" % (where, bid),
                "fix": "one box per component; remove the duplicate",
            })
            continue

        if bid not in declared:
            errors.append({
                "rule": "unknown-component",
                "message": "%s refers to %r which is not in page.json components" % (where, bid),
                "fix": "declare it under components, or remove this box",
            })
            continue

        parsed = _box(item)
        if parsed is None:
            errors.append({
                "rule": "bad-coordinates",
                "message": "%s has non-integer x/y/w/h" % where,
                "fix": "use integers, e.g. {\"x\": 0, \"y\": 0, \"w\": 4, \"h\": 2}",
            })
            continue

        x, y, w, h = parsed

        if w < 1 or h < 1:
            errors.append({
                "rule": "size-too-small",
                "message": "%s has w=%d h=%d, both must be >= 1" % (where, w, h),
                "fix": "a box needs at least one cell",
            })
            continue

        if x < 0 or y < 0:
            errors.append({
                "rule": "negative-position",
                "message": "%s starts at x=%d y=%d" % (where, x, y),
                "fix": "x and y are grid coordinates starting at 0",
            })

        if x + w > columns:
            errors.append({
                "rule": "out-of-bounds",
                "message": "%s spans columns %d..%d but the grid has %d"
                           % (where, x, x + w - 1, columns),
                "fix": "set x <= %d or shrink w; the last valid x for w=%d is %d"
                       % (columns - w, w, columns - w),
            })

        seen[bid] = (x, y, w, h)

    # 尺寸约束
    size_limits = {
        c.get("id"): c for c in components if c.get("id")
    }
    for bid, (x, y, w, h) in seen.items():
        comp = size_limits.get(bid) or {}
        min_size = comp.get("minSize")
        max_size = comp.get("maxSize")

        # Width limits describe the desktop grid. On a narrow breakpoint compact
        # cards (minSize[0] <= 4) may share a row at w >= 6 while wider cards
        # require full 12-column width.
        if isinstance(min_size, (list, tuple)) and len(min_size) == 2:
            mw, mh = int(min_size[0]), int(min_size[1])
            effective_mw = mw if enforce_width else mobile_min_width(mw)
            bad_w = w < effective_mw
            bad_h = h < mh
            if bad_w or bad_h:
                errors.append({
                    "rule": "below-min-size",
                    "message": "component %r needs at least %dx%d cells, got %dx%d"
                               % (bid, effective_mw, mh, w, h),
                    "fix": "set " + ("w >= %d " % effective_mw if bad_w else "")
                           + ("h >= %d" % mh if bad_h else ""),
                })

        if isinstance(max_size, (list, tuple)) and len(max_size) == 2:
            xw, xh = int(max_size[0]), max_size[1]
            bad_w = enforce_width and w > xw
            bad_h = xh is not None and h > xh
            if bad_w or bad_h:
                errors.append({
                    "rule": "above-max-size",
                    "message": "component %r allows at most %dx%s cells, got %dx%d"
                               % (bid, xw, xh, w, h),
                    "fix": "set " + ("w <= %d " % xw if bad_w else "")
                           + ("h <= %d" % xh if bad_h else ""),
                })

    # 重叠
    placed = sorted(((bid, box) for bid, box in seen.items() if bid not in hidden), key=lambda kv: (kv[1][1], kv[1][0]))
    reported = set()
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            a_id, a_box = placed[i]
            b_id, b_box = placed[j]
            if overlaps(a_box, b_box):
                key = tuple(sorted((a_id, b_id)))
                if key in reported:
                    continue
                reported.add(key)
                errors.append({
                    "rule": "overlap",
                    "message": "%r at (%d,%d) %dx%d overlaps %r at (%d,%d) %dx%d"
                               % ((a_id,) + a_box + (b_id,) + b_box),
                    "fix": "move %r below: set its y to %d"
                           % (b_id, a_box[1] + a_box[3]),
                })

    return errors


def auto_place(
    components: List[Dict[str, Any]],
    columns: int = COLUMNS,
) -> List[Dict[str, Any]]:
    """Place every component on a fresh grid without overlaps.

    Simple shelf packing: fill a row left to right, wrap when the next box does
    not fit. Good enough for a first layout — the user will drag things around
    anyway.
    """
    boxes: List[Dict[str, Any]] = []
    x = 0
    y = 0
    row_height = 0

    for comp in components:
        cid = comp.get("id")
        if not cid:
            continue

        size = comp.get("defaultSize")
        if isinstance(size, (list, tuple)) and len(size) == 2:
            w, h = int(size[0]), int(size[1])
        else:
            w, h = DEFAULT_SIZE

        w = max(1, min(w, columns))
        h = max(1, h)

        if x + w > columns:
            x = 0
            y += row_height
            row_height = 0

        boxes.append({"id": cid, "x": x, "y": y, "w": w, "h": h})
        x += w
        row_height = max(row_height, h)

    return boxes



def stack_layout(
    components: List[Dict[str, Any]],
    columns: int = COLUMNS,
) -> List[Dict[str, Any]]:
    """One component per row, full width. Used for the mobile breakpoint.

    Narrow screens stack instead of packing — a 3-wide metric next to a 9-wide
    chart is unreadable at 375px. Height keeps the component's default so tall
    content is not clipped.
    """
    boxes: List[Dict[str, Any]] = []
    y = 0

    for comp in components:
        cid = comp.get("id")
        if not cid:
            continue

        size = comp.get("defaultSize")
        h = int(size[1]) if isinstance(size, (list, tuple)) and len(size) == 2 else DEFAULT_SIZE[1]
        h = max(1, h)

        boxes.append({"id": cid, "x": 0, "y": y, "w": columns, "h": h})
        y += h

    return boxes

def validate_or_raise(
    components: List[Dict[str, Any]],
    layout: Dict[str, Any],
    columns: int = COLUMNS,
) -> None:
    """Validate every breakpoint. Raises LayoutError listing all problems."""
    all_errors: List[Dict[str, Any]] = []
    found_any = False

    for breakpoint, boxes in (layout or {}).items():
        if breakpoint in ("revision", "version"):
            continue
        if not isinstance(boxes, list):
            all_errors.append({
                "rule": "bad-breakpoint",
                "message": "%r must be a list of boxes, got %s"
                           % (breakpoint, type(boxes).__name__),
                "fix": "use {\"desktop\": [...], \"mobile\": [...]}",
            })
            continue
        found_any = True
        all_errors.extend(
            check_layout(
                components, boxes, breakpoint, columns,
                enforce_width=(breakpoint == "desktop"),
            )
        )

    if not found_any:
        all_errors.append({
            "rule": "empty-layout",
            "message": "layout has no breakpoints",
            "fix": "add at least a \"desktop\" list",
        })

    if all_errors:
        raise LayoutError(all_errors)
