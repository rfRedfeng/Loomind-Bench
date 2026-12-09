"""Build a selected, read-only static workspace from committed page data."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from loomind_bench.core.component_registry import ComponentRegistry
from loomind_bench.core.layout import auto_place, stack_layout
from loomind_bench.core.page_runtime import BUILTIN_DIR, BUSINESS_VIEW_IDS, definitions, public_definition
from loomind_bench.page_system.export_manifest import inventory, page_versions, reject_credentials


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: Path, value: Any, *, pretty: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2 if pretty else None)
    path.write_text(text + ("\n" if pretty else ""), encoding="utf-8")


def _layout_for(workspace: Path, record: dict[str, Any]) -> dict[str, Any]:
    directory = Path(record["path"]).parent
    path = workspace / "pages" / record["id"] / "layout.json"
    if not path.exists():
        path = directory / "layout.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"revision": "0", "desktop": auto_place(record["components"]),
            "mobile": stack_layout(record["components"])}


def _data_for(record: dict[str, Any], snapshot: Any, generated_at: str) -> tuple[Any, int, str, str]:
    if isinstance(snapshot, dict) and snapshot.get("__snapshot__") is True:
        data = snapshot.get("data")
        revision = int(snapshot.get("revision") or 0)
        source = "page-store-business" if record["id"] in BUSINESS_VIEW_IDS else "page-store-kv"
        return data, revision, source, str(snapshot.get("updated") or snapshot.get("as_of") or generated_at)
    if snapshot is not None:
        # Compatibility for direct callers of the earlier static_build helper.
        return snapshot, 0, "snapshot", generated_at
    directory = Path(record["path"]).parent
    data_path = directory / "data.json"
    if data_path.exists():
        return json.loads(data_path.read_text(encoding="utf-8")), 0, "file", generated_at
    return record.get("data", {}), 0, "page-definition", generated_at


def static_build(workspace, out, selected=None, snapshots=None):
    workspace = Path(workspace)
    out = Path(out)
    if out.exists() or out.is_symlink():
        raise ValueError("output already exists; choose a new directory")
    if not selected:
        raise ValueError("static export requires explicit page selection")
    selected = list(dict.fromkeys(selected))

    records = definitions(workspace / "pages")
    by_id = {record["id"]: record for record in records}
    missing = set(selected) - set(by_id)
    if missing:
        raise ValueError("page not found: " + ", ".join(sorted(missing)))
    records = [by_id[page_id] for page_id in selected]
    invalid = [record["id"] for record in records if record.get("hidden") or not record.get("components")]
    if invalid:
        raise ValueError("selected pages are hidden or have no dashboard components: " + ", ".join(invalid))
    if snapshots is not None:
        missing_snapshots = set(selected) - set(snapshots)
        if missing_snapshots:
            raise ValueError("database snapshot missing for selected page(s): " + ", ".join(sorted(missing_snapshots)))

    from loomind_bench.page_system.theme_store import read_appearance
    appearance = read_appearance(workspace / "theme.json")
    reject_credentials(appearance, "$.theme")
    from loomind_bench.page_system.workspace import inspect_page

    generated_at = _timestamp()
    payloads = []
    for record in records:
        layout = _layout_for(workspace, record)
        snapshot = snapshots.get(record["id"]) if snapshots is not None else None
        data, data_revision, data_source, data_as_of = _data_for(record, snapshot, generated_at)
        inspect_page(record, data, layout, workspace / "components")
        definition = public_definition(record)
        bindings = record.get("bindings") or {}
        for value, label in ((definition, "definition"), (bindings, "bindings"), (layout, "layout"), (data, "data")):
            reject_credentials(value, "$.pages.%s.%s" % (record["id"], label))
        source_path = Path(record["path"]).resolve()
        source_kind = "builtin" if source_path.is_relative_to(BUILTIN_DIR.resolve()) else "instance"
        resources = {
            "overview": ["projects", "claims", "decisions", "ideas", "actions", "events"],
            "projects": ["projects", "claims", "decisions", "actions"],
            "ideas": ["ideas"], "calendar": ["projects", "schedules"],
            "activity": ["events"], "usage": ["usage"],
        }.get(record["id"], ["page:" + record["id"]])
        versions = page_versions(
            definition=definition, bindings=bindings, layout=layout, data=data,
            data_revision=data_revision, data_source=data_source, data_as_of=data_as_of,
            source_kind=source_kind, resources=resources,
        )
        payloads.append({
            "id": record["id"], "label": definition["label"], "route": record["route"],
            "definition": definition, "bindings": bindings, "data": data,
            "revision": data_revision, "layout": layout,
            "layout_revision": int(layout.get("revision") or 0),
            "source_versions": versions,
            "capabilities": {"writeData": False, "saveLayout": False},
        })

    webdist = Path(__file__).resolve().parent.parent / "webdist"
    if not (webdist / "index.html").exists():
        raise ValueError("frontend build missing; run cd web && npm run build")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".loomind-export-", dir=str(out.parent)) as stage_name:
        stage = Path(stage_name)
        shutil.copytree(webdist / "assets", stage / "assets")
        html = (webdist / "index.html").read_text(encoding="utf-8")
        html = html.replace("<html", '<html data-loomind-mode="static"', 1).replace('"/assets/', '"./assets/')
        (stage / "index.html").write_text(html, encoding="utf-8")

        registry = ComponentRegistry(components_dir=workspace / "components")
        used_types = {component["type"] for payload in payloads for component in payload["definition"]["components"]}
        registrations = []
        for component_type in sorted(used_types):
            entry = registry.get(component_type)
            if entry is None:
                raise ValueError("component type is not registered: " + component_type)
            reject_credentials(entry, "$.components.%s" % component_type)
            registrations.append(entry)
            if entry.get("source") != "custom":
                continue
            folder = stage / "custom-components" / component_type
            folder.mkdir(parents=True, exist_ok=True)
            for name in ("component.json", "index.js"):
                source = workspace / "components" / component_type / name
                if not source.is_file() or source.is_symlink():
                    raise ValueError("custom component %s is missing a safe %s artifact" % (component_type, name))
                shutil.copyfile(source, folder / name)

        target = stage / "workspace"
        target.mkdir()
        _write_json(target / "components.json", {"components": registrations})
        entries = []
        page_manifest = []
        for payload in payloads:
            _write_json(target / (payload["id"] + ".json"), payload)
            entries.append({"id": payload["id"], "label": payload["label"],
                            "route": payload["route"], "kind": "dashboard"})
            page_manifest.append({"id": payload["id"], "route": payload["route"],
                                  "label": payload["label"], **payload["source_versions"]})
            source = target / "pages" / payload["id"]
            definition = dict(payload["definition"])
            definition.pop("bindings", None)
            for name, value in (("page", definition), ("binding", payload["bindings"]),
                                ("data", payload["data"]), ("layout", payload["layout"])):
                _write_json(source / (name + ".json"), value, pretty=True)
        _write_json(target / "pages.json", {"pages": entries})
        _write_json(target / "theme.json", appearance)

        export_manifest = {
            "schema_version": 1,
            "generated_at": generated_at,
            "audience": "private_workspace",
            "scope": {
                "pages": selected,
                "resources": sorted({source for page in page_manifest for source in page["resources"]}),
                "records": "all records visible in each selected page snapshot",
                "fields": "all fields in the selected page payload; no field-level redaction",
            },
            "credential_policy": "credential-shaped fields are rejected; site config, database and source paths are excluded",
            "pages": page_manifest,
            "components": sorted(used_types),
            "theme": {"active": appearance.get("active"), "mode": appearance.get("mode")},
            "files": inventory(stage),
            "manifest_included_in_file_hashes": False,
        }
        reject_credentials(export_manifest, "$.export_manifest")
        _write_json(stage / "export-manifest.json", export_manifest, pretty=True)
        os.replace(stage, out)
    return entries
