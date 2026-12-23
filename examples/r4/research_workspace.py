"""Add a research project to the isolated product example using Builder."""
from __future__ import annotations

import json
from pathlib import Path

from examples.r4.r4_workspace import _seed_project
from loomind_bench.config import load_config
from loomind_bench.core.builder import BuilderService
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_store import PageStore

ASSETS = Path(__file__).with_name("research-workspace")
PROJECT = "research-workspace"
RESOURCE = "dataset.research_experiments"
AGENT_TOKEN = "r4-research-fixture-token"


def load_asset(name: str) -> dict:
    return json.loads((ASSETS / name).read_text(encoding="utf-8"))


def add_research_workspace(out_dir: Path) -> None:
    """Publish the example alongside the product project in a fresh test workspace."""
    site_path = out_dir / "site.json"
    site = json.loads(site_path.read_text(encoding="utf-8"))
    site["auth"]["agents"]["research-agent"] = {
        "token": AGENT_TOKEN,
        "role": "write",
        "resources": [f"project:{PROJECT}", RESOURCE, "annotations"],
    }
    site_path.write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sample = load_asset("records.json")
    _seed_project(site_path, sample["project"])
    cfg = load_config(str(site_path))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    pages = PageStore(db, out_dir / "pages")
    builder = BuilderService(db, pages)
    ops = OperationService(db, pages)
    owner = Principal("human:fixture-owner", "human", frozenset({"read", "write"}), frozenset({"*"}), "cookie")

    preview = builder.preview(load_asset("app-spec.json"), owner)
    builder.publish(preview["plan_id"], "r42-research-app", owner)
    project = db.get_project(PROJECT)
    assert project is not None
    saved = ops.execute("projects", {
        "operation": "organization_update",
        "slug": PROJECT,
        "expected_revision": project["revision"],
        "request_id": "r42-research-rules",
        "data": {"organization": load_asset("organization.json")},
    }, owner)
    assert saved["ok"], saved

    for i, fields in enumerate(sample["records"], start=1):
        synced = ops.execute(RESOURCE, {
            "operation": "sync", "match_by": ["question"], "data": fields,
            "request_id": f"r42-research-record-{i}",
        }, owner)
        assert synced["ok"], synced
