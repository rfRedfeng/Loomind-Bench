"""R3 C1 tests: git tracker natural-day aggregation, provider integration, and security boundaries."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict
from zoneinfo import ZoneInfo

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var
from loomind_bench.core.builder import BuilderError
from loomind_bench.core.identity import Principal
from loomind_bench.core.operations import OperationService
from loomind_bench.core.providers import default_provider_registry
from tests.r2_fixtures import FROZEN_NOW_ISO, FROZEN_NOW_TS, ROOT
from tests.r3_fixtures import build_r3_workspace_alpha


def _load_collector():
    spec = importlib.util.spec_from_file_location("git_col_under_test", str(ROOT / "plugins" / "git-tracker" / "collector.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["git_col_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


GIT_COL = _load_collector()


def _git(repo: Path, *args: str, env_extra: Dict[str, str] | None = None) -> str:
    env = {**os.environ, **(env_extra or {})}
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True)
    return res.stdout


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    _git(path, "checkout", "-q", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")
    return path


def _commit_at(repo: Path, when: datetime, subject: str) -> None:
    stamp = when.isoformat()
    env = {
        "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp,
        "GIT_AUTHOR_NAME": "Test User", "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User", "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    _git(repo, "commit", "-q", "--allow-empty", "-m", subject, env_extra=env)


TZ = ZoneInfo("Asia/Shanghai")
FIXED_NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=TZ)


def _make_main_repo(path: Path) -> Path:
    repo = _init_repo(path)
    # Yesterday: 3 commits including the last second before midnight.
    for stamp, msg in (
        (datetime(2026, 12, 20, 8, 0, tzinfo=TZ), "yesterday early"),
        (datetime(2026, 12, 20, 15, 0, tzinfo=TZ), "yesterday mid"),
        (datetime(2026, 12, 20, 23, 59, 59, tzinfo=TZ), "yesterday last second"),
    ):
        _commit_at(repo, stamp, msg)
    # Today: 15 commits including exact midnight and the last second of the day.
    _commit_at(repo, datetime(2026, 12, 21, 0, 0, 0, tzinfo=TZ), "today midnight")
    for idx in range(1, 14):
        _commit_at(repo, datetime(2026, 12, 21, idx, 0, 0, tzinfo=TZ), f"today commit {idx}")
    _commit_at(repo, datetime(2026, 12, 21, 23, 59, 59, tzinfo=TZ), "today last second")
    return repo


def _git_payload(projects: Dict[str, Any]) -> Dict[str, Any]:
    return {"generated_at": FROZEN_NOW_ISO, "timezone": "Asia/Shanghai", "projects": projects}


def test_c1_collector_natural_day_aggregation_and_edge_fixtures(tmp_path: Path):
    repo = _make_main_repo(tmp_path / "repo-main")
    block = GIT_COL.collect_repo({"slug": "atlas-core", "mode": "local", "path": str(repo)}, default_timezone="Asia/Shanghai", now=FIXED_NOW)
    metric = block["commits_today"]
    assert block["is_repo"] is True
    assert metric["status"] == "ready" and metric["reason"] == "ok"
    assert metric["value"] == 15
    assert metric["unit"] == "commits" and metric["time_window"] == "today"
    assert metric["timezone"] == "Asia/Shanghai" and metric["date"] == "2026-12-21"
    assert metric["branch"] == "main"
    # Old snapshot fields are preserved.
    assert block["commits_30d"] == 18 and len(block["commits"]) == 12
    # The metric itself carries no paths, remote credentials, author emails, or commit body.
    serialized_metric = json.dumps(metric, ensure_ascii=False)
    assert str(repo) not in serialized_metric
    assert "test@example.com" not in serialized_metric
    assert "today commit" not in serialized_metric and "yesterday" not in serialized_metric
    assert "path" not in metric and "remote" not in metric and "s" not in metric

    # Branch selection: explicit branch is honored; missing branch is unavailable (not zero).
    other_branch = GIT_COL.collect_repo({"slug": "atlas-core", "mode": "local", "path": str(repo), "branch": "missing"}, default_timezone="Asia/Shanghai", now=FIXED_NOW)
    assert other_branch["commits_today"]["status"] == "data_unavailable"
    assert other_branch["commits_today"]["reason"] == "no_branch"
    assert other_branch["commits_today"]["value"] is None

    # True zero when the repo is valid and the day is empty.
    zero_repo = _init_repo(tmp_path / "repo-zero")
    _commit_at(zero_repo, datetime(2026, 12, 20, 10, 0, tzinfo=TZ), "yesterday only")
    zero_block = GIT_COL.collect_repo({"slug": "zero-repo", "mode": "local", "path": str(zero_repo)}, default_timezone="Asia/Shanghai", now=FIXED_NOW)
    assert zero_block["commits_today"]["status"] == "ready"
    assert zero_block["commits_today"]["value"] == 0
    assert zero_block["commits_today"]["value"] != None  # noqa: E711

    # Empty repo / missing repo / invalid timezone are distinct unavailable states.
    empty_repo = _init_repo(tmp_path / "repo-empty")
    empty_block = GIT_COL.collect_repo({"slug": "empty", "mode": "local", "path": str(empty_repo)}, default_timezone="Asia/Shanghai", now=FIXED_NOW)
    assert empty_block["commits_today"]["status"] == "data_unavailable"
    assert empty_block["commits_today"]["reason"] == "empty_repository"
    assert empty_block["commits_today"]["value"] is None
    missing_block = GIT_COL.collect_repo({"slug": "missing", "mode": "local", "path": str(tmp_path / "nope")}, default_timezone="Asia/Shanghai", now=FIXED_NOW)
    assert missing_block["commits_today"]["status"] == "data_unavailable"
    assert missing_block["commits_today"]["reason"] == "repo_unavailable"
    assert missing_block["commits_today"]["value"] is None
    bad_tz = GIT_COL.collect_repo({"slug": "atlas-core", "mode": "local", "path": str(repo)}, default_timezone="Not/AZone", now=FIXED_NOW)
    assert bad_tz["commits_today"]["status"] == "data_unavailable"
    assert bad_tz["commits_today"]["reason"] == "invalid_timezone"
    assert bad_tz["commits_today"]["value"] is None


def _ingest_git(env, payload: Dict[str, Any], *, report_id: str = "git-c1-1", status: str = "ok", now_ts: float = FROZEN_NOW_TS):
    if env.db.get_plugin_data("git-tracker") is None:
        env.db.register_plugin("git-tracker", {
            "name": "Git Tracker", "heartbeat_timeout_seconds": 3600, "stale_after_seconds": 86400,
            "sources": [{"id": "git-tracker", "name": "git-tracker snapshot"}],
        }, now_ts=now_ts)
    env.db.ingest_plugin("git-tracker", payload, status=status, report_id=report_id,
                         collected_at=FROZEN_NOW_ISO, data_at=FROZEN_NOW_ISO, now_ts=now_ts)


def _metric_entry(value: int, **overrides: Any) -> Dict[str, Any]:
    entry = {
        "status": "ready", "reason": "ok", "value": value, "unit": "commits", "time_window": "today",
        "timezone": "Asia/Shanghai", "date": "2026-12-21", "branch": "main",
        "commit_time": "committer", "reachable_scope": "branch",
    }
    entry.update(overrides)
    return entry


def test_c1_git_provider_builder_viewref_http_mcp_and_auth(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, provider_registry=default_provider_registry(), publish_legacy_r2=True)
    payload = _git_payload({
        "atlas-core": {"is_repo": True, "branch": "main", "commits_today": _metric_entry(15)},
        "other-repo": {"is_repo": True, "branch": "main", "commits_today": _metric_entry(4)},
    })
    _ingest_git(env, payload)
    # Duplicate report_id and re-ingest do not accumulate.
    _ingest_git(env, payload, report_id="git-c1-1")
    _ingest_git(env, payload, report_id="git-c1-2")

    reader = Principal("agent:git-reader", "agent", frozenset({"read"}), frozenset({"git.atlas-core"}), "bearer")
    writer = Principal("agent:git-writer", "agent", frozenset({"read", "write"}), frozenset({"git.atlas-core", "page:overview"}), "bearer")
    catalog = env.builder.discover(reader, view="catalog", plugin_id="git-tracker", now_ts=FROZEN_NOW_TS)
    assert catalog["returned_count"] == 1
    cap = catalog["capabilities"][0]
    assert cap["capability_id"] == "git-tracker:projection:commits_today.atlas-core"
    assert cap["unit"] == "commits" and cap["time_window"] == "today"
    assert cap["availability"]["status"] == "ready"
    assert "other-repo" not in json.dumps(catalog, ensure_ascii=False)
    empty_reader = Principal("agent:no-git", "agent", frozenset({"read"}), frozenset(), "bearer")
    empty_cat = env.builder.discover(empty_reader, view="catalog", plugin_id="git-tracker", now_ts=FROZEN_NOW_TS)
    assert empty_cat["returned_count"] == 0 and "atlas-core" not in json.dumps(empty_cat)

    spec = {
        "id": "git-app", "label": "Git 动态", "route": "/git-app", "purpose": "今日提交数",
        "views": [
            {"id": "today-commits", "type": "Metric", "heading": "今日提交", "source": "git.atlas-core", "actions": ["read"]},
        ],
        "pin_to_overview": ["today-commits"],
    }
    preview = env.builder.preview(spec, writer)
    assert preview["ok"] is True
    caps = {c["view_id"]: c for c in preview["reused_capabilities"]}
    assert caps["today-commits"]["capability_id"] == "git-tracker:projection:commits_today.atlas-core"
    assert caps["today-commits"]["unit"] == "commits"
    assert caps["today-commits"]["time_window"] == "today"
    assert caps["today-commits"]["scope"] == "repository"
    assert caps["today-commits"]["timezone"] == "Asia/Shanghai"
    assert caps["today-commits"]["params"] == {}
    # Realtime snapshot update after preview (same branch/timezone) does not invalidate contract digest.
    payload2 = _git_payload({
        "atlas-core": {"is_repo": True, "branch": "main", "commits_today": _metric_entry(17)},
        "other-repo": {"is_repo": True, "branch": "main", "commits_today": _metric_entry(4)},
    })
    _ingest_git(env, payload2, report_id="git-c1-3")
    pub = env.builder.publish(preview["plan_id"], "c1-git-pub", writer)
    assert pub["ok"] is True
    vref = env.builder.resolve_view_ref("git-app", "today-commits", reader, now_ts=FROZEN_NOW_TS)
    assert vref["metric"]["value"] == 17 and vref["metric"]["unit"] == "commits"
    assert vref["metric"]["status"] == "ready" and vref["metric"]["time_window"] == "today"
    assert vref["capability_id"] == "git-tracker:projection:commits_today.atlas-core"
    page_doc = json.loads((env.pages.pages_dir / "git-app" / "page.json").read_text(encoding="utf-8"))
    props = next(c["props"] for c in page_doc["components"] if c["id"] == "today-commits")
    assert props["providerResource"] == "git.atlas-core" and props["sourceLabel"] == "Git 提交"
    # Unauthorized repo is rejected for writer without grant.
    with pytest.raises(BuilderError) as denied:
        env.builder.preview({**spec, "id": "git-other2", "route": "/git-other2", "views": [{"id": "x", "type": "Metric", "source": "git.other-repo", "actions": ["read"]}]}, writer)
    assert denied.value.status == 403

    # Single capability read through OperationService/HTTP/MCP/SDK.
    ops = OperationService(env.db, env.pages, provider_registry=env.builder.provider_registry)
    res = ops.execute("git.atlas-core", {"operation": "read", "data": {"capability_id": "git-tracker:projection:commits_today.atlas-core"}}, reader)
    assert res["ok"] is True and res["data"]["value"] == 17
    assert res["data"]["unit"] == "commits" and "raw" not in res["data"]
    no_grant = ops.execute("git.atlas-core", {"operation": "read"}, empty_reader)
    assert no_grant["ok"] is False and no_grant["status"] == 403

    async def exercise():
        headers = {"Authorization": "Bearer " + env.tokens["write"]}
        scope = Principal("agent:git-http", "agent", frozenset({"read"}), frozenset({"git.atlas-core"}), "bearer")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://localhost") as client:
            http_read = await client.get("/api/v1/data/git.atlas-core", params={"capability_id": "git-tracker:projection:commits_today.atlas-core"}, headers={"Authorization": "Bearer " + "latency"})
            assert http_read.status_code == 401
            # Use in-process MCP principal binding for a scoped reader token via agents? Simpler: write token has wildcard read.
            http_ok = await client.get("/api/v1/data/git.atlas-core", params={"capability_id": "git-tracker:projection:commits_today.atlas-core"}, headers=headers)
            assert http_ok.status_code == 200
            assert http_ok.json()["data"]["value"] == 17
            http_selector = await client.get("/api/v1/data/git.atlas-core", headers=headers)
            assert http_selector.status_code == 200 and http_selector.json()["data"]["value"] == 17
            assert http_selector.json()["data"]["timezone"] == "Asia/Shanghai"
        tok = auth_principal_var.set(reader)
        try:
            raw_mcp = await env.mcp.call_tool("loomind_data", {"resource_id": "git.atlas-core", "operation": "read", "capability_id": "git-tracker:projection:commits_today.atlas-core"})
        finally:
            auth_principal_var.reset(tok)
        content = raw_mcp[1]["result"] if isinstance(raw_mcp, tuple) else json.loads(raw_mcp.content[0].text)
        assert content["data"]["value"] == 17 and content["data"]["unit"] == "commits"
        tok = auth_principal_var.set(scope)
        try:
            other = await env.mcp.call_tool("loomind_data", {"resource_id": "git.other-repo", "operation": "read"})
        finally:
            auth_principal_var.reset(tok)
        other_payload = other[1]["result"] if isinstance(other, tuple) else json.loads(other.content[0].text)
        assert other_payload["ok"] is False and other_payload["status"] == 403
    asyncio.run(exercise())

    # Disable/recover and revoke are reflected on the view ref; no silent fallback.
    env.builder.provider_registry.disable("git-tracker")
    disabled = env.builder.resolve_view_ref("git-app", "today-commits", reader, now_ts=FROZEN_NOW_TS)
    assert disabled["metric"]["status"] == "capability_unavailable" and disabled["metric"]["reason"] == "disabled"
    assert disabled["metric"]["value"] is None
    env.builder.provider_registry.enable("git-tracker")
    restored = env.builder.resolve_view_ref("git-app", "today-commits", reader, now_ts=FROZEN_NOW_TS)
    assert restored["metric"]["value"] == 17
    revoked = Principal("agent:git-revoked", "agent", frozenset({"read"}), frozenset(), "bearer")
    with pytest.raises(BuilderError) as rev_exc:
        env.builder.resolve_view_ref("git-app", "today-commits", revoked, now_ts=FROZEN_NOW_TS)
    assert rev_exc.value.status == 403


def test_c1_old_snapshot_is_unavailable_not_zero(tmp_path: Path):
    env = build_r3_workspace_alpha(tmp_path, provider_registry=default_provider_registry(), publish_legacy_r2=False)
    old_payload = _git_payload({
        "atlas-core": {"is_repo": True, "branch": "main", "commits": [], "commits_30d": 0},
    })
    _ingest_git(env, old_payload, report_id="git-old-1")
    writer = env.principals["write"]
    reader = env.principals["agent_ro"]
    git_reader = Principal("agent:git-old", "agent", frozenset({"read"}), frozenset({"git.atlas-core"}), "bearer")
    catalog = env.builder.discover(git_reader, view="catalog", plugin_id="git-tracker", now_ts=FROZEN_NOW_TS)
    assert catalog["returned_count"] == 1
    assert catalog["capabilities"][0]["availability"]["status"] == "data_unavailable"
    assert catalog["capabilities"][0]["availability"]["reason"] == "missing_today_metric"
    spec = {"id": "git-old-app", "label": "旧快照", "route": "/git-old-app", "views": [
        {"id": "today", "type": "Metric", "heading": "今日提交", "capability_id": "git-tracker:projection:commits_today.atlas-core", "actions": ["read"]},
    ]}
    plan = env.builder.preview(spec, writer)
    assert plan["warnings"]
    env.builder.publish(plan["plan_id"], "git-old-pub", writer)
    ref = env.builder.resolve_view_ref("git-old-app", "today", git_reader, now_ts=FROZEN_NOW_TS)
    assert ref["metric"]["status"] == "data_unavailable"
    assert ref["metric"]["reason"] == "missing_today_metric"
    assert ref["metric"]["value"] is None and ref["metric"]["value_is_zero"] is False

    # A later new-format snapshot recovers to the real value.
    _ingest_git(env, _git_payload({"atlas-core": {"is_repo": True, "branch": "main", "commits_today": _metric_entry(15)}}), report_id="git-new-1")
    recovered = env.builder.resolve_view_ref("git-old-app", "today", git_reader, now_ts=FROZEN_NOW_TS)
    assert recovered["metric"]["status"] == "ready" and recovered["metric"]["value"] == 15
