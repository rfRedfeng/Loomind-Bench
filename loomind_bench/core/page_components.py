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

import re

from . import page_bindings, page_txn

ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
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
    base = base[:30]
    existing = {c.get("id") for c in components}
    n = 1
    while "%s-%d" % (base, n) in existing:
        n += 1
    return "%s-%d" % (base, n)


def _reject_app_managed(pages_dir: Path, page_id: str) -> None:
    if isinstance(page_id, str) and ID_RE.fullmatch(page_id) and (Path(pages_dir) / page_id / "app.json").exists():
        raise ComponentError("app_managed", "该页面由 app.json 管理，请通过 Builder 预览并发布修改")


def add_component(
    pages_dir: Path,
    page_id: str,
    type_name: str,
    props: Optional[Dict[str, Any]] = None,
    size: Optional[List[int]] = None,
    binding: Optional[Dict[str, str]] = None,
    region: Optional[str] = None,
    component_id: Optional[str] = None,
    note: Optional[str] = None,
    expected_revision: Optional[str] = None,
) -> Dict[str, Any]:
    """加一个组件实例，同时给出它在布局里的位置。

    没有绑定是正常的：新组件还没有数据可显示，猜一条路径只会让标签下面的
    数字变成错的。它保持空白，直到有人把它指向数据。

    三份配置在同一个事务里改完——只写 page.json 会让组件没有位置，只写
    layout.json 会让位置指向不存在的组件。
    """
    import loomind_bench.core.regions as region_layout

    result_holder: Dict[str, Any] = {}
    _reject_app_managed(pages_dir, page_id)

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
        if component_id:
            if not ID_RE.fullmatch(component_id):
                raise page_txn.TxnError(
                    "invalid_id",
                    "组件 id 必须以字母开头，只含小写字母、数字、- 和 _",
                )
            if any(c.get("id") == component_id for c in components):
                raise page_txn.TxnError(
                    "duplicate_id", "页面里已经有组件 %r" % component_id
                )
            cid = component_id
        else:
            cid = _next_id(components, type_name)
        inst: Dict[str, Any] = {"id": cid, "type": type_name}
        if note:
            inst["note"] = note
        if props:
            inst["props"] = props
        from .component_registry import ComponentRegistry
        entry = ComponentRegistry(components_dir=pages_dir.parent / 'components').require(type_name)
        w, h = entry.get('defaultSize', [4, 3])
        if size and len(size) == 2:
            w, h = int(size[0]), int(size[1])
            inst["defaultSize"] = [w, h]
        components.append(inst)

        bindings = dict(state.get("binding.json") or {})
        if state.get("binding.json") is None:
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

        from .layout import mobile_min_width
        min_w = int((entry.get('minSize') or [1, 1])[0])
        max_w = int((entry.get('maxSize') or [12, None])[0] or 12)
        h_modes = entry.get('heightModes') or ['fixed', 'auto']
        use_auto = entry.get('defaultHeightMode') == 'auto' and not size and 'auto' in h_modes

        for bp in ("desktop", "mobile"):
            regions = region_layout.normalize({bp: layout.get(bp)})[bp]
            target = None
            if region:
                target = region_layout.find_region(regions, region)
                if target is None:
                    raise page_txn.TxnError("not_found", "页面没有区域 %r" % region)
            if use_auto:
                target = target if region else next((r for r in regions if r.get('mode') == 'columns' and r.get('placement') != 'header'), None)
                if target is None:
                    target = {'id': 'flow-' + cid, 'mode': 'columns', 'columns': [{'width': 12, 'items': []}]}
                    regions.append(target)
                if target.get('mode') != 'columns':
                    raise page_txn.TxnError('invalid_layout', '自然高度组件必须放入分列区域')
                req_min = min_w if bp == 'desktop' else mobile_min_width(min_w)
                col = next((c for c in target['columns'] if c.get('width', 0) >= req_min), None)
                if col is None:
                    target = {'id': 'flow-' + cid, 'mode': 'columns', 'columns': [{'width': 12, 'items': []}]}
                    regions.append(target)
                    col = target['columns'][0]
                col_item: Dict[str, Any] = {'id': cid, 'h': 'auto'}
                if bp == 'desktop' and col['width'] > max_w:
                    col_item['w'] = max_w
                col['items'].append(col_item)
            elif region and target is not None and target.get('mode') == 'columns':
                req_min = min_w if bp == 'desktop' else mobile_min_width(min_w)
                col = next((c for c in target['columns'] if c.get('width', 0) >= req_min), None)
                if col is None:
                    raise page_txn.TxnError('invalid_layout', '目标列宽不符合组件尺寸要求')
                col_item = {'id': cid, 'h': h}
                if bp == 'desktop' and col['width'] > max_w:
                    col_item['w'] = max_w
                col['items'].append(col_item)
            elif region and target is not None:
                region_layout.add_to_first_region([target], cid, [12 if bp == 'mobile' else w, h])
            else:
                regions = region_layout.add_to_first_region(regions, cid, [12 if bp == 'mobile' else w, h])
            layout[bp] = regions

        result_holder.update({
            "id": cid,
            "type": type_name,
            "components": len(components),
        })
        return {"page.json": page, "binding.json": bindings, "layout.json": layout}

    def validate(state):
        from .page_editor import validate_config, validate_protection
        comps = (state.get('page.json') or {}).get('components') or []
        bnds = state.get('binding.json') or {}
        validate_config(comps, bnds, state.get('layout.json') or {}, pages_dir.parent / 'components', complete=True)
        validate_protection(page_id, comps, bnds)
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

    page_txn.mutate(pages_dir, page_id, mutate, validate, expected_revision=expected_revision)

    out = {"ok": True, "page": page_id, **result_holder}
    out["path"] = str(pages_dir / page_id / "page.json")
    return out


