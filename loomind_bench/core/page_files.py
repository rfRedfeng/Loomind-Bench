"""Instance pages defined as plain JSON files.

A file dropped into ``instance/pages/<id>.json`` becomes a page at ``/<id>``
(or ``route`` when given). The file is the entire definition — label and data
together — so an agent only has to write one file and the page exists.

Reserved keys (never rendered as data):

    label      str | {"zh-CN": ..., "en-US": ...}
    route      "/custom-path"          (default: /<id>)
    order      int                     (sidebar position, default 100)
    hidden     bool                    (register but keep out of the nav)

Everything else is passed through to the frontend as page data and rendered by
the five-block renderer (note / kpis / table / items / body).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import page_bindings

log = logging.getLogger(__name__)

# Keys the framework owns. Everything else is page data.
RESERVED = {
    "id", "route", "label", "order", "hidden",
    "purpose", "when",          # 给 agent 看：这个页面干什么、什么时候写
    "schema", "components",     # 数据契约 + 组件实例声明
    "formatVersion", "schemaVersion", "revision",
}
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")


class PageFileError(Exception):
    """Raised for a page file that cannot be used; message is user-facing."""


def _resolve_label(raw: Any) -> Dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items() if v}
    if isinstance(raw, str) and raw.strip():
        return {"zh-CN": raw.strip()}
    return {}


def load_page_file(path: Path) -> Dict[str, Any]:
    """Parse one page file into a normalized record.

    Two layouts are accepted:

        instance/pages/fitness/page.json     id = directory name  (preferred)
        instance/pages/fitness.json          id = file stem        (legacy)
    """
    page_id = path.parent.name if path.name == "page.json" else path.stem
    if not ID_RE.match(page_id):
        raise PageFileError(
            "%s: filename must be lowercase letters/digits/_/- and start with a letter"
            % path.name
        )

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PageFileError("%s: invalid JSON (%s)" % (path.name, exc))
    except OSError as exc:
        raise PageFileError("%s: cannot read (%s)" % (path.name, exc))

    if not isinstance(raw, dict):
        raise PageFileError("%s: top level must be a JSON object" % path.name)
    if raw.get("id", page_id) != page_id:
        raise PageFileError("%s: id must match directory name" % path.name)
    if raw.get('formatVersion', 1) != 1:
        raise PageFileError('%s: unsupported formatVersion' % path.name)
    if not isinstance(raw.get('schema', {}), (dict, bool)):
        raise PageFileError('%s: schema must be a JSON Schema object' % path.name)

    label = _resolve_label(raw.get("label"))
    route = str(raw.get("route") or ("/" + page_id))
    if not re.fullmatch(r"/(?:[a-z][a-z0-9_-]*)?", route):
        raise PageFileError(
            "%s: route must look like /my-page (got %r)" % (path.name, route)
        )

    order = raw.get("order", 100)
    try:
        order = int(order)
    except (TypeError, ValueError):
        order = 100

    data = {k: v for k, v in raw.items() if k not in RESERVED}

    components = raw.get("components") or []
    if not isinstance(components, list):
        raise PageFileError("%s: components must be a list" % path.name)

    # Resolve shared component size declarations; instance sizes may override.
    for comp in components:
        if not isinstance(comp, dict) or not isinstance(comp.get('type'), str):
            continue
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', comp['type']):
            continue
        root = path.parent.parent.parent if path.name == 'page.json' else path.parent.parent
        manifest_path = root / 'components' / comp['type'] / 'component.json'
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                if manifest.get('id') != comp['type']:
                    raise ValueError('component id mismatch')
                for key in ('defaultSize','minSize','maxSize','autoMaxHeight'):
                    if key in manifest and key not in comp:
                        comp[key] = manifest[key]
            except (OSError, ValueError, AttributeError) as exc:
                raise PageFileError('%s: invalid component manifest: %s' % (path.name, exc))

    # 每个组件实例都要有 id 和 type
    ids = set()
    for i, comp in enumerate(components):
        if not isinstance(comp, dict):
            raise PageFileError("%s: components[%d] must be an object" % (path.name, i))
        if not comp.get("id"):
            raise PageFileError("%s: components[%d] has no id" % (path.name, i))
        if not comp.get("type"):
            raise PageFileError("%s: components[%d] has no type" % (path.name, i))
        if not isinstance(comp['id'], str) or not ID_RE.fullmatch(comp['id']):
            raise PageFileError('%s: invalid component instance id' % path.name)
        if not isinstance(comp['type'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', comp['type']):
            raise PageFileError('%s: invalid component type' % path.name)
        for key in ('defaultSize', 'minSize', 'maxSize'):
            value = comp.get(key)
            if value is not None and (not isinstance(value, list) or len(value) != 2 or any((v is not None or key != 'maxSize' or i != 1) and (type(v) is not int or v < 1) for i, v in enumerate(value))):
                raise PageFileError('%s: %s requires two positive integers' % (path.name, key))
        auto_max = comp.get('autoMaxHeight')
        if auto_max is not None and (type(auto_max) is not int or auto_max < 1):
            raise PageFileError('%s: autoMaxHeight requires a positive integer or null' % path.name)
        if comp["id"] in ids:
            raise PageFileError("%s: duplicate component id %s" % (path.name, comp["id"]))
        ids.add(comp["id"])
        bind = comp.get("bind", "")
        if not isinstance(bind, str) or (bind and not bind.startswith("/")) or re.search(r'~(?![01])', bind):
            raise PageFileError("%s: bind must be a JSON Pointer" % path.name)

    # 绑定的两个来源：binding.json（正式）和 page.json 组件里的 bind（旧格式）。
    # 旧格式在读取时转成绑定表，写回时不再产生 bind 字段。
    bindings: Dict[str, Dict[str, str]] = {}
    binding_file = path.parent / page_bindings.BINDING_FILE
    if binding_file.exists():
        bindings.update(page_bindings.load_binding(binding_file))
    for comp in components:
        legacy = comp.get("bind")
        if isinstance(legacy, str) and legacy:
            comp_id = comp["id"]
            # binding.json 优先；没有才用旧字段
            bindings.setdefault(comp_id, {"data": legacy})

    return {
        "id": page_id,
        "label": label or {"zh-CN": page_id},
        "route": route,
        "order": order,
        "hidden": bool(raw.get("hidden", False)),
        "purpose": str(raw.get("purpose") or ""),
        "when": str(raw.get("when") or ""),
        "schema": raw.get("schema") or {},
        "components": components,
        "bindings": bindings,
        "data": data,
        "path": str(path),
        "formatVersion": raw.get("formatVersion", 1),
        "schemaVersion": raw.get("schemaVersion", 1),
        "revision": str(raw.get("revision", "1")),
    }


def scan_pages(directory: Path) -> List[Dict[str, Any]]:
    """Load every ``*.json`` in the directory, sorted by order then id.

    A broken file is skipped with a log line — one bad page must not take the
    whole workspace down.
    """
    if not directory.exists():
        return []

    pages: List[Dict[str, Any]] = []
    seen_routes: Dict[str, str] = {}

    seen_ids = set()
    for path in sorted(directory.glob("*/page.json")) + sorted(directory.glob("*.json")):
        try:
            rec = load_page_file(path)
        except PageFileError as exc:
            log.warning("page file skipped: %s", exc)
            continue

        if rec["id"] in seen_ids or rec["route"] in seen_routes:
            log.warning(
                "page file skipped: %s uses route %s already taken by %s",
                path.name, rec["route"], seen_routes.get(rec["route"], rec['id']),
            )
            continue

        seen_routes[rec["route"]] = rec["id"]
        seen_ids.add(rec["id"])
        pages.append(rec)

    pages.sort(key=lambda p: (p["order"], p["id"]))
    return pages


def label_for(rec: Dict[str, Any], locale: str = "") -> str:
    label = rec.get("label") or {}
    if locale and locale in label:
        return label[locale]
    for key in ("zh-CN", "en-US"):
        if key in label:
            return label[key]
    for v in label.values():
        if v:
            return str(v)
    return rec["id"]


def write_page_file(directory: Path, page_id: str, payload: Dict[str, Any]) -> Path:
    """Create or replace a page file. Used by the CLI and by agents."""
    if not ID_RE.match(page_id):
        raise PageFileError("page id must be lowercase letters/digits/_/- and start with a letter")

    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("%s.json" % page_id)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path
