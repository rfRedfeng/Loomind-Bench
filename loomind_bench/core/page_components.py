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

from . import page_bindings, page_txn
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
    binding: Optional[Dict[str, str]] = None,
    region: Optional[str] = None,
) -> Dict[str, Any]:
    """加一个组件实例，同时给出它在布局里的位置。

    没有绑定是正常的：新组件还没有数据可显示，猜一条路径只会让标签下面的
    数字变成错的。它保持空白，直到有人把它指向数据。

    三份配置在同一个事务里改完——只写 page.json 会让组件没有位置，只写
    layout.json 会让位置指向不存在的组件。
    """
    import loomind_bench.core.regions as region_layout

    result_holder: Dict[str, Any] = {}

    def mutate(state: Dict[str, Optional[Dict[str, Any]]]):
        page = state.get("page.json")
        if page is None:
            # 内置页面第一次被编辑：从包里拿一份作为起点。
            builtin = _builtin_path(page_id)
            if builtin is None:
                raise page_txn.TxnError("not_found", "页面 %r 不存在" % page_id)
            page = _read_json(builtin)
        page = json.loads(json.dumps(page))

        components = page.setdefault("components", [])
        cid = _next_id(components, type_name)
        inst: Dict[str, Any] = {"id": cid, "type": type_name}
        if props:
            inst["props"] = props
        w, h = (4, 3)
        if size and len(size) == 2:
            w, h = int(size[0]), int(size[1])
            inst["defaultSize"] = [w, h]
        components.append(inst)

        bindings = dict(state.get("binding.json") or {})
        if not bindings:
            # 内置页面的绑定在包里。一份都不带过来，页面会整体失去数据。
            builtin = _builtin_path(page_id)
            src = builtin.parent / page_bindings.BINDING_FILE if builtin else None
            if src and src.exists():
                bindings = dict(page_bindings.load_binding(src))
        if binding:
            bindings[cid] = dict(binding)

        layout = state.get("layout.json")
        if layout is None:
            builtin = _builtin_path(page_id)
            src = builtin.parent / "layout.json" if builtin else None
            layout = _read_json(src) if src and src.exists() else {}
        layout = json.loads(json.dumps(layout))
        layout.setdefault("revision", "1")

        for bp in ("desktop", "mobile"):
            regions = region_layout.normalize({bp: layout.get(bp)})[bp]
            if region:
                target = region_layout.find_region(regions, region)
                if target is None:
                    raise page_txn.TxnError("not_found", "页面没有区域 %r" % region)
            regions = region_layout.add_to_first_region(
                regions, cid, [12 if bp == "mobile" else min(12, max(1, w)), max(1, h)]
            )
            layout[bp] = regions

        result_holder.update({
            "id": cid,
            "type": type_name,
            "components": len(components),
        })
        return {"page.json": page, "binding.json": (bindings or None), "layout.json": layout}

    def validate(state):
        page = state.get("page.json") or {}
        comps = page.get("components") or []
        ids = {c.get("id") for c in comps}
        if len(ids) != len(comps):
            raise page_txn.TxnError("invalid_config", "组件 id 重复")
        bindings = state.get("binding.json") or {}
        for key in bindings:
            if key not in ids:
                raise page_txn.TxnError(
                    "invalid_config", "binding 里的 %r 没有对应组件" % key
                )

    page_txn.mutate(pages_dir, page_id, mutate, validate)

    out = {"ok": True, "page": page_id, **result_holder}
    out["path"] = str(pages_dir / page_id / "page.json")
    return out


def remove_component(pages_dir: Path, page_id: str, component_id: str) -> Dict[str, Any]:
    """删掉一个实例，三份配置一起清。

    只删 page.json 会留下一个指向不存在组件的位置；只删 layout.json 会留下
    一个没有位置的组件。两者都会让页面进入不一致状态，所以走同一个事务。
    """
    import loomind_bench.core.regions as region_layout

    holder: Dict[str, Any] = {}

    def mutate(state: Dict[str, Optional[Dict[str, Any]]]):
        page = state.get("page.json")
        if page is None:
            builtin = _builtin_path(page_id)
            if builtin is None:
                raise page_txn.TxnError("not_found", "页面 %r 不存在" % page_id)
            page = _read_json(builtin)
        page = json.loads(json.dumps(page))

        components = page.get("components") or []
        kept = [c for c in components if c.get("id") != component_id]
        if len(kept) == len(components):
            raise page_txn.TxnError(
                "not_found", "页面里没有组件 %r" % component_id
            )
        page["components"] = kept

        bindings = dict(state.get("binding.json") or {})
        if not bindings:
            builtin = _builtin_path(page_id)
            src = builtin.parent / page_bindings.BINDING_FILE if builtin else None
            if src and src.exists():
                bindings = dict(page_bindings.load_binding(src))
        bindings.pop(component_id, None)

        layout = state.get("layout.json")
        if layout is None:
            builtin = _builtin_path(page_id)
            src = builtin.parent / "layout.json" if builtin else None
            layout = _read_json(src) if src and src.exists() else {}
        layout = json.loads(json.dumps(layout))
        layout.setdefault("revision", "1")
        for bp in ("desktop", "mobile"):
            regions = region_layout.normalize({bp: layout.get(bp)})[bp]
            layout[bp] = region_layout.remove_from_regions(regions, component_id)

        holder["components"] = len(kept)
        return {
            "page.json": page,
            "binding.json": (bindings or None),
            "layout.json": layout,
        }

    def validate(state):
        page = state.get("page.json") or {}
        ids = {c.get("id") for c in (page.get("components") or [])}
        for key in (state.get("binding.json") or {}):
            if key not in ids:
                raise page_txn.TxnError(
                    "invalid_config", "binding 里的 %r 没有对应组件" % key
                )

    page_txn.mutate(pages_dir, page_id, mutate, validate)
    return {
        "ok": True,
        "page": page_id,
        "id": component_id,
        "components": holder.get("components", 0),
    }
