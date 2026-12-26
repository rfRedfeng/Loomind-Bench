"""R6.4 acceptance tests: low-token budgets (20 projects / 100 tasks / 3 agents),
controlled semantic projections, revocation isolation, compact discovery, and R4/R5 -> R6 migration drill.
"""
from __future__ import annotations

import base64
import time

from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, build_r6_workspace
from loomind_bench.core.builder import BuilderService
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.identity import Principal
from loomind_bench.core.r6_store import (
    BUDGET_CHANGES_BYTES,
    BUDGET_INDEX_BYTES,
    BUDGET_START_PACK_BYTES,
    BUDGET_UNCHANGED_BYTES,
    R6Error,
    measure_utf8_bytes,
)
from loomind_bench.semantic.documents import r6_documents


def _agent(pid: str, label: str, grants=("*",)):
    return Principal(pid, "agent", frozenset({"read", "write"}), frozenset(grants), "bearer", label)


def test_r64_low_token_budgets_20_projects_100_tasks(tmp_path):
    """Verify proposed byte budgets on 20 projects, 100 tasks, and 3 parallel agents."""
    _cfg, db, _r5, r6, owner = build_r6_workspace(tmp_path / "budgets", with_auth=True)
    a1 = _agent("agent:c1", "Codex 01")
    a2 = _agent("agent:c2", "Codex 02")
    a3 = _agent("agent:c3", "Claude Code")

    # Seed 20 projects x 5 tasks = 100 tasks
    with db._connect() as conn:
        for i in range(1, 21):
            slug = f"proj-{i:02d}"
            conn.execute(
                "INSERT OR IGNORE INTO projects(slug, name, what, domain, status, visibility, brief, doing, next, updated_at) "
                "VALUES(?,?,?,?, '进行', 'public', ?, ?, ?, '2026-12-25')",
                (slug, f"示例项目 {i:02d}", f"解决第 {i} 类协作与图像工具问题", "AI 工具",
                 f"项目 {i} 简报", f"项目 {i} 进度", f"项目 {i} 下一步"),
            )
    for i in range(1, 21):
        slug = f"proj-{i:02d}"
        graph = {
            "schema_version": 1,
            "title": f"计划 {i:02d}",
            "tasks": [
                {"id": f"T{j}", "title": f"任务 {i:02d}-{j}", "writes": [f"repo:{slug}/m{j}.ts"],
                 "outputs": [f"o{j}"], "acceptance": f"完成检查 {j}"}
                for j in range(1, 6)
            ],
            "edges": [{"from": f"T{j}", "to": f"T{j+1}", "requires": "verified", "outputs": [f"o{j}"]} for j in range(1, 5)],
        }
        draft = r6.propose_workflow(slug, "main-wf", a1, expected_revision=0, graph=graph)
        assert draft["ok"]
        assert r6.approve_draft(draft["draft_id"], owner)["ok"]
        r6.register_capability(
            slug, owner, name=f"能力{i:02d}", summary=f"双屏预览与裁切能力 {i}",
            tags=["双屏", "预览", f"p{i}"], artifact_id=f"art-{i:02d}", artifact_version="1.0",
        )

    now = time.time()
    assert r6.claim_task("proj-01", "T1", a1, workflow_id="main-wf", instance_id="s1", now_ts=now)["ok"]
    assert r6.claim_task("proj-02", "T1", a2, workflow_id="main-wf", instance_id="s2", now_ts=now + 1)["ok"]
    assert r6.claim_task("proj-03", "T1", a3, workflow_id="main-wf", instance_id="s3", now_ts=now + 2)["ok"]

    # 1. Project index first packet <= 4096 B
    index = r6.discover_projects(a1, query="双屏预览", limit=20)
    index_bytes = measure_utf8_bytes(index)
    assert index["ok"]
    assert index_bytes <= BUDGET_INDEX_BYTES, f"index={index_bytes} > {BUDGET_INDEX_BYTES}"

    # 2. Single-task start/resume pack <= 6144 B
    pack = r6.task_resume_pack("proj-01", "T1", a1, workflow_id="main-wf", instance_id="s1", now_ts=now + 5)
    pack_bytes = measure_utf8_bytes(pack)
    assert pack["ok"]
    assert pack_bytes <= BUDGET_START_PACK_BYTES, f"pack={pack_bytes} > {BUDGET_START_PACK_BYTES}"

    # 3. Unchanged delta <= 512 B
    cur_latest = r6.get_changes("proj-01", a1)["cursor"]
    unchanged = r6.get_changes("proj-01", a1, cursor=cur_latest)
    unchanged_bytes = measure_utf8_bytes(unchanged)
    assert unchanged["ok"] and unchanged["unchanged"] is True
    assert unchanged_bytes <= BUDGET_UNCHANGED_BYTES, f"unchanged={unchanged_bytes} > {BUDGET_UNCHANGED_BYTES}"

    # 4. Incremental delta <= 2048 B with pagination when events exceed budget
    for k in range(30):
        r6.progress_task("proj-01", "T1", f"进展步骤 {k}: 验证边界与回执逻辑", a1,
                         workflow_id="main-wf", instance_id="s1", now_ts=now + 10 + k)
    delta = r6.get_changes("proj-01", a1, cursor="c0", max_bytes=BUDGET_CHANGES_BYTES)
    delta_bytes = measure_utf8_bytes(delta)
    assert delta["ok"]
    assert delta_bytes <= BUDGET_CHANGES_BYTES, f"delta={delta_bytes} > {BUDGET_CHANGES_BYTES}"
    assert delta["has_more"] is True

    # Compare against legacy full status + timeline byte size (no fake token conversion)
    legacy_bytes = measure_utf8_bytes({"status": db.get_status(), "timeline": db.get_timeline(days=7)})
    assert pack_bytes < legacy_bytes or unchanged_bytes < legacy_bytes