def remove_component(pages_dir: Path, page_id: str, component_id: str, expected_revision: Optional[str] = None) -> Dict[str, Any]:
    """删掉一个实例，三份配置一起清。

    只删 page.json 会留下一个指向不存在组件的位置；只删 layout.json 会留下
    一个没有位置的组件。两者都会让页面进入不一致状态，所以走同一个事务。
    """
    import loomind_bench.core.regions as region_layout
    _reject_app_managed(pages_dir, page_id)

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
        if state.get("binding.json") is None:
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
            "binding.json": bindings,
            "layout.json": layout,
        }

    def validate(state):
        from .page_editor import validate_config, validate_protection
        comps = (state.get('page.json') or {}).get('components') or []
        bnds = state.get('binding.json') or {}
        validate_config(comps, bnds, state.get('layout.json') or {}, pages_dir.parent / 'components', complete=True)
        validate_protection(page_id, comps, bnds)
        page = state.get("page.json") or {}
        ids = {c.get("id") for c in (page.get("components") or [])}
        for key in (state.get("binding.json") or {}):
            if key not in ids:
                raise page_txn.TxnError(
                    "invalid_config", "binding 里的 %r 没有对应组件" % key
                )

    page_txn.mutate(pages_dir, page_id, mutate, validate, expected_revision=expected_revision)
    return {
        "ok": True,
        "page": page_id,
        "id": component_id,
        "components": holder.get("components", 0),
    }


