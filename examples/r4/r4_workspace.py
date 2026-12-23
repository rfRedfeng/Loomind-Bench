"""Deterministic synthetic workspace builder for the R4.1 example.

The workspace is generated from ``examples/r4/product-workspace`` assets so the
example directory stays free of databases, tokens and generated pages.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

from loomind_bench.config import load_config
from loomind_bench.core.builder import BuilderService
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.page_store import PageStore

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent / "product-workspace"
FIXED_NOW = "2026-12-23T09:00:00+08:00"
TOKENS = {
    "owner": "r4-owner-tok",
    "read": "r4-read-tok",
    "write": "r4-write-tok",
    "session_agent": "r4-session-agent-tok",
    "daily_assistant": "r4-daily-assistant-tok",
    "data_writer": "r4-data-writer-tok",
}
CANARY = "R4_RESTRICTED_CANARY_ONLY"


def read_asset(name: str) -> Dict[str, Any]:
    return json.loads((ASSETS / name).read_text(encoding="utf-8"))


def write_site_config(out_dir: Path, *, port: int = 8130) -> Path:
    site = {
        "site_title": "R4 产品工作空间",
        "site_subtitle": "人机协作巡查示例",
        "owner": "示例用户",
        "base_url": f"http://127.0.0.1:{port}",
        "host": "127.0.0.1",
        "port": port,
        "db_path": str((out_dir / "workspace.sqlite").resolve()),
        "display_time_zone": "Asia/Shanghai",
        "modules": {"usage": False},
        "semantic_search": {"enabled": False},
        "auth": {
            "enabled": True,
            "user_token": TOKENS["owner"],
            "read_token": TOKENS["read"],
            "write_token": TOKENS["write"],
            "agents": {
                "session-agent": {
                    "token": TOKENS["session_agent"],
                    "role": "write",
                    "resources": [
                        "project:product-workspace",
                        "dataset.product_items",
                        "annotations",
                        "page:product-workspace",
                    ],
                },
                "daily-assistant": {
                    "token": TOKENS["daily_assistant"],
                    "role": "read",
                    "resources": [
                        "project:product-workspace",
                        "dataset.product_items",
                        "annotations",
                    ],
                },
                "data-writer": {
                    "token": TOKENS["data_writer"],
                    "role": "write",
                    "resources": ["project:product-workspace", "dataset.product_items"],
                },
            },
        },
    }
    path = out_dir / "site.json"
    path.write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _seed_project(cfg_path: Path, project: Dict[str, Any]) -> None:
    cfg = load_config(str(cfg_path))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO projects "
            "(slug, name, kind, status, what, doing, next, updated_at, revision) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (
                project["slug"],
                project["name"],
                project.get("kind", "code"),
                project.get("status", "进行"),
                project.get("what", ""),
                project.get("doing", ""),
                project.get("next", ""),
                FIXED_NOW,
            ),
        )


def build_workspace(out_dir: Path, *, apply_organization: bool = True, port: int = 8130):
    """Create an isolated R4 example workspace from checked-in assets."""
    from loomind_bench.core.operations import OperationService  # local import keeps module light

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = write_site_config(out_dir, port=port)
    cfg = load_config(str(cfg_path))
    assets = read_asset("records.json")

    _seed_project(cfg_path, assets["project"])
    _seed_project(cfg_path, {
        "slug": "other-workspace", "name": "另一个合成项目",
        "what": "跨项目绑定与隔离验证", "doing": "保留独立数据", "next": "不参与日常巡查",
    })
    _seed_project(cfg_path, {
        "slug": "empty-workspace", "name": "尚未建规的合成项目",
        "what": "发现缺失规则流程", "doing": "等待建立规则", "next": "建立第一个区域",
    })

    ds_store = DatasetStore(out_dir / "datasets")
    datasets_dir = out_dir / "datasets"
    existing = {p.name for p in datasets_dir.iterdir() if p.is_dir()} if datasets_dir.is_dir() else set()
    for dataset in assets["datasets"].values():
        if dataset["id"] not in existing:
            ds_store.create_dataset(dataset)
    for dataset_id, records in assets["records"].items():
        if not ds_store.read(dataset_id)["data"]["records"]:
            for idx, fields in enumerate(records, start=1):
                ds_store.create(
                    dataset_id, fields, principal_id="example:seed",
                    request_id=f"r4-example-{dataset_id}-{idx}",
                )

    # A resource belonging to a different project: used for cross-project denial.
    if "foreign_items" not in existing:
        ds_store.create_dataset({
            "id": "foreign_items",
            "label": "另一项目条目",
            "project_slug": "other-workspace",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "label": "条目", "required": True},
                {"id": "note", "type": "text", "label": "说明"},
            ],
        })
        ds_store.create(
            "foreign_items", {"title": "另一项目的记录", "note": "R4_FOREIGN_CANARY"},
            principal_id="example:seed", request_id="r4-example-foreign-1",
        )

    db = LoomindDB(cfg.resolved_db_path(), cfg)
    pages = PageStore(db, out_dir / "pages")
    builder = BuilderService(db, pages, datasets_dir=out_dir / "datasets")
    # Human owner has full grants. Using a cookie source matches the local owner
    # after login and intentionally bypasses write_only/claim restrictions.
    owner = Principal("human:example-owner", "human", frozenset({"read", "write"}),
                      frozenset({"*"}), "cookie")

    app_spec = read_asset("app-spec.json")
    if not (out_dir / "pages" / app_spec["id"] / "app.json").is_file():
        preview = builder.preview(app_spec, owner)
        builder.publish(preview["plan_id"], "r4-example-product-app", owner)

    if apply_organization:
        ops = OperationService(db, pages)
        project = db.get_project(assets["project"]["slug"])
        existing_org = (project.get("extra") or {}).get("organization") if project else None
        if not existing_org:
            organization = read_asset("organization.json")
            saved = ops.execute("projects", {
                "operation": "organization_update",
                "slug": assets["project"]["slug"],
                "expected_revision": project["revision"],
                "request_id": "r4-example-organization-v1",
                "data": {"organization": organization},
            }, owner)
            if not saved.get("ok"):
                raise RuntimeError(f"example organization_update failed: {saved}")

    return cfg
