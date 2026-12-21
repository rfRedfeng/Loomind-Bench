"""R3 A0 baseline tests: Alpha/Beta workspaces, legacy R2 snapshot, and 3x deterministic replay."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from loomind_bench.core.operations import OperationService
from tests.r3_fixtures import (
    BETA_CANARY_NAME,
    BETA_CANARY_RECORD,
    FROZEN_NOW_TS,
    build_r3_workspace_alpha,
    build_r3_workspace_beta,
    record_baseline_replay,
)


def test_a0_workspaces_and_legacy_r2_baseline(tmp_path: Path):
    env_a = build_r3_workspace_alpha(tmp_path / "alpha", publish_legacy_r2=True)
    reader_a = env_a.principals["agent_ro"]

    # Legacy R2 daily-work + Overview ViewRef preserved cleanly
    ref = env_a.builder.resolve_view_ref("daily-work", "today-tokens", reader_a, now_ts=FROZEN_NOW_TS)
    assert ref["ok"] is True
    assert ref["metric"]["value"] == 1200

    ops = OperationService(env_a.db, env_a.pages, provider_registry=env_a.builder.provider_registry)
    open_tasks = ops.execute("dataset.daily_tasks", {"operation": "read", "data": {"filter": {"completed": False}}}, reader_a)
    assert len(open_tasks["data"]["records"]) == 2
    human_a = env_a.principals["human"]
    projs = ops.execute("dataset.projects_ref", {"operation": "read"}, human_a)
    assert len(projs["data"]["records"]) == 2
    assert projs["data"]["records"][0]["fields"]["title"] == projs["data"]["records"][1]["fields"]["title"] == "核心引擎"
    progs = ops.execute("dataset.progress_log", {"operation": "read"}, human_a)
    assert len(progs["data"]["records"]) == 7

    # Workspace Beta hides unauthorized canary project & disables usage
    env_b = build_r3_workspace_beta(tmp_path / "beta")
    reader_b = env_b.principals["agent_both_tasks"]
    cat_b = env_b.builder.discover(reader_b, view="catalog", now_ts=FROZEN_NOW_TS)
    serialized = str(cat_b)
    assert BETA_CANARY_NAME not in serialized
    assert BETA_CANARY_RECORD not in serialized


def test_a0_deterministic_replay_three_rounds_and_usage_toggle(tmp_path: Path):
    query_runs = []
    create_runs = []
    patch_runs = []

    for idx in range(3):
        env = build_r3_workspace_alpha(tmp_path / f"run-{idx}", publish_legacy_r2=True)
        reader = env.principals["agent_ro"]
        writer = env.principals["write"]
        ops = OperationService(env.db, env.pages, provider_registry=env.builder.provider_registry)

        with patch("loomind_bench.core.business_ops.observability.time.time", return_value=FROZEN_NOW_TS):
            q_rec = record_baseline_replay("query_today_tokens", lambda: ops.execute("usage", {"operation": "read"}, reader))
        assert q_rec["ok"] is True
        assert q_rec["host_input_tokens"] == "未测"
        assert q_rec["host_output_tokens"] == "未测"
        assert q_rec["payload"]["data"]["projections"]["today_tokens"]["value"] == 1200
        query_runs.append(q_rec)

        c_rec = record_baseline_replay(
            "create_task",
            lambda: ops.execute(
                "dataset.daily_tasks",
                {"operation": "create", "request_id": f"a0-create-{idx}", "data": {"title": "基线新增任务", "completed": False}},
                writer,
            ),
        )
        assert c_rec["ok"] is True
        create_runs.append(c_rec)

        disc = env.builder.discover(reader, app_id="daily-work", now_ts=FROZEN_NOW_TS)
        p_rec = record_baseline_replay(
            "patch_heading",
            lambda: env.builder.preview_patch(
                "daily-work",
                disc["config_revision"],
                [{"action": "update", "target": "open-tasks", "heading": "待办事项（基线）"}],
                writer,
            ),
        )
        assert p_rec["ok"] is True
        patch_runs.append(p_rec)

        # Verify disable/enable visibility diff
        env.cfg.modules["usage"] = False
        cat_disabled = env.builder.discover(reader, view="catalog", kind="projection", now_ts=FROZEN_NOW_TS)
        assert all(c["availability"]["status"] == "capability_unavailable" for c in cat_disabled["capabilities"])
        env.cfg.modules["usage"] = True
        cat_enabled = env.builder.discover(reader, view="catalog", kind="projection", now_ts=FROZEN_NOW_TS)
        assert all(c["availability"]["status"] == "ready" for c in cat_enabled["capabilities"])

    # Compact JSON bytes stay deterministic across 3 runs
    assert len({r["compact_json_bytes"] for r in query_runs}) == 1
