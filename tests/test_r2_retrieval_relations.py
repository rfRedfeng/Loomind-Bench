"""R2b acceptance tests: B1 compact read/section/continuation & B2 one-hop relations."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.config import AgentCredential, AuthConfig, load_config
from loomind_bench.core.context_snapshot import ContextAccessError, build_context
from loomind_bench.core.datasets import DatasetError, DatasetStore
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_token
from loomind_bench.core.page_store import PageStore
from loomind_bench.sdk import Client, OperationError
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _unwrap_mcp(result):
    if isinstance(result, tuple):
        return result[1]["result"]
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[0].text)


def _utf8_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _make_long_doc(idx: int, *, include_keyword: bool) -> str:
    filler_a = "这是用于测试长文精简读取与按需分段读回的合成填充段落。" * 120  # ~3000 Chinese chars
    filler_b = "系统运行保持确定性校验与版本控制不依赖模型推理。" * 125  # ~3000 Chinese chars
    kw_line = "本节重点讨论量子纠错阈值在表面码下的实验边界与容错门开销。" if include_keyword else "本节讨论常规存储布局与文件事务恢复。"
    return (
        f"# 文档 {idx} 概述\n\n{filler_a}\n\n"
        f"## 实验结果与分析\n\n{kw_line}\n\n{filler_b}\n\n"
        f"## 结论\n\n第 {idx} 篇结论摘要。\n"
    )


def _setup_r2b(tmp_path: Path):
    cfg = load_config(str(ROOT / "examples/demo/site.json"))
    cfg.config_file = str(tmp_path / "site.json")
    cfg.db_path = str(tmp_path / "workspace.sqlite")
    cfg.semantic_search.enabled = False
    cfg.auth = AuthConfig(
        enabled=True,
        user_token="human-tok",
        read_token="read-tok",
        write_token="write-tok",
        agents={
            "agent_all": AgentCredential(
                token="agent-all-tok",
                role="read",
                resources=["dataset.docs_repo", "dataset.projects_ref", "dataset.progress_log", "dataset.project_tasks"],
            ),
            "agent_no_progress": AgentCredential(
                token="agent-noprog-tok",
                role="read",
                resources=["dataset.projects_ref", "dataset.project_tasks"],
            ),
            "agent_proj_only": AgentCredential(
                token="agent-proj-tok",
                role="read",
                resources=["dataset.projects_ref"],
            ),
            "agent_wo": AgentCredential(
                token="agent-wo-tok",
                role="write_only",
                resources=["dataset.projects_ref"],
            ),
        },
    )
    bus = EventBus()
    db = LoomindDB(cfg.db_path, cfg, event_bus=bus)
    pages = PageStore(db, tmp_path / "pages")
    ds_store = DatasetStore(tmp_path / "datasets")

    # 1. Documents dataset: 5 synthetic 6000+ Chinese char docs
    ds_store.create_dataset({
        "id": "docs_repo",
        "label": "技术文档库",
        "storage_kind": "documents",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "body", "type": "markdown", "role": "body"},
        ],
    })
    for i in range(1, 6):
        ds_store.create(
            "docs_repo",
            {"title": f"研究笔记 {i}", "body": _make_long_doc(i, include_keyword=(i in (2, 4)))},
            principal_id="seed",
            request_id=f"doc-{i}",
        )

    # 2. Projects dataset (2 same-named projects for disambiguation)
    ds_store.create_dataset({
        "id": "projects_ref",
        "label": "项目清单",
        "storage_kind": "records",
        "fields": [
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "code", "type": "text", "required": True},
        ],
    })
    p1 = ds_store.create("projects_ref", {"title": "核心重构项目", "code": "ALPHA-01"}, principal_id="seed", request_id="p1")
    p2 = ds_store.create("projects_ref", {"title": "核心重构项目", "code": "BETA-02"}, principal_id="seed", request_id="p2")

    # 3. Progress append_log referencing projects_ref
    ds_store.create_dataset({
        "id": "progress_log",
        "label": "项目进展日志",
        "storage_kind": "append_log",
        "fields": [
            {"id": "project_id", "type": "ref", "role": "parent_ref", "ref_target": "dataset.projects_ref", "required": True},
            {"id": "title", "type": "text", "role": "title", "required": True},
        ],
    })
    for i in range(1, 8):
        ds_store.create(
            "progress_log",
            {"project_id": p1["id"], "title": f"ALPHA 进展第 {i} 条"},
            principal_id="seed",
            request_id=f"prog-a-{i}",
        )
    ds_store.create(
        "progress_log",
        {"project_id": p2["id"], "title": "BETA 进展隔离记录"},
        principal_id="seed",
        request_id="prog-b-1",
    )

    # 4. Project tasks referencing projects_ref (with completed boolean role)
    ds_store.create_dataset({
        "id": "project_tasks",
        "label": "项目任务",
        "storage_kind": "records",
        "fields": [
            {"id": "project_id", "type": "ref", "role": "parent_ref", "ref_target": "dataset.projects_ref", "required": True},
            {"id": "title", "type": "text", "role": "title", "required": True},
            {"id": "completed", "type": "boolean", "role": "completed", "default": False},
        ],
    })
    ds_store.create("project_tasks", {"project_id": p1["id"], "title": "已完成任务", "completed": True}, principal_id="seed", request_id="t1")
    for i in range(1, 4):
        ds_store.create("project_tasks", {"project_id": p1["id"], "title": f"ALPHA 未完成任务 {i}", "completed": False}, principal_id="seed", request_id=f"t-open-{i}")
    ds_store.create("project_tasks", {"project_id": p2["id"], "title": "BETA 专属任务", "completed": False}, principal_id="seed", request_id="t-b-1")

    app = create_app(cfg, db)
    mcp = create_mcp_server(db, cfg)
    return cfg, db, pages, ds_store, app, mcp, p1["id"], p2["id"]


# ── B1: Compact read, bounded snippets, section & full readback ───────────────


def test_b1_five_6000char_docs_compact_vs_legacy_and_section_readback(tmp_path: Path):
    _, _, _, ds_store, _, _, _, _ = _setup_r2b(tmp_path)

    legacy = ds_store.read("docs_repo", q="量子纠错阈值")
    compact = ds_store.read("docs_repo", q="量子纠错阈值", view="compact", snippet_chars=120)

    legacy_ids = [r["id"] for r in legacy["data"]["records"]]
    compact_ids = [r["id"] for r in compact["data"]["records"]]
    assert legacy_ids == compact_ids == ["rec-0002", "rec-0004"]

    legacy_bytes = _utf8_bytes(legacy)
    compact_bytes = _utf8_bytes(compact)
    assert legacy_bytes > 30000
    assert compact_bytes < legacy_bytes * 0.2

    first = compact["data"]["records"][0]
    assert first["snippet_match"] is True
    assert "量子纠错阈值" in first["snippet"]
    assert first["snippet_heading"] == "实验结果与分析"
    assert first["body_length"] > 6000
    assert first["truncated"] is True
    assert "body" not in first["fields"]

    # On-demand section readback (only targeted section, not other sections)
    sec = ds_store.read("docs_repo", record_id="rec-0002", section="实验结果与分析")
    assert "量子纠错阈值" in sec["data"]["section_content"]
    assert "第 2 篇结论摘要" not in sec["data"]["section_content"]

    # On-demand full readback preserves full body & revision
    full = ds_store.read("docs_repo", record_id="rec-0002")
    assert len(full["data"]["fields"]["body"]) > 6000
    assert full["revision"] == 1
    assert full["data"]["body_sha256"]


def test_b1_continuation_with_deleted_and_added_records(tmp_path: Path):
    _, _, _, ds_store, _, _, _, _ = _setup_r2b(tmp_path)

    page1 = ds_store.read("docs_repo", view="compact", limit=2)
    assert [r["id"] for r in page1["data"]["records"]] == ["rec-0001", "rec-0002"]
    assert page1["data"]["has_more"] is True
    cont = page1["data"]["continuation"]
    assert cont["after_id"] == "rec-0002"
    rev1 = cont["dataset_revision"]

    # Delete cursor record rec-0002 and earlier rec-0001, plus add rec-0006
    ds_store.delete("docs_repo", "rec-0001", 1, principal_id="seed", request_id="del-1")
    ds_store.delete("docs_repo", "rec-0002", 1, principal_id="seed", request_id="del-2")
    ds_store.create(
        "docs_repo",
        {"title": "研究笔记 6", "body": _make_long_doc(6, include_keyword=False)},
        principal_id="seed",
        request_id="doc-6",
    )

    page2 = ds_store.read(
        "docs_repo",
        view="compact",
        after_id=cont["after_id"],
        limit=2,
        expected_dataset_revision=rev1,
    )
    assert page2["revision_changed"] is True
    assert [r["id"] for r in page2["data"]["records"]] == ["rec-0003", "rec-0004"]

    page3 = ds_store.read(
        "docs_repo",
        view="compact",
        after_id=page2["data"]["continuation"]["after_id"],
        limit=2,
    )
    assert [r["id"] for r in page3["data"]["records"]] == ["rec-0005", "rec-0006"]
    assert page3["data"]["has_more"] is False

    # Deleted record is 404 on direct readback
    with pytest.raises(DatasetError) as exc:
        ds_store.read("docs_repo", record_id="rec-0002")
    assert exc.value.status == 404

    with pytest.raises(DatasetError) as insufficient:
        ds_store.read("docs_repo", view="compact", max_bytes=512, snippet_chars=1000)
    assert insufficient.value.reason == "budget_too_small"
    assert insufficient.value.details["min_bytes"] > 512

    # Byte-budget truncation
    tiny = ds_store.read("docs_repo", view="compact", limit=5, max_bytes=900)
    assert tiny["data"]["truncated"] is True
    assert tiny["data"]["continuation"]["after_id"] == "rec-0003"
    assert len(json.dumps(tiny, ensure_ascii=False, separators=(",", ":")).encode()) <= 900


# ── B2: Disambiguation, one-hop relations, revocation & cross-entry parity ───


def test_b2_project_disambiguation_recent_5_progress_and_incomplete_tasks(tmp_path: Path):
    cfg, db, pages, ds_store, app, mcp, p1_id, p2_id = _setup_r2b(tmp_path)
    p_all = principal_for_token("agent-all-tok", cfg, "bearer")
    assert p_all is not None

    # 1. Search by same project name -> returns 2 disambiguatable records
    matches = ds_store.read("projects_ref", q="核心重构项目", view="compact")
    assert [r["fields"]["code"] for r in matches["data"]["records"]] == ["ALPHA-01", "BETA-02"]

    # 2. Calling relations without id is rejected (422)
    async def exercise():
        headers_all = {"Authorization": "Bearer agent-all-tok"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            bad = await client.post("/api/v1/data/dataset.projects_ref/operations", headers=headers_all, json={"operation": "relations"})
            assert bad.status_code == 422

            # 3. Expand selected p1_id: 5 most recent progress entries + incomplete task count
            rel_resp = await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                params={"limit_per_relation": 5},
                headers=headers_all,
            )
            assert rel_resp.status_code == 200
            small = await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                params={"max_bytes": 512}, headers=headers_all,
            )
            assert small.status_code == 422
            assert "budget_too_small" in small.text
            rel = rel_resp.json()
            assert rel["id"] == p1_id
            rev_by_res = {r["resource"]: r for r in rel["reverse"]}
            assert set(rev_by_res) == {"dataset.progress_log", "dataset.project_tasks"}

            prog = rev_by_res["dataset.progress_log"]
            assert prog["total_count"] == 7
            assert prog["returned_count"] == 5
            assert prog["has_more"] is True
            assert [r["title"] for r in prog["records"]] == [
                "ALPHA 进展第 7 条",
                "ALPHA 进展第 6 条",
                "ALPHA 进展第 5 条",
                "ALPHA 进展第 4 条",
                "ALPHA 进展第 3 条",
            ]
            assert all("BETA" not in r["title"] for r in prog["records"])

            # Continuation fetches remaining 2 progress entries
            cont = prog["continuation"]
            prog2 = (await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                params={"target_resources": "dataset.progress_log", "limit_per_relation": 5, "after_id": cont["after_id"]},
                headers=headers_all,
            )).json()["reverse"][0]
            assert [r["title"] for r in prog2["records"]] == ["ALPHA 进展第 2 条", "ALPHA 进展第 1 条"]
            assert prog2["has_more"] is False

            tasks = rev_by_res["dataset.project_tasks"]
            assert tasks["aggregates"] == {"total": 4, "completed_count": 1, "incomplete_count": 3}

            # 4. Forward relation from task -> project
            t_rel = (await client.get(
                "/api/v1/data/dataset.project_tasks/records/rec-0001/relations",
                params={"direction": "forward"},
                headers=headers_all,
            )).json()
            assert len(t_rel["forward"]) == 1
            assert t_rel["forward"][0]["target_resource"] == "dataset.projects_ref"
            assert t_rel["forward"][0]["target_id"] == p1_id

            # 5. depth=2 rejected (422)
            assert (await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                params={"depth": 2},
                headers=headers_all,
            )).status_code == 422

            # 6. MCP parity
            tok = auth_principal_var.set(p_all)
            try:
                mcp_rel = _unwrap_mcp(await mcp.call_tool("loomind_data", {
                    "resource_id": "dataset.projects_ref",
                    "operation": "relations",
                    "id": p1_id,
                    "data": {"limit_per_relation": 5},
                }))
                assert mcp_rel["reverse"][0]["total_count"] == rel["reverse"][0]["total_count"]
            finally:
                auth_principal_var.reset(tok)

    asyncio.run(exercise())


def test_b2_revocation_hides_counts_and_content_and_write_only_rejected(tmp_path: Path):
    cfg, db, pages, _, app, _, p1_id, _ = _setup_r2b(tmp_path)
    p_no_prog = principal_for_token("agent-noprog-tok", cfg, "bearer")
    p_proj_only = principal_for_token("agent-proj-tok", cfg, "bearer")
    p_wo = principal_for_token("agent-wo-tok", cfg, "bearer")
    assert p_no_prog and p_proj_only and p_wo

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            # No progress_log grant -> progress_log name, count, and content completely omitted
            r1 = (await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                headers={"Authorization": "Bearer agent-noprog-tok"},
            )).json()
            assert [r["resource"] for r in r1["reverse"]] == ["dataset.project_tasks"]
            assert "progress_log" not in json.dumps(r1)
            assert "ALPHA 进展" not in json.dumps(r1, ensure_ascii=False)

            # Project-only grant -> zero reverse relations leaked
            r2 = (await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                headers={"Authorization": "Bearer agent-proj-tok"},
            )).json()
            assert r2["reverse"] == []
            assert "ALPHA 未完成任务" not in json.dumps(r2, ensure_ascii=False)

            # Revoked project access -> 403
            r3 = await client.get(
                f"/api/v1/data/dataset.docs_repo/records/rec-0001/relations",
                headers={"Authorization": "Bearer agent-proj-tok"},
            )
            assert r3.status_code == 403

            # write_only rejected on both GET and POST relations
            assert (await client.get(
                f"/api/v1/data/dataset.projects_ref/records/{p1_id}/relations",
                headers={"Authorization": "Bearer agent-wo-tok"},
            )).status_code == 403
            assert (await client.post(
                "/api/v1/data/dataset.projects_ref/operations",
                headers={"Authorization": "Bearer agent-wo-tok"},
                json={"operation": "relations", "id": p1_id},
            )).status_code == 403

    asyncio.run(exercise())

    # context_snapshot summary mode on docs_repo returns bounded snippet, not full body
    ctx = build_context(db, pages, p_no_prog if False else principal_for_token("agent-all-tok", cfg, "bearer"), mode="summary", resource_id="dataset.docs_repo", limit=2)
    serialized_ctx = json.dumps(ctx, ensure_ascii=False)
    assert "技术文档库" not in serialized_ctx or "这是用于测试长文精简读取" in serialized_ctx
    assert len(serialized_ctx) < 5000

    with pytest.raises(ContextAccessError) as c_exc:
        build_context(db, pages, p_proj_only, mode="summary", resource_id="dataset.docs_repo")
    assert c_exc.value.status == 403

    # SDK parity check
    def _sdk_urlopen(req, timeout=15.0):
        async def _send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                return await client.request(
                    req.get_method(),
                    req.full_url.replace("http://localhost", ""),
                    headers=dict(req.header_items()),
                    content=req.data,
                )
        resp = asyncio.run(_send())
        if resp.status_code >= 400:
            from urllib.error import HTTPError
            raise HTTPError(req.full_url, resp.status_code, resp.reason_phrase, resp.headers, io.BytesIO(resp.content))
        class _R:
            status = resp.status_code
            def read(self): return resp.content
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _R()

    with patch("loomind_bench.sdk.urlopen", side_effect=_sdk_urlopen):
        sdk = Client("http://localhost", "agent-all-tok")
        sdk_compact = sdk.data.read("dataset.docs_repo", q="量子纠错阈值", view="compact")
        assert [r["id"] for r in sdk_compact["data"]["records"]] == ["rec-0002", "rec-0004"]
        sdk_rel = sdk.data.relations("dataset.projects_ref", p1_id, limit_per_relation=5)
        assert len(sdk_rel["reverse"]) == 2
        wo_sdk = Client("http://localhost", "agent-wo-tok")
        with pytest.raises(OperationError) as sdk_exc:
            wo_sdk.data.relations("dataset.projects_ref", p1_id)
        assert sdk_exc.value.status == 403
