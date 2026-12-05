"""Write access to a page's component list.

`page.json` lives in the package for built-in pages and in `instance/` for
anything the user changed. Adding or removing a component must not touch the
package, so the first edit copies the built-in definition into `instance/` and
all later edits operate on that copy.

The copy is the whole definition, not a diff. A merge would have to guess what
"the user deleted this" means, and guessing wrong is worse than a slightly
larger file.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from loomind_bench.core import page_files
from loomind_bench.core.page_runtime import BUILTIN_DIR


class ComponentError(Exception):
    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = message
        super().__init__(message)

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "reason": self.reason, "message": self.message}


def _builtin_path(page_id: str) -> Optional[Path]:
    p = BUILTIN_DIR / page_id / "page.json"
    return p if p.exists() else None


def _instance_path(pages_dir: Path, page_id: str) -> Path:
    return Path(pages_dir) / page_id / "page.json"


def _read_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_writable(pages_dir: Path, page_id: str) -> tuple[Path, Dict[str, Any]]:
    """Return the file to edit and its contents.

    Prefers the instance copy; seeds it from the package the first time.
    """
    inst = _instance_path(pages_dir, page_id)
    if inst.exists():
        return inst, _read_json(inst)

    builtin = _builtin_path(page_id)
    if builtin is None:
        raise ComponentError("not_found", "页面 %r 不存在" % page_id)

    data = _read_json(builtin)
    inst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(builtin, inst)

    # The layout has to come along, otherwise the first edit replaces the whole
    # arrangement with only the new component.
    builtin_layout = builtin.parent / "layout.json"
    inst_layout = inst.parent / "layout.json"
    if builtin_layout.exists() and not inst_layout.exists():
        shutil.copy2(builtin_layout, inst_layout)

    return inst, data


def _next_id(components: List[Dict[str, Any]], type_name: str) -> str:
    """Stable, readable instance id: metric-1, data-table-2, …
    """
    base = "".join(
        ("-" + ch.lower()) if ch.isupper() else ch for ch in type_name
    ).lstrip("-") or "component"
    existing = {c.get("id") for c in components}
    n = 1
    while "%s-%d" % (base, n) in existing:
        n += 1
    return "%s-%d" % (base, n)


def add_component(
    pages_dir: Path,
    page_id: str,
    type_name: str,
    props: Optional[Dict[str, Any]] = None,
    size: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Append a component instance with no data binding.

    No `bind` is set on purpose: a new component has nothing to show yet, and
    guessing a path would render the wrong number under the right label. It
    stays blank until someone points it at data.
    """
    path, data = load_writable(pages_dir, page_id)
    components = data.setdefault("components", [])

    cid = _next_id(components, type_name)
    inst: Dict[str, Any] = {"id": cid, "type": type_name}
    if props:
        inst["props"] = props
    w, h = (4, 3)
    if size and len(size) == 2:
        w, h = int(size[0]), int(size[1])
        inst["defaultSize"] = [w, h]
    components.append(inst)

    _write_json(path, data)

    # A component with no box in the layout has nowhere to render, so the user
    # would add one and see nothing happen. Append it below everything else on
    # both breakpoints — full width on mobile, its default span on desktop.
    layout_path = path.parent / "layout.json"
    if layout_path.exists():
        layout: Dict[str, Any] = _read_json(layout_path)
    else:
        builtin = _builtin_path(page_id)
        src = builtin.parent / "layout.json" if builtin else None
        layout = _read_json(src) if src and src.exists() else {}
    for bp in ("desktop", "mobile"):
        boxes = layout.get(bp)
        if not isinstance(boxes, list):
            boxes = []
            layout[bp] = boxes
        bottom = max((int(b.get("y", 0)) + int(b.get("h", 0)) for b in boxes), default=0)
        boxes.append({
            "id": cid,
            "x": 0,
            "y": bottom,
            "w": 12 if bp == "mobile" else min(12, max(1, w)),
            "h": max(1, h),
        })
    layout.setdefault("revision", "1")
    _write_json(layout_path, layout)

    return {"ok": True, "page": page_id, "id": cid, "type": type_name,
            "components": len(components), "path": str(path)}


def remove_component(pages_dir: Path, page_id: str, component_id: str) -> Dict[str, Any]:
    """Delete an instance from the definition and from every layout breakpoint."""
    path, data = load_writable(pages_dir, page_id)
    components = data.get("components") or []

    kept = [c for c in components if c.get("id") != component_id]
    if len(kept) == len(components):
        raise ComponentError("not_found", "页面里没有组件 %r" % component_id)

    data["components"] = kept
    _write_json(path, data)

    # Layout lives beside page.json; drop the boxes so nothing dangles.
    layout_path = path.parent / "layout.json"
    if layout_path.exists():
        layout = _read_json(layout_path)
        for bp in ("desktop", "mobile"):
            if isinstance(layout.get(bp), list):
                layout[bp] = [b for b in layout[bp] if b.get("id") != component_id]
        _write_json(layout_path, layout)

    return {"ok": True, "page": page_id, "id": component_id, "components": len(kept)}