def update_component(
    pages_dir: Path,
    page_id: str,
    component_id: str,
    props: Optional[Dict[str, Any]] = None,
    note: Optional[str] = None,
    binding: Optional[Dict[str, str]] = None,
    layout: Optional[Dict[str, Any]] = None,
    expected_revision: Optional[str] = None,
) -> Dict[str, Any]:
    """改一个组件的静态参数、绑定或位置。传了哪个改哪个。

    `binding` 传空字典表示清掉绑定（组件回到空白状态）；传 None 表示不动。

    `layout` 只改这个组件自己的位置，不重排别的组件：
        {"x": 0, "y": 4, "w": 6, "h": 3}   改 grid 区域里的坐标
        {"h": "auto"}                      改 columns 区域里的高度
    整页重排走 loomind_page_layout。
    """
    if not isinstance(expected_revision, str) or not expected_revision:
        raise page_txn.TxnError('revision_required', '修改组件必须提供读取的配置 revision')
    _reject_app_managed(pages_dir, page_id)

    import loomind_bench.core.regions as region_layout

    def apply_layout(layout_doc: Dict[str, Any], bp: str) -> None:
        if not layout or not isinstance(layout, dict):
            return
        regions = region_layout.normalize({bp: layout_doc.get(bp)})[bp]
        for region in regions:
            if region.get("mode") == "columns":
                for col in region.get("columns") or []:
                    for item in col.get("items") or []:
                        if item.get("id") != component_id:
                            continue
                        for key in ("h", "w", "align", "maxH", "hidden"):
                            if key in layout:
                                if layout[key] is None and key in ("w", "align", "maxH"):
                                    item.pop(key, None)
                                else:
                                    item[key] = layout[key]
            else:
                for box in region.get("items") or []:
                    if box.get("id") != component_id:
                        continue
                    for key in ("x", "y", "w", "h", "hidden"):
                        if key in layout:
                            box[key] = layout[key]
        layout_doc[bp] = regions

    def mutate(state: Dict[str, Optional[Dict[str, Any]]]):
        page = state.get("page.json")
        if page is None:
            builtin = _builtin_path(page_id)
            if builtin is None:
                raise page_txn.TxnError("not_found", "页面 %r 不存在" % page_id)
            page = _read_json(builtin)
        page = json.loads(json.dumps(page))

        target = next(
            (c for c in (page.get("components") or []) if c.get("id") == component_id),
            None,
        )
        if target is None:
            raise page_txn.TxnError("not_found", "页面里没有组件 %r" % component_id)

        if props is not None:
            target["props"] = props
        if note is not None:
            target["note"] = note

        bindings = dict(state.get("binding.json") or {})
        if state.get("binding.json") is None:
            builtin = _builtin_path(page_id)
            src = builtin.parent / page_bindings.BINDING_FILE if builtin else None
            if src and src.exists():
                bindings = dict(page_bindings.load_binding(src))
        if binding is not None:
            target.pop('bind', None)
            if binding:
                bindings[component_id] = dict(binding)
            else:
                bindings.pop(component_id, None)

        layout_doc = state.get("layout.json")
        if layout_doc is None:
            builtin = _builtin_path(page_id)
            src = builtin.parent / "layout.json" if builtin else None
            layout_doc = _read_json(src) if src and src.exists() else {}
        layout_doc = json.loads(json.dumps(layout_doc))
        layout_doc.setdefault("revision", "1")
        for bp in ("desktop", "mobile"):
            apply_layout(layout_doc, bp)

        return {
            "page.json": page,
            "binding.json": bindings,
            "layout.json": layout_doc,
        }

    def validate(state):
        from .page_editor import validate_config, validate_protection
        comps = (state.get('page.json') or {}).get('components') or []
        bnds = state.get('binding.json') or {}
        validate_config(comps, bnds, state.get('layout.json') or {}, pages_dir.parent / 'components', complete=True)
        validate_protection(page_id, comps, bnds)
        page = state.get("page.json") or {}
        ids = {c.get("id") for c in (page.get("components") or [])}
        comp_ids = {c.get("id"): c.get("type") for c in (page.get("components") or [])}
        for key, inputs in (state.get("binding.json") or {}).items():
            if key not in ids:
                raise page_txn.TxnError(
                    "invalid_config", "binding 里的 %r 没有对应组件" % key
                )
        if component_id not in ids:
            raise page_txn.TxnError("not_found", "组件 %r 不存在" % component_id)

    page_txn.mutate(pages_dir, page_id, mutate, validate, expected_revision=expected_revision)
    return {"ok": True, "page": page_id, "id": component_id}
