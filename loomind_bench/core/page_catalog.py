"""Safe page metadata for the authorized Agent context."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


PAGE_FACT_SOURCES: dict[str, list[str]] = {
    "overview": ["projects", "claims", "decisions", "ideas", "actions", "events"],
    "projects": ["projects", "claims", "decisions", "actions"],
    "ideas": ["ideas"],
    "calendar": ["projects", "schedules"],
    "activity": ["events"],
    "usage": ["usage"],
    "connections": ["connections"],
    "settings": ["user preferences"],
}


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def page_catalog(page_store) -> dict[str, Any]:
    """Return page origins and opaque versions without exposing filesystem paths."""
    from loomind_bench.core.page_runtime import BUILTIN_DIR, SYSTEM_PAGES

    builtins = BUILTIN_DIR.resolve()
    pages_dir = page_store.pages_dir.resolve()
    entries: list[dict[str, Any]] = []
    for system in SYSTEM_PAGES:
        entries.append({
            "id": system["id"], "route": system["route"], "label": system["label"],
            "kind": "system", "source": "system", "definition_revision": "system-1",
            "binding_revision": None, "layout_revision": None, "data_revision": None,
            "data_sources": PAGE_FACT_SOURCES.get(system["id"], []),
        })

    for record in page_store.defs():
        page_id = record["id"]
        definition_path = Path(record.get("path") or "")
        try:
            in_builtin = definition_path.resolve().is_relative_to(builtins)
            in_instance = definition_path.resolve().is_relative_to(pages_dir)
        except (OSError, ValueError):
            in_builtin, in_instance = False, False
        source = "builtin" if in_builtin else "instance" if in_instance else "custom"
        instance_dir = pages_dir / page_id
        builtin_dir = builtins / page_id
        binding_path = instance_dir / "binding.json"
        if binding_path.exists():
            binding_source = "instance"
        else:
            binding_path = builtin_dir / "binding.json"
            binding_source = "builtin" if binding_path.exists() else "default"
        bindings = record.get("bindings") or {}
        try:
            layout = page_store.read_layout(page_id)
            layout_revision = layout.get("revision")
            layout_source = layout.get("source", "builtin")
        except Exception:
            layout_revision = None
            layout_source = "unavailable"
        data_revision = None
        data_version = None
        data_source = ("business" if page_id in PAGE_FACT_SOURCES
                       and page_id not in {"connections", "settings"} else "page-kv")
        try:
            with page_store.db._connect() as conn:
                row = conn.execute("SELECT revision,updated_at FROM site_kv WHERE key=?", ("page:" + page_id,)).fetchone()
            if row:
                data_revision = int(row["revision"])
                data_version = _digest([data_revision, row["updated_at"]])
        except Exception:
            data_source = "unavailable"
        definition_revision = str(record.get("revision") or "1")
        binding_revision = _digest(bindings)
        version = _digest({
            "definition": definition_revision, "bindings": binding_revision,
            "layout": layout_revision, "data_revision": data_revision,
            "data_version": data_version, "data_state": ("unavailable" if data_source == "unavailable" else "metadata_only" if data_version is not None else "on_demand"),
        })
        entries.append({
            "id": page_id, "route": record.get("route", ""),
            "label": record.get("label", page_id), "kind": record.get("kind", "business"),
            "source": source, "definition_revision": definition_revision,
            "binding_source": binding_source, "binding_revision": binding_revision,
            "layout_source": layout_source, "layout_revision": layout_revision,
            "data_source": data_source, "data_revision": data_revision,
            "data_version": data_version, "data_state": ("unavailable" if data_source == "unavailable" else "metadata_only" if data_version is not None else "on_demand"),
            "data_sources": PAGE_FACT_SOURCES.get(page_id, []), "version": version,
        })
    entries.sort(key=lambda item: (item["kind"] == "system", item["id"]))
    revision = _digest(entries)
    return {"revision": revision, "records": entries}
