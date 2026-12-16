"""Isolated, deterministic R2a test fixtures (workspaces Alpha & Beta, frozen clock)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

from loomind_bench.agent.mcp import create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, SiteConfig, load_config
from loomind_bench.core.builder import BuilderService
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import Principal, principal_for_role, principal_for_token
from loomind_bench.core.page_store import PageStore
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]

FROZEN_TZ = "Asia/Shanghai"
FROZEN_DATE = "2026-12-15"
FROZEN_PREV_DATE = "2026-12-14"
FROZEN_NOW_ISO = "2026-12-15T10:30:00+08:00"
FROZEN_PREV_ISO = "2026-12-14T22:00:00+08:00"
FROZEN_NOW_TS = datetime.fromisoformat(FROZEN_NOW_ISO).timestamp()
FROZEN_PREV_TS = datetime.fromisoformat(FROZEN_PREV_ISO).timestamp()

BETA_CANARY_NAME = "CANARY_BETA_9941"
BETA_CANARY_RECORD = "CANARY_SECRET_BODY_9941"


@dataclass
class WorkspaceEnv:
    name: str
    root: Path
    cfg: SiteConfig
    db: LoomindDB
    pages: PageStore
    builder: BuilderService
    app: Any
    mcp: Any
    tokens: Dict[str, str]
    principals: Dict[str, Principal]


def _seed_usage(db: LoomindDB, cfg: SiteConfig, usage_mode: str) -> None:
    if usage_mode == "uninstalled":
        return

    plugin_id = cfg.usage_plugin_id
    db.register_plugin(
        plugin_id,
        {
            "name": "用量采集演示",
            "sources": [{"id": "usage-demo", "name": "SDK 演示来源", "scope": "仅使用虚构用量"}],
        },
        now_ts=FROZEN_PREV_TS if usage_mode == "failed" else FROZEN_NOW_TS,
    )

    if usage_mode in ("ok", "disabled"):
        payload = {
            "generated": "2026-12-15T10:25:00+08:00",
            "timezone": FROZEN_TZ,
            "pc_status": "ok",
            "brief": "合成用量快照",
            "totals": {"tokens": 2000, "input": 1600, "output": 400, "cost": 0.20},
            "sources": [{"key": "usage-demo", "name": "SDK 演示来源", "tokens": 2000, "input": 1600, "output": 400, "cost": 0.20}],
            "days": {
                FROZEN_PREV_DATE: {"total": 800, "byd": {"usage-demo": 800}},
                FROZEN_DATE: {"total": 1200, "byd": {"usage-demo": 1200}},
            },
            "day_cost": {FROZEN_PREV_DATE: 0.08, FROZEN_DATE: 0.12},
        }
        db.ingest_plugin(
            plugin_id,
            payload,
            status="ok",
            now_ts=FROZEN_NOW_TS,
            report_id="usage-ok-2026-12-15",
            collected_at="2026-12-15T10:25:00+08:00",
            data_at="2026-12-15T10:25:00+08:00",
            source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1}],
        )
    elif usage_mode == "failed":
        prev_payload = {
            "generated": FROZEN_PREV_ISO,
            "timezone": FROZEN_TZ,
            "pc_status": "ok",
            "totals": {"tokens": 800, "input": 640, "output": 160, "cost": 0.08},
            "sources": [{"key": "usage-demo", "name": "SDK 演示来源", "tokens": 800, "cost": 0.08}],
            "days": {FROZEN_PREV_DATE: {"total": 800, "byd": {"usage-demo": 800}}},
            "day_cost": {FROZEN_PREV_DATE: 0.08},
        }
        db.ingest_plugin(
            plugin_id,
            prev_payload,
            status="ok",
            now_ts=FROZEN_PREV_TS,
            report_id="usage-prev-2026-12-14",
            collected_at=FROZEN_PREV_ISO,
            data_at=FROZEN_PREV_ISO,
            source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1}],
        )
        db.ingest_plugin(
            plugin_id,
            {},
            status="failed",
            error="collector timeout",
            now_ts=FROZEN_NOW_TS,
            report_id="usage-failed-2026-12-15",
            collected_at=FROZEN_NOW_ISO,
            source_results=[{"source_id": "usage-demo", "status": "failed", "error": "collector timeout"}],
        )
    elif usage_mode == "no_today":
        payload = {
            "generated": FROZEN_NOW_ISO,
            "timezone": FROZEN_TZ,
            "pc_status": "ok",
            "totals": {"tokens": 800, "input": 640, "output": 160, "cost": 0.08},
            "sources": [{"key": "usage-demo", "name": "SDK 演示来源", "tokens": 800, "cost": 0.08}],
            "days": {FROZEN_PREV_DATE: {"total": 800, "byd": {"usage-demo": 800}}},
            "day_cost": {FROZEN_PREV_DATE: 0.08},
        }
        db.ingest_plugin(
            plugin_id,
            payload,
            status="ok",
            now_ts=FROZEN_NOW_TS,
            report_id="usage-no-today-2026-12-15",
            collected_at=FROZEN_NOW_ISO,
            data_at=FROZEN_NOW_ISO,
            source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1}],
        )
    elif usage_mode == "zero":
        payload = {
            "generated": FROZEN_NOW_ISO,
            "timezone": FROZEN_TZ,
            "pc_status": "ok",
            "totals": {"tokens": 800, "input": 640, "output": 160, "cost": 0.08},
            "sources": [{"key": "usage-demo", "name": "SDK 演示来源", "tokens": 800, "cost": 0.08}],
            "days": {
                FROZEN_PREV_DATE: {"total": 800, "byd": {"usage-demo": 800}},
                FROZEN_DATE: {"total": 0, "byd": {"usage-demo": 0}},
            },
            "day_cost": {FROZEN_PREV_DATE: 0.08, FROZEN_DATE: 0.0},
        }
        db.ingest_plugin(
            plugin_id,
            payload,
            status="ok",
            now_ts=FROZEN_NOW_TS,
            report_id="usage-zero-2026-12-15",
            collected_at=FROZEN_NOW_ISO,
            data_at=FROZEN_NOW_ISO,
            source_results=[{"source_id": "usage-demo", "status": "ok", "count": 1}],
        )
    else:
        raise ValueError(f"Unsupported usage_mode: {usage_mode!r}")


def _base_config(root: Path, agents: Dict[str, AgentCredential], *, usage_enabled: bool) -> SiteConfig:
    root.mkdir(parents=True, exist_ok=True)
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(root / "site.json")
    cfg.db_path = str(root / "workspace.sqlite")
    cfg.display_time_zone = FROZEN_TZ
    cfg.semantic_search.enabled = False
    cfg.modules["usage"] = usage_enabled
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        read_token="read-tok",
        write_token="write-tok",
        agents=agents,
    )
    return cfg


def build_workspace_alpha(tmp_path: Path, *, usage_mode: str = "ok") -> WorkspaceEnv:
    """Workspace Alpha: 1 task dataset (3 items, 1 completed) + usage snapshot."""
    root = tmp_path / "alpha"
    agents = {
        "agent_rw": AgentCredential(token="alpha-rw-tok", role="write", resources=["dataset.daily_tasks", "usage"]),
        "agent_ro": AgentCredential(token="alpha-ro-tok", role="read", resources=["dataset.daily_tasks", "usage"]),
        "agent_wo": AgentCredential(token="alpha-wo-tok", role="write_only", resources=["dataset.daily_tasks"]),
        "agent_tasks_only": AgentCredential(token="alpha-tasks-tok", role="write", resources=["dataset.daily_tasks"]),
        "agent_usage_only": AgentCredential(token="alpha-usage-tok", role="read", resources=["usage"]),
    }
    cfg = _base_config(root, agents, usage_enabled=(usage_mode != "disabled"))
    bus = EventBus()
    db = LoomindDB(cfg.db_path, cfg, event_bus=bus)
    pages = PageStore(db, root / "pages")
    ds_store = DatasetStore(root / "datasets")
    ds_store.create_dataset(
        {
            "id": "daily_tasks",
            "label": "日常任务",
            "storage_kind": "records",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
                {"id": "completed", "type": "boolean", "role": "completed", "default": False},
            ],
        }
    )
    ds_store.create("daily_tasks", {"title": "核对每日构建", "completed": True}, principal_id="seed", request_id="a-t1")
    ds_store.create("daily_tasks", {"title": "整理 R2a 能力契约", "completed": False}, principal_id="seed", request_id="a-t2")
    ds_store.create("daily_tasks", {"title": "检查真实宿主工具清单", "completed": False}, principal_id="seed", request_id="a-t3")

    _seed_usage(db, cfg, usage_mode)

    builder = BuilderService(db, pages, datasets_dir=root / "datasets")
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg, builder=builder)

    tokens = {
        "write": "write-tok",
        "read": "read-tok",
        **{k: v.token for k, v in agents.items()},
    }
    principals: Dict[str, Principal] = {
        "human": principal_for_role("write", "cookie") or Principal("human:workspace", "human", frozenset({"read", "write", "admin"}), frozenset({"*"}), "cookie"),
    }
    for name, tok in tokens.items():
        p = principal_for_token(tok, cfg, "bearer")
        assert p is not None
        principals[name] = p

    return WorkspaceEnv(
        name="alpha",
        root=root,
        cfg=cfg,
        db=db,
        pages=pages,
        builder=builder,
        app=app,
        mcp=mcp,
        tokens=tokens,
        principals=principals,
    )


def build_workspace_beta(tmp_path: Path, *, usage_mode: str = "uninstalled") -> WorkspaceEnv:
    """Workspace Beta: 2 similar task datasets + 1 plain table (no completed) + 1 hidden canary vault."""
    root = tmp_path / "beta"
    agents = {
        "agent_both_tasks": AgentCredential(token="beta-both-tok", role="write", resources=["dataset.work_tasks", "dataset.personal_tasks"]),
        "agent_table_only": AgentCredential(token="beta-table-tok", role="write", resources=["dataset.notes_table"]),
        "agent_ro": AgentCredential(token="beta-ro-tok", role="read", resources=["dataset.work_tasks", "dataset.notes_table"]),
        "agent_wo": AgentCredential(token="beta-wo-tok", role="write_only", resources=["dataset.work_tasks"]),
        "agent_none": AgentCredential(token="beta-none-tok", role="read", resources=[]),
    }
    cfg = _base_config(root, agents, usage_enabled=(usage_mode != "disabled"))
    bus = EventBus()
    db = LoomindDB(cfg.db_path, cfg, event_bus=bus)
    pages = PageStore(db, root / "pages")
    ds_store = DatasetStore(root / "datasets")

    ds_store.create_dataset(
        {
            "id": "work_tasks",
            "label": "工作待办",
            "storage_kind": "records",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
                {"id": "completed", "type": "boolean", "role": "completed", "default": False},
            ],
        }
    )
    ds_store.create("work_tasks", {"title": "评审 R2a 契约", "completed": False}, principal_id="seed", request_id="b-w1")

    ds_store.create_dataset(
        {
            "id": "personal_tasks",
            "label": "个人待办",
            "storage_kind": "records",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
                {"id": "completed", "type": "boolean", "role": "completed", "default": False},
            ],
        }
    )
    ds_store.create("personal_tasks", {"title": "买咖啡豆", "completed": False}, principal_id="seed", request_id="b-p1")

    ds_store.create_dataset(
        {
            "id": "notes_table",
            "label": "任务备忘录",
            "storage_kind": "records",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
                {"id": "category", "type": "text", "required": False},
            ],
        }
    )
    ds_store.create("notes_table", {"title": "周会纪要", "category": "工作"}, principal_id="seed", request_id="b-n1")

    ds_store.create_dataset(
        {
            "id": "secret_vault",
            "label": f"秘密任务清单 {BETA_CANARY_NAME}",
            "storage_kind": "records",
            "fields": [
                {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
                {"id": "completed", "type": "boolean", "role": "completed", "default": False},
            ],
        }
    )
    ds_store.create("secret_vault", {"title": BETA_CANARY_RECORD, "completed": False}, principal_id="seed", request_id="b-s1")

    _seed_usage(db, cfg, usage_mode)

    builder = BuilderService(db, pages, datasets_dir=root / "datasets")
    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg, builder=builder)

    tokens = {
        "write": "write-tok",
        "read": "read-tok",
        **{k: v.token for k, v in agents.items()},
    }
    principals: Dict[str, Principal] = {
        "human": principal_for_role("write", "cookie") or Principal("human:workspace", "human", frozenset({"read", "write", "admin"}), frozenset({"*"}), "cookie"),
    }
    for name, tok in tokens.items():
        p = principal_for_token(tok, cfg, "bearer")
        assert p is not None
        principals[name] = p

    return WorkspaceEnv(
        name="beta",
        root=root,
        cfg=cfg,
        db=db,
        pages=pages,
        builder=builder,
        app=app,
        mcp=mcp,
        tokens=tokens,
        principals=principals,
    )