def test_r64_controlled_projections_revocation_and_compact_discovery(tmp_path):
    out_dir = tmp_path / "proj_iso"
    cfg, db, r5, r6, owner = build_r6_workspace(out_dir, with_auth=True)
    agent = _agent("agent:codex", "Codex", grants=("*",))
    scoped = _agent("agent:scoped", "Scoped", grants=("project:ink-frame",))

    draft = r6.propose_workflow("ink-frame", "dual-display", agent, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert r6.approve_draft(draft["draft_id"], owner)["ok"]

    # Register verified artifact in secret-lab and confirm reuse link into ink-frame
    sec_art = r6.register_artifact(
        "secret-lab", owner, artifact_id="SEC-priv", label="私有报告", kind="report", version="1",
        content_base64=base64.b64encode(b"secret content").decode(), mime="text/markdown",
    )
    assert sec_art["ok"]
    prop = r6.propose_reuse(
        "secret-lab", "SEC-priv", "1", "ink-frame", owner,
        target_workflow="dual-display", target_task="F03",
        rationale="私有来源引用测试", scope="内部", limitations="无", verification="无",
    )
    assert prop["ok"]
    assert r6.review_reuse(prop["relation"]["relation_id"], "confirm", owner)["ok"]

    # project_r6_panel for scoped agent MUST redact secret-lab to "unavailable" without leaking name
    panel = r6.project_r6_panel("ink-frame", scoped)
    assert panel["ok"]
    assert len(panel["reuse_links"]) == 1
    link = panel["reuse_links"][0]
    assert link["status"] == "unavailable"
    assert link["other_project"] == ""
    assert link["other_project_name"] == "来源不可用"
    assert "secret" not in str(link).lower()

    # Artifact download denied for unauthorized scoped agent
    try:
        r6.get_artifact_download("SEC-priv", scoped)
        raise AssertionError("scoped agent must not download secret-lab artifact")
    except R6Error as exc:
        assert exc.status == 403

    # r6_documents strictly filters by allowed_projects and excludes revoked artifacts
    with db._connect() as conn:
        docs_all, _ = r6_documents(conn, {"ink-frame", "secret-lab"})
        docs_pt, _ = r6_documents(conn, {"ink-frame"})
    assert ("r6_artifacts", "SEC-priv") in docs_all
    assert ("r6_artifacts", "SEC-priv") not in docs_pt
    assert any(k[0] == "r6_tasks" and k[1].startswith("ink-frame/") for k in docs_pt)

    assert r6.revoke_artifact("secret-lab", "SEC-priv", owner, reason="撤回")["ok"]
    with db._connect() as conn:
        docs_after, _ = r6_documents(conn, {"ink-frame", "secret-lab"})
    assert ("r6_artifacts", "SEC-priv") not in docs_after

    # loomind_app(discover, view="project_compact") includes compact r6 summary
    from loomind_bench.core.page_store import PageStore
    builder = BuilderService(db, PageStore(db, out_dir / "pages"))
    compact = builder.discover(owner, view="project_compact", project_slug="ink-frame")
    assert "r6" in compact
    assert any(w["id"] == "dual-display" for w in compact["r6"]["workflows"])
    assert "loomind_workflow" in compact["r6"]["tools"]

    # Membership change immediately invalidates old cursor (409 cursor_invalidated)
    old_cur = r6.get_changes("ink-frame", owner)["cursor"]
    r5.save_member("ink-frame", {"principal_id": "human:guest", "display_name": "访客", "role": "viewer"})
    stale = r6.get_changes("ink-frame", owner, cursor=old_cur)
    assert stale["ok"] is False and stale["reason"] == "cursor_invalidated"


def test_r64_migration_drill_from_legacy_r4_r5(tmp_path):
    """Initializing R6Service over an existing R4/R5 DB preserves data & legacy locks safely."""
    from loomind_bench.config import SiteConfig
    from loomind_bench.core.r5_store import R5Store
    from loomind_bench.core.r6_collab import R6Service

    out_dir = tmp_path / "mig"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "loomind.db"
    cfg = SiteConfig(db_path=str(db_path), config_file=str(out_dir / "site.json"))
    db = LoomindDB(db_path, cfg)
    db.init_schema()
    r5 = R5Store(db, out_dir)
    r5.init_schema()

    with db._connect() as conn:
        conn.execute(
            "INSERT INTO projects(slug, name, what, status, visibility, brief, doing, next, updated_at) "
            "VALUES('legacy-p', '遗留项目', '测试迁移', '进行', 'public', '旧简报', '旧进度', '旧下一步', '2026-12-20')"
        )
        conn.execute(
            "INSERT INTO ideas(slug, title, summary, created_at, updated_at) "
            "VALUES('legacy-i', '旧想法', '旧摘要', '2026-12-20', '2026-12-20')"
        )
        # Active legacy project-level exclusive claim
        now = time.time()
        conn.execute(
            "INSERT INTO claims(slug, claimed_by, principal_id, note, claimed_at, expires_at, updated_at) "
            "VALUES('legacy-p', 'old-agent', 'agent:old', '旧独占', ?, ?, ?)",
            ("2026-12-25T10:00:00+08:00", now + 1800, "2026-12-25T10:00:00+08:00"),
        )
        # Before R6 migration, r6_documents safely returns empty without error
        empty_docs, trunc = r6_documents(conn, {"legacy-p"})
        assert empty_docs == {} and trunc is False

    # Upgrade in place with R6Service
    r6 = R6Service(db, out_dir, r5_store=r5)
    owner = Principal("human:owner", "human", frozenset({"read", "write", "admin"}), frozenset({"*"}), "session", "Owner")

    # Existing project/idea untouched
    proj = db.get_project("legacy-p")
    assert proj["brief"] == "旧简报" and proj["doing"] == "旧进度"

    # Legacy project claim blocks new R6 task claim (bidirectional mutex preserved)
    blocked = r6.claim_task("legacy-p", "T1", owner, instance_id="new-s", now_ts=time.time())
    assert blocked["ok"] is False and blocked["reason"] == "project_claimed"

    # Releasing legacy claim allows R6 task claim with zero fabricated historical hours
    db.release("legacy-p", by="old-agent", force=True)
    ok_claim = r6.claim_task("legacy-p", "T1", owner, instance_id="new-s", heartbeat_enabled=False, now_ts=time.time())
    assert ok_claim["ok"]
    assert ok_claim["run"]["display_state"] == "claimed"
    assert ok_claim["run"]["timing"]["active_seconds"] == 0
    assert ok_claim["run"]["timing"]["active_display"] == "尚未开工"
