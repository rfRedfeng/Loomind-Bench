"""Isolated, deterministic R3 A0 baseline fixtures & replay helpers."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from loomind_bench.agent.mcp import create_mcp_server
from loomind_bench.core.builder import BuilderService
from loomind_bench.core.datasets import DatasetStore
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.providers import CapabilityProviderRegistry
from loomind_bench.web.server import create_app
from tests.r2_fixtures import (
    BETA_CANARY_NAME,
    BETA_CANARY_RECORD,
    FROZEN_DATE,
    FROZEN_NOW_ISO,
    FROZEN_NOW_TS,
    FROZEN_PREV_DATE,
    FROZEN_TZ,
    WorkspaceEnv,
    build_workspace_alpha,
    build_workspace_beta,
)

LEGACY_DAILY_WORK_SPEC: Dict[str, Any] = {
    "id": "daily-work",
    "label": "每日工作",
    "purpose": "列出还没完成的任务并显示今天用了多少 Token",
    "views": [
        {
            "id": "open-tasks",
            "type": "TaskList",
            "heading": "待完成任务",
            "source": "dataset.daily_tasks",
            "default_filter": {"completed": False},
            "actions": ["create", "update", "delete"],
        },
        {
            "id": "today-tokens",
            "type": "Metric",
            "heading": "今日 Token",
            "source": "usage:projection:today_tokens",
            "actions": ["read"],
        },
    ],
    "pin_to_overview": ["today-tokens"],
}


def _rebind_env_registry(env: WorkspaceEnv, provider_registry: CapabilityProviderRegistry) -> WorkspaceEnv:
    builder = BuilderService(env.db, env.pages, provider_registry=provider_registry)
    app = create_app(env.cfg, env.db, provider_registry=provider_registry)
    mcp = create_mcp_server(env.db, env.cfg, builder=builder, provider_registry=provider_registry)
    return WorkspaceEnv(
        name=env.name,
        root=env.root,
        cfg=env.cfg,
        db=env.db,
        pages=env.pages,
        builder=builder,
        app=app,
        mcp=mcp,
        tokens=env.tokens,
        principals=env.principals,
    )


def build_r3_workspace_alpha(
    root: Path,
    *,
    provider_registry: Optional[CapabilityProviderRegistry] = None,
    publish_legacy_r2: bool = True,
) -> WorkspaceEnv:
    """Workspace 甲: 3 tasks (2 open), usage (1200 today / 2000 total), 2 same-name projects, 7 progress logs."""
    env = build_workspace_alpha(root, usage_mode="ok")
    if provider_registry is not None:
        env = _rebind_env_registry(env, provider_registry)

    ds_store = DatasetStore(env.builder.datasets_dir)
    ds_store.create_dataset({
        "id": "projects_ref",
        "label": "项目主表",
        "version": 1,
        "fields": [
            {"id": "title", "type": "text", "label": "项目名称", "role": "title", "required": True},
            {"id": "owner_ctx", "type": "text", "label": "业务上下文"},
        ],
    })
    p1 = ds_store.create(
        "projects_ref",
        {"title": "核心引擎", "owner_ctx": "项目甲 · 主工作台"},
        principal_id="seed",
        request_id="r3-proj-1",
    )
    p2 = ds_store.create(
        "projects_ref",
        {"title": "核心引擎", "owner_ctx": "项目乙 · 归档"},
        principal_id="seed",
        request_id="r3-proj-2",
    )
    ds_store.create_dataset({
        "id": "progress_log",
        "label": "项目进展日志",
        "version": 1,
        "fields": [
            {"id": "title", "type": "text", "label": "进展标题", "role": "title", "required": True},
            {"id": "project", "type": "ref", "label": "所属项目", "ref_target": "dataset.projects_ref"},
            {"id": "summary", "type": "text", "label": "摘要"},
        ],
    })
    for idx in range(1, 8):
        target_id = p1["id"] if idx <= 6 else p2["id"]
        ds_store.create(
            "progress_log",
            {
                "title": f"里程碑进展 #{idx}",
                "project": target_id,
                "summary": f"第 {idx} 条合成进展记录",
            },
            principal_id="seed",
            request_id=f"r3-prog-{idx}",
        )

    if publish_legacy_r2:
        writer = env.principals["write"]
        prev = env.builder.preview(LEGACY_DAILY_WORK_SPEC, writer)
        env.builder.publish(prev["plan_id"], "r3-a0-legacy-r2", writer)

    return env


def build_r3_workspace_beta(
    root: Path,
    *,
    provider_registry: Optional[CapabilityProviderRegistry] = None,
) -> WorkspaceEnv:
    """Workspace 乙: 2 task collections, hidden canary project, usage disabled."""
    env = build_workspace_beta(root)
    env.cfg.modules["usage"] = False
    if provider_registry is not None:
        env = _rebind_env_registry(env, provider_registry)

    ds_store = DatasetStore(env.builder.datasets_dir)
    ds_store.create_dataset({
        "id": "hidden_projects",
        "label": BETA_CANARY_NAME,
        "version": 1,
        "fields": [
            {"id": "title", "type": "text", "label": "项目", "role": "title", "required": True},
        ],
    })
    ds_store.create(
        "hidden_projects",
        {"title": BETA_CANARY_RECORD},
        principal_id="seed",
        request_id="r3-beta-hidden",
    )
    return env


def record_baseline_replay(
    label: str,
    fn: Callable[[], Dict[str, Any]],
) -> Dict[str, Any]:
    """Run a deterministic replay step and record compact UTF-8 bytes & latency (host tokens='未测')."""
    t0 = time.perf_counter()
    payload = fn()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
    compact_bytes = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return {
        "scenario": label,
        "ok": bool(payload.get("ok", True)),
        "tool_calls": 1,
        "compact_json_bytes": compact_bytes,
        "elapsed_ms": elapsed_ms,
        "host_input_tokens": "未测",
        "host_output_tokens": "未测",
        "payload": payload,
    }
