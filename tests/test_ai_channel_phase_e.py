"""Isolated checks for scoped static exports and installable component metadata."""
import hashlib
import json
from urllib.parse import urljoin, urlsplit

import pytest

from loomind_bench.config import SiteConfig
from loomind_bench.core.component_registry import ComponentRegistry
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.page_store import PageStore
from loomind_bench.core.page_runtime import BUILTIN_DIR
from loomind_bench.page_system.workspace import static_build


@pytest.fixture
def workspace(tmp_path):
    folder = tmp_path / "pages" / "fitness"
    folder.mkdir(parents=True)
    definition = {
        "id": "fitness", "label": "健身", "route": "/fitness",
        "schema": {"type": "object", "required": ["count", "sessions"], "properties": {
            "count": {"type": "integer", "minimum": 0}, "sessions": {"type": "array"},
        }},
        "components": [
            {"id": "count", "type": "Metric", "bind": "/count", "minSize": [2, 2], "maxSize": [12, 8]},
            {"id": "sessions", "type": "DataTable", "bind": "/sessions"},
        ],
    }
    layout = {"revision": "0", "desktop": [
        {"id": "count", "x": 0, "y": 0, "w": 3, "h": 2},
        {"id": "sessions", "x": 3, "y": 0, "w": 9, "h": 4},
    ], "mobile": [
        {"id": "count", "x": 0, "y": 0, "w": 12, "h": 2},
        {"id": "sessions", "x": 0, "y": 2, "w": 12, "h": 4},
    ]}
    for name, value in (("page", definition), ("data", {"count": 2, "sessions": []}), ("layout", layout)):
        (folder / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
    cfg = SiteConfig(db_path=str(tmp_path / "test.db"), config_file=str(tmp_path / "site.json"))
    db = LoomindDB(tmp_path / "test.db", cfg)
    return tmp_path, cfg, db, PageStore(db, tmp_path / "pages"), layout


def test_static_export_manifest_is_scoped_and_hashes_every_file(workspace):
    root, cfg, db, store, layout = workspace
    out = root / "export"
    result = static_build(root, out, ["fitness"])

    manifest = json.loads((out / "export-manifest.json").read_text(encoding="utf-8"))
    assert [page["id"] for page in manifest["pages"]] == ["fitness"]
    assert manifest["audience"] == "private_workspace"
    assert manifest["scope"]["pages"] == ["fitness"]
    assert manifest["scope"]["fields"].startswith("all fields")
    assert result[0]["id"] == "fitness"
    assert (out / "workspace/pages/fitness/binding.json").exists()
    assert [entry["id"] for entry in json.loads((out / "workspace/components.json").read_text())["components"]] == ["DataTable", "Metric"]

    for file in manifest["files"]:
        content = (out / file["path"]).read_bytes()
        assert file["bytes"] == len(content)
        assert file["sha256"] == hashlib.sha256(content).hexdigest()
    assert not (out / "site.json").exists()


def test_static_export_snapshot_uses_latest_committed_page_store_value(workspace):
    root, cfg, db, store, layout = workspace
    store.write_data("fitness", {"count": 7, "sessions": [{"name": "committed"}]}, revision=0)
    snapshot = store.read_data("fitness")
    out = root / "snapshot-export"
    static_build(root, out, ["fitness"], snapshots={"fitness": {
        "__snapshot__": True,
        "data": snapshot["data"],
        "revision": snapshot["revision"],
        "updated": snapshot["updated"],
    }})

    page = json.loads((out / "workspace/fitness.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "export-manifest.json").read_text(encoding="utf-8"))
    assert page["data"]["count"] == 7
    assert page["revision"] == 1
    assert manifest["pages"][0]["data_revision"] == 1
    assert manifest["pages"][0]["data_source"] == "page-store-kv"


def test_builtin_override_uses_current_page_store_data_once(workspace):
    root, cfg, db, store, layout = workspace
    builtin = json.loads((BUILTIN_DIR / "overview/page.json").read_text(encoding="utf-8"))
    override = root / "pages" / "overview"
    override.mkdir(parents=True)
    (override / "page.json").write_text(json.dumps(builtin), encoding="utf-8")
    snapshot = store.read_data("overview")
    out = root / "override-export"
    static_build(root, out, ["overview"], snapshots={"overview": {
        "__snapshot__": True, "data": snapshot["data"], "revision": snapshot["revision"],
    }})

    listing = json.loads((out / "workspace/pages.json").read_text(encoding="utf-8"))
    page = json.loads((out / "workspace/overview.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "export-manifest.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in listing["pages"]] == ["overview"]
    assert page["data"] == snapshot["data"]
    assert manifest["pages"][0]["source"] == "instance"


def test_static_export_urls_resolve_under_a_subdirectory(workspace):
    root, cfg, db, store, layout = workspace
    out = root / "nested-site"
    static_build(root, out, ["fitness"])
    index = (out / "index.html").read_text(encoding="utf-8")
    base = "https://example.invalid/nested/panel/"
    asset = index.split('src="./assets/', 1)[1].split('"', 1)[0]
    asset_path = urlsplit(urljoin(base, "./assets/" + asset)).path
    workspace_path = urlsplit(urljoin(base, "workspace/pages.json")).path
    assert asset_path.startswith("/nested/panel/assets/")
    assert (out / asset_path.removeprefix("/nested/panel/")).is_file()
    assert workspace_path == "/nested/panel/workspace/pages.json"
    assert (out / "workspace/pages.json").is_file()


def test_static_export_requires_scope_and_rejects_credential_fields(workspace):
    root, cfg, db, store, layout = workspace
    with pytest.raises(ValueError, match="explicit page selection"):
        static_build(root, root / "missing-scope")

    out = root / "credential-export"
    with pytest.raises(ValueError, match="credential-shaped field"):
        static_build(root, out, ["fitness"], snapshots={"fitness": {
            "__snapshot__": True,
            "data": {"count": 3, "sessions": [], "write_token": "must-not-export"},
            "revision": 0,
        }})
    assert not out.exists()


def test_component_registry_falls_back_to_packaged_manifest(tmp_path):
    registry = ComponentRegistry(web_src=tmp_path / "missing-web-src")
    assert len(registry.listing()) >= 16
    assert registry.get("Calendar")["source"] == "standard"
    assert registry.get("TaskList")["source"] == "standard"
