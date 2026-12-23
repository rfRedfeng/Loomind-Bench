#!/usr/bin/env python3
"""Deterministic R4.1 dual-session collaboration replay.

The script builds a temporary synthetic workspace, then drives four separate
HTTP clients (agents and the human owner) through the public API:

1. Session 1 discovers the organization, synchronizes one candidate and
   verifies idempotent retry / conflict boundaries.
2. The human owner flags/notes/unflags feedback, updates the organization and
   verifies stale writes and cross-project bindings are rejected.
3. Session 2 starts from a fresh client with no shared in-memory history and
   locates records only through public discovery + annotation readback.
4. Read-only / data-only agents verify least-privilege boundaries.

No model calls are made, no internal IDs are passed from Session 1 to Session
2, and tokens / request bodies / restricted content are never written to the
trace. Run:

    PYTHONPATH=. python examples/r4/dual_session.py \
        --output docs/acceptance/r4/dual_session_report.json
"""
from __future__ import annotations

import argparse
import json
import logging
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi.testclient import TestClient

from examples.r4.r4_workspace import (
    CANARY,
    TOKENS,
    build_workspace,
    read_asset,
)
from loomind_bench.web.server import create_app

SECRETS = tuple(TOKENS.values()) + (CANARY, "R4_FOREIGN_CANARY")


@dataclass
class Session:
    key: str
    actor: str
    role: str
    client: TestClient
    headers: Dict[str, str] = field(default_factory=dict)
    calls: int = 0
    response_bytes: int = 0


class Replay:
    def __init__(self, cfg: Any, stack: ExitStack) -> None:
        self.cfg = cfg
        self.stack = stack
        self.sessions: Dict[str, Session] = {}
        self.steps: List[Dict[str, Any]] = []

    def add_session(
        self,
        key: str,
        actor: str,
        role: str,
        token: str,
        *,
        human_login: bool = False,
    ) -> Session:
        client = self.stack.enter_context(TestClient(create_app(config=self.cfg)))
        if human_login:
            response = client.post("/api/v1/login", json={"token": token})
            if response.status_code != 200:
                raise AssertionError(f"login failed for {key}: {response.text[:200]}")
            session = Session(key, actor, role, client, headers={"X-Loomind-CSRF": "1"})
            self.steps.append({
                "seq": len(self.steps) + 1,
                "session": key,
                "actor": actor,
                "method": "POST",
                "path": "/api/v1/login",
                "status": response.status_code,
                "ok": True,
                "note": "cookie session established; token not recorded",
            })
        else:
            session = Session(
                key, actor, role, client,
                headers={"Authorization": f"Bearer {token}"},
            )
        self.sessions[key] = session
        return session

    def request(
        self,
        session: Session,
        method: str,
        path: str,
        *,
        body: Optional[Dict[str, Any]] = None,
        expected_status: int | Tuple[int, ...] = 200,
        display_path: Optional[str] = None,
        request_id: Optional[str] = None,
        mutation: Optional[str] = None,
        note: str = "",
        expect_ok: Optional[bool] = None,
    ) -> Tuple[Dict[str, Any], str]:
        session.calls += 1
        response = session.client.request(
            method, path, json=body, headers=session.headers,
        )
        session.response_bytes += len(response.content)
        allowed = (expected_status,) if isinstance(expected_status, int) else expected_status
        if response.status_code not in allowed:
            raise AssertionError(
                f"{session.key} {method} {display_path or path} expected {allowed}, "
                f"got {response.status_code}: {response.text[:500]}"
            )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        actual_ok = bool(payload.get("ok", response.status_code < 400))
        if expect_ok is not None and actual_ok != expect_ok:
            raise AssertionError(
                f"{session.key} {method} {display_path or path} ok={actual_ok}, "
                f"expected {expect_ok}: {str(payload)[:500]}"
            )
        step: Dict[str, Any] = {
            "seq": len(self.steps) + 1,
            "session": session.key,
            "actor": session.actor,
            "method": method,
            "path": display_path or path,
            "status": response.status_code,
            "ok": actual_ok,
        }
        if request_id:
            step["request_id"] = request_id
        if mutation:
            step["mutation"] = mutation
        if note:
            step["note"] = note
        if response.status_code >= 400:
            reason = payload.get("reason") or payload.get("detail") or "error"
            step["reason"] = reason if isinstance(reason, str) else "error"
        self.steps.append(step)
        return payload, response.text

    def discover(
        self,
        session: Session,
        slug: str,
        *,
        known_revision: Optional[int] = None,
        known_authorization: Optional[str] = None,
        expected_status: int | Tuple[int, ...] = 200,
        note: str = "",
    ) -> Tuple[Dict[str, Any], str]:
        params: Dict[str, Any] = {"view": "project", "project_slug": slug}
        display = f"/api/v1/builder/discover?view=project&project_slug={slug}"
        if known_revision is not None:
            params["known_revision"] = known_revision
            display += f"&known_revision={known_revision}"
        if known_authorization is not None:
            params["known_authorization"] = known_authorization
            display += "&known_authorization=<signature>"
        # Use the same query string for the actual call and the sanitized display.
        actual = f"/api/v1/builder/discover?view=project&project_slug={slug}"
        if known_revision is not None:
            actual += f"&known_revision={known_revision}"
        if known_authorization is not None:
            actual += f"&known_authorization={known_authorization}"
        return self.request(
            session, "GET", actual, expected_status=expected_status,
            display_path=display, note=note,
        )

    def data_op(
        self,
        session: Session,
        resource: str,
        body: Dict[str, Any],
        *,
        expected_status: int | Tuple[int, ...] = 200,
        mutation: Optional[str] = None,
        note: str = "",
    ) -> Tuple[Dict[str, Any], str]:
        path = f"/api/v1/data/{resource}/operations"
        return self.request(
            session, "POST", path, body=body, expected_status=expected_status,
            request_id=body.get("request_id"), mutation=mutation, note=note,
        )

    def build_report(self) -> Dict[str, Any]:
        per_session = {
            key: {
                "calls": session.calls,
                "response_bytes": session.response_bytes,
                "estimated_tokens": (session.response_bytes + 3) // 4,
            }
            for key, session in self.sessions.items()
        }
        total_calls = sum(item["calls"] for item in per_session.values())
        total_bytes = sum(item["response_bytes"] for item in per_session.values())
        human_mutations = sum(
            1 for s in self.steps
            if s.get("mutation") == "human" and s.get("ok") and s.get("status", 0) < 400
        )
        agent_mutations = sum(
            1 for s in self.steps
            if s.get("mutation") == "agent" and s.get("ok") and s.get("status", 0) < 400
        )
        denied_mutations = sum(
            1 for s in self.steps
            if s.get("mutation") in {"human", "agent"} and not s.get("ok")
        )
        return {
            "schema_version": 1,
            "scenario": "r4-dual-session",
            "transport": "public-http",
            "model_calls": 0,
            "workspace": {
                "fixture": "examples/r4/product-workspace",
                "isolation": "temporary directory, auto-cleaned",
                "data_impact": "synthetic workspace only",
            },
            "sessions": [
                {
                    "id": key,
                    "actor": session.actor,
                    "role": session.role,
                    "client": "separate TestClient / cookie jar",
                    "shared_in_memory_history": False,
                }
                for key, session in self.sessions.items()
            ],
            "steps": self.steps,
            "evidence": {},
            "metrics": {
                "http_calls": total_calls,
                "response_bytes": total_bytes,
                "estimated_tokens": (total_bytes + 3) // 4,
                "per_session": per_session,
                "model_calls": 0,
                "human_mutations": human_mutations,
                "agent_mutations": agent_mutations,
                "denied_mutation_attempts": denied_mutations,
                "failures": [],
            },
            "security": {
                "tokens_recorded": False,
                "request_bodies_recorded": False,
                "restricted_canary_returned": False,
                "internal_ids_passed_between_sessions": False,
            },
        }


def _find_record(records: List[Dict[str, Any]], title: str) -> Dict[str, Any]:
    matches = [r for r in records if (r.get("fields") or {}).get("title") == title]
    if len(matches) != 1:
        raise AssertionError(f"expected 1 record titled {title!r}, got {len(matches)}")
    return matches[0]


def _annotation_records(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    return list(((payload.get("data") or {}).get("records") or []))


def run() -> Dict[str, Any]:
    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="r4-dual-"))
        cfg = build_workspace(Path(tmp) / "workspace", apply_organization=True, port=8130)
        replay = Replay(cfg, stack)

        s1 = replay.add_session("session-1", "session-agent", "agent", TOKENS["session_agent"])
        owner = replay.add_session(
            "owner", "human-owner", "human", TOKENS["owner"], human_login=True,
        )
        s2 = replay.add_session("session-2", "session-agent", "agent", TOKENS["session_agent"])
        daily = replay.add_session(
            "daily-assistant", "daily-assistant", "agent-readonly",
            TOKENS["daily_assistant"],
        )
        data_only = replay.add_session(
            "data-writer", "data-writer", "agent-data", TOKENS["data_writer"],
        )
        owner_check = replay.add_session(
            "owner-verify", "human-owner", "human", TOKENS["owner"], human_login=True,
        )

        evidence: Dict[str, Any] = {}

        # ---- Session 1: discover, known-version view, sync/retry/conflict ----
        discover1, _ = replay.discover(
            s1, "product-workspace",
            note="V1 session-1 fresh discovery/authorization intersection",
        )
        assert discover1.get("status") == "organization_ready", discover1
        assert discover1.get("rules_version") == 1, discover1
        assert discover1.get("organization_revision") == 1, discover1
        areas = discover1.get("visible_areas") or discover1.get("areas") or []
        assert [a["id"] for a in areas] == ["inspection"], areas
        area = areas[0]
        assert area["resource"] == "dataset.product_items"
        assert "sync" in (area.get("allowed_operations") or [])
        assert (discover1.get("feedback") or {}).get("available") is True
        signature = discover1.get("authorization_signature")
        assert isinstance(signature, str) and len(signature) == 64

        unchanged, _ = replay.discover(
            s1, "product-workspace",
            known_revision=1, known_authorization=signature,
            note="V1 known revision + unchanged authorization returns compact view",
        )
        assert unchanged.get("unchanged") is True, unchanged
        assert unchanged.get("reason") == "not_modified", unchanged

        read1, _ = replay.data_op(
            s1, "dataset.product_items", {"operation": "read"},
            note="V3 session-1 reads visible records",
        )
        records1 = (read1.get("data") or {}).get("records") or []
        assert len(records1) == 4, len(records1)
        candidate = _find_record(records1, "账单导出重复行合并")
        current_record_id = candidate["id"]
        assert candidate["revision"] == 1

        sync_body = {
            "operation": "sync",
            "request_id": "r4-session1-sync-candidate",
            "match_by": list(area.get("match_by") or ["title"]),
            "data": {
                "title": "账单导出重复行合并",
                "maturity": "候选方案",
                "summary": "已补充导出样例，仍待确认是否进入实现。",
                "next_step": "安排合成导出评审",
            },
        }
        synced, _ = replay.data_op(
            s1, "dataset.product_items", sync_body,
            mutation="agent", note="V3 sync updates the exact matching record",
        )
        assert synced.get("ok") is True and synced.get("action") == "updated", synced
        assert synced.get("id") == current_record_id
        assert synced.get("created") is False and synced.get("updated") is True
        assert synced.get("revision") == 2
        assert set(synced.get("changed_fields") or []) == {"summary", "next_step"}

        retried, _ = replay.data_op(
            s1, "dataset.product_items", sync_body,
            note="V3 identical request_id replay returns same receipt/result",
        )
        assert retried.get("id") == current_record_id and retried.get("revision") == 2
        read_after_retry, _ = replay.data_op(s1, "dataset.product_items", {"operation": "read"})
        records_after_retry = (read_after_retry.get("data") or {}).get("records") or []
        assert len(records_after_retry) == 4
        assert _find_record(records_after_retry, "账单导出重复行合并")["revision"] == 2

        conflict_body = dict(sync_body)
        conflict_body["data"] = dict(sync_body["data"], summary="同 request_id 不同内容")
        conflict_resp, _ = replay.data_op(
            s1, "dataset.product_items", conflict_body, expected_status=409,
            mutation="agent", note="V3 request_id reuse with different payload is rejected",
        )
        assert conflict_resp.get("reason") == "idempotency_conflict", conflict_resp

        stale_resp, _ = replay.data_op(
            s1, "dataset.product_items", {
                "operation": "update",
                "id": current_record_id,
                "expected_revision": 1,
                "request_id": "r4-session1-stale-update",
                "data": {"summary": "陈旧写入不应覆盖"},
            },
            expected_status=409, mutation="agent",
            note="V3 stale update rejected without overwriting synced record",
        )
        assert stale_resp.get("reason") == "revision_conflict", stale_resp
        read_after_stale, _ = replay.data_op(s1, "dataset.product_items", {"operation": "read"})
        preserved = _find_record(
            (read_after_stale.get("data") or {}).get("records") or [],
            "账单导出重复行合并",
        )
        assert preserved["revision"] == 2
        assert preserved["fields"]["summary"] == "已补充导出样例，仍待确认是否进入实现。"

        evidence["V1"] = {
            "project": "product-workspace",
            "status": discover1.get("status"),
            "organization_revision": discover1.get("organization_revision"),
            "visible_area_ids": [a["id"] for a in areas],
            "allowed_operations": area.get("allowed_operations"),
            "known_revision_unchanged": unchanged.get("unchanged"),
            "authorization_signature_recorded": False,
        }

        # ---- Human owner: missing-rules flow, feedback, organization update ----
        missing, _ = replay.discover(
            owner, "empty-workspace",
            note="V1 missing organization routes to setup instead of empty success",
        )
        assert missing.get("status") == "organization_missing", missing
        assert missing.get("needs_organization") is True

        base_locator = {
            "project_slug": "product-workspace",
            "source_resource": "dataset.product_items",
        }
        flag_candidate, _ = replay.data_op(
            owner, "annotations", {
                "operation": "flag",
                "request_id": "r4-owner-flag-candidate",
                "expected_revision": 0,
                "data": dict(
                    base_locator, record_id=current_record_id,
                    note="关注：候选需求待确认是否进入实现",
                ),
            },
            mutation="human", note="V4 human flags candidate record",
        )
        flag_candidate_data = flag_candidate.get("data") or {}
        assert flag_candidate_data.get("flagged") is True

        note_implemented, _ = replay.data_op(
            owner, "annotations", {
                "operation": "note",
                "request_id": "r4-owner-note-implemented",
                "expected_revision": 0,
                "data": dict(
                    base_locator, record_id="rec-0001",
                    note="建议保持每日巡检并关注误报收敛",
                ),
            },
            mutation="human", note="V4 human notes implemented record only",
        )
        assert (note_implemented.get("data") or {}).get("flagged") is False
        assert (note_implemented.get("data") or {}).get("note")

        flag_risk, _ = replay.data_op(
            owner, "annotations", {
                "operation": "flag",
                "request_id": "r4-owner-flag-risk",
                "expected_revision": 0,
                "data": dict(
                    base_locator, record_id="rec-0003",
                    note="先完成合成压测再排期",
                ),
            },
            mutation="human", note="V4 human flags risk record with note",
        )
        assert (flag_risk.get("data") or {}).get("flagged") is True
        unflag_risk, _ = replay.data_op(
            owner, "annotations", {
                "operation": "unflag",
                "request_id": "r4-owner-unflag-risk",
                "expected_revision": 1,
                "data": dict(base_locator, record_id="rec-0003"),
            },
            mutation="human", note="V4 human unflags risk while preserving note",
        )
        unflag_data = unflag_risk.get("data") or {}
        assert unflag_data.get("flagged") is False
        assert unflag_data.get("note") == "先完成合成压测再排期", unflag_data

        org_v2 = read_asset("organization.json")
        org_v2["purpose"] = "巡查产品功能、候选需求和风险，汇集人工反馈后推进决策。"
        org_v2["areas"][0]["purpose"] = "巡查功能成熟度与候选进展，并结合人工标注处理风险"
        org_update, _ = replay.data_op(
            owner, "projects", {
                "operation": "organization_update",
                "slug": "product-workspace",
                "expected_revision": 2,
                "request_id": "r4-owner-org-v2",
                "data": {"organization": org_v2},
            },
            mutation="human", note="V1 authorized maintainer updates organization revision",
        )
        assert org_update.get("ok") is True and org_update.get("revision") == 3
        saved_org = (org_update.get("data") or {}).get("extra", {}).get("organization") or {}
        assert saved_org.get("revision") == 2, saved_org
        stale_org, _ = replay.data_op(
            owner, "projects", {
                "operation": "organization_update",
                "slug": "product-workspace",
                "expected_revision": 2,
                "request_id": "r4-owner-org-stale",
                "data": {"organization": org_v2},
            },
            expected_status=409, mutation="human",
            note="V1 stale organization write rejected",
        )
        assert stale_org.get("reason") == "revision_conflict", stale_org
        assert stale_org.get("organization_revision") == 2

        cross_org = read_asset("organization.json")
        cross_org["areas"][0]["resource"] = "dataset.foreign_items"
        cross_resp, _ = replay.data_op(
            owner, "projects", {
                "operation": "organization_update",
                "slug": "product-workspace",
                "expected_revision": 3,
                "request_id": "r4-owner-cross-project",
                "data": {"organization": cross_org},
            },
            expected_status=409, mutation="human",
            note="V5 cross-project binding rejected before write",
        )
        assert cross_resp.get("reason") == "ownership_mismatch", cross_resp

        # Owner updates one source record after annotating it: note must survive.
        source_update, _ = replay.data_op(
            owner, "dataset.product_items", {
                "operation": "update",
                "id": "rec-0001",
                "expected_revision": 1,
                "request_id": "r4-owner-source-update",
                "data": {"summary": "已接入每日合成构建并补充夜间巡检，自动汇总失败项。"},
            },
            mutation="human", note="V4 source update after human annotation",
        )
        assert source_update.get("revision") == 2

        owner_annotations, _ = replay.data_op(
            owner, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            note="V4 human readback confirms feedback and source revision gap",
        )
        owner_rows = _annotation_records(owner_annotations)
        assert len(owner_rows) == 3, len(owner_rows)
        by_title = {row["source"]["title"]: row for row in owner_rows}
        candidate_row = by_title["账单导出重复行合并"]
        implemented_row = by_title["每日构建自动回归"]
        risk_row = by_title["大批量导出内存峰值偏高"]
        assert candidate_row["flagged"] is True
        assert candidate_row["note"] == "关注：候选需求待确认是否进入实现"
        assert implemented_row["flagged"] is False
        assert implemented_row["note"] == "建议保持每日巡检并关注误报收敛"
        assert implemented_row["source"]["version_changed"] is True
        assert implemented_row["source"]["stored_revision"] == 1
        assert implemented_row["source"]["current_revision"] == 2
        assert risk_row["flagged"] is False
        assert risk_row["note"] == "先完成合成压测再排期"
        assert set(row["location"]["record_id"] for row in owner_rows) == {
            "rec-0001", "rec-0002", "rec-0003",
        }

        evidence["V4"] = {
            "feedback_total": len(owner_rows),
            "flagged_candidate": {
                "title": candidate_row["source"]["title"],
                "flagged": candidate_row["flagged"],
                "has_note": bool(candidate_row["note"]),
            },
            "noted_implemented": {
                "title": implemented_row["source"]["title"],
                "flagged": implemented_row["flagged"],
                "note_preserved_after_source_update": True,
                "source_version_changed": implemented_row["source"]["version_changed"],
            },
            "unflagged_risk": {
                "title": risk_row["source"]["title"],
                "flagged": risk_row["flagged"],
                "note_preserved": risk_row["note"] == "先完成合成压测再排期",
            },
        }
        evidence["V1"].update({
            "stale_write_rejected": stale_org.get("reason"),
            "organization_revision_after_update": 2,
            "missing_rules_status": missing.get("status"),
            "missing_rules_needs_organization": missing.get("needs_organization"),
        })

        # ---- Session 2: fresh client, locate via public feedback only ----
        discover2, _ = replay.discover(
            s2, "product-workspace",
            note="V1 session-2 fresh discovery sees current organization revision",
        )
        assert discover2.get("status") == "organization_ready"
        assert discover2.get("organization_revision") == 2
        assert discover2.get("purpose") == org_v2["purpose"]
        area2 = (discover2.get("visible_areas") or discover2.get("areas") or [])[0]
        assert area2["purpose"] == org_v2["areas"][0]["purpose"]
        assert area2["match_by"] == ["title"]

        annotations2, _ = replay.data_op(
            s2, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            note="V4 session-2 reads human feedback without shared history",
        )
        rows2 = _annotation_records(annotations2)
        assert len(rows2) == 3
        target_ann = next(
            row for row in rows2
            if row["flagged"] is True and row["source"]["title"] == "账单导出重复行合并"
        )
        located_id = target_ann["location"]["record_id"]
        target_title = target_ann["source"]["title"]
        assert located_id == "rec-0002"
        title_to_id = {row["source"]["title"]: row["location"]["record_id"] for row in rows2}

        read2, _ = replay.data_op(
            s2, "dataset.product_items", {"operation": "read"},
            note="V4 session-2 resolves current revision through public data read",
        )
        records2 = (read2.get("data") or {}).get("records") or []
        located_record = _find_record(records2, target_title)
        assert located_record["id"] == located_id
        assert located_record["revision"] == 2
        assert len(title_to_id) == 3

        agreed_sync, _ = replay.data_op(
            s2, "dataset.product_items", {
                "operation": "sync",
                "request_id": "r4-session2-agreed-update",
                "expected_revision": located_record["revision"],
                "match_by": list(area2["match_by"]),
                "data": {
                    "title": target_title,
                    "summary": "已补充导出样例并确认进入下个迭代。",
                    "next_step": "安排合成导出评审并记录结果",
                },
            },
            mutation="agent",
            note="V4 session-2 incremental update located from public annotation",
        )
        assert agreed_sync.get("ok") is True
        assert agreed_sync.get("id") == located_id
        assert agreed_sync.get("revision") == 3
        assert agreed_sync.get("created") is False

        annotations2b, _ = replay.data_op(
            s2, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            note="V4 feedback stays anchored after session-2 source update",
        )
        rows2b = _annotation_records(annotations2b)
        target_ann_b = next(
            row for row in rows2b
            if row["location"]["record_id"] == located_id and row["flagged"] is True
        )
        assert target_ann_b["note"] == "关注：候选需求待确认是否进入实现"
        assert target_ann_b["source"]["title"] == target_title
        assert target_ann_b["source"]["version_changed"] is True
        assert target_ann_b["source"]["current_revision"] == 3

        evidence["V3"] = {
            "updated_record_id": current_record_id,
            "sync_revision": synced.get("revision"),
            "changed_fields": synced.get("changed_fields"),
            "idempotent_retry_same_id": retried.get("id") == synced.get("id"),
            "idempotent_retry_same_revision": retried.get("revision") == synced.get("revision"),
            "request_conflict_reason": conflict_resp.get("reason"),
            "stale_update_reason": stale_resp.get("reason"),
            "record_count_after_retry": len(records_after_retry),
            "ambiguous_match_covered_by": "tests/test_r4_collaboration.py::test_b1_sync_exact_match_receipts_operation_http_mcp_and_events",
            "validation_covered_by": "tests/test_r4_collaboration.py::test_b1_sync_exact_match_receipts_operation_http_mcp_and_events",
        }
        evidence["V4"].update({
            "session2_fresh_discovery_unchanged": discover2.get("unchanged", False),
            "session2_located_record_id": located_id,
            "session2_updated_same_record": agreed_sync.get("id") == located_id,
            "session2_revision": agreed_sync.get("revision"),
            "session2_annotation_preserved": True,
            "session2_source_version_changed": target_ann_b["source"]["version_changed"],
            "discovery_kept_in_session_2_reads": True,
        })

        # ---- V5 least privilege / canary / cross-project ----
        daily_read, _ = replay.data_op(
            daily, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            note="V5 read-only assistant can read feedback",
        )
        assert len(_annotation_records(daily_read)) == 3
        daily_write, daily_write_text = replay.data_op(
            daily, "annotations", {
                "operation": "flag",
                "request_id": "r4-v5-readonly-write",
                "expected_revision": 1,
                "data": dict(base_locator, record_id=located_id, note="不应写入"),
            },
            expected_status=403, mutation="agent",
            note="V5 read-only assistant cannot modify feedback",
        )
        assert daily_write.get("ok", False) is False
        assert "不应写入" not in daily_write_text

        data_ann_read, _ = replay.data_op(
            data_only, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            expected_status=403, note="V5 data-only writer cannot read annotations",
        )
        assert data_ann_read.get("ok", False) is False
        data_ann_write, _ = replay.data_op(
            data_only, "annotations", {
                "operation": "flag",
                "request_id": "r4-v5-dataonly-write",
                "expected_revision": 1,
                "data": dict(base_locator, record_id=located_id, note="不应写入"),
            },
            expected_status=403, mutation="agent",
            note="V5 data-only writer cannot modify annotations",
        )
        assert data_ann_write.get("ok", False) is False

        other_discovery, _ = replay.discover(
            s1, "other-workspace", expected_status=403,
            note="V5 scoped agent cannot discover another project",
        )
        assert other_discovery.get("ok", False) is False

        restricted_read, restricted_text = replay.data_op(
            s1, "dataset.restricted_backlog", {"operation": "read"},
            expected_status=403, note="V5 ungranted dataset read rejected",
        )
        assert restricted_read.get("ok", False) is False
        assert CANARY not in restricted_text
        bypass_feedback, bypass_text = replay.data_op(
            s1, "annotations", {
                "operation": "flag",
                "request_id": "r4-v5-bypass-feedback",
                "expected_revision": 0,
                "data": {
                    "project_slug": "product-workspace",
                    "source_resource": "dataset.restricted_backlog",
                    "record_id": "rec-0001",
                    "note": "绕过来源仅授权",
                },
            },
            expected_status=(403, 404), mutation="agent",
            note="V5 feedback cannot bypass ungranted source",
        )
        assert bypass_feedback.get("ok", False) is False
        assert CANARY not in bypass_text

        # Independent owner check after all sessions: persisted state & counts.
        final_annotations, _ = replay.data_op(
            owner_check, "annotations",
            {"operation": "read", "data": {"project_slug": "product-workspace"}},
            note="V4 owner fresh client verifies persisted feedback",
        )
        final_rows = _annotation_records(final_annotations)
        assert len(final_rows) == 3
        final_candidate = next(
            row for row in final_rows
            if row["location"]["record_id"] == located_id and row["flagged"] is True
        )
        assert final_candidate["note"] == "关注：候选需求待确认是否进入实现"
        assert final_candidate["source"]["current_revision"] == 3
        assert final_candidate["source"]["version_changed"] is True
        final_data, _ = replay.data_op(
            owner_check, "dataset.product_items", {"operation": "read"},
            note="V4 owner fresh client verifies source update",
        )
        final_record = _find_record(
            (final_data.get("data") or {}).get("records") or [],
            "账单导出重复行合并",
        )
        assert final_record["id"] == located_id
        assert final_record["revision"] == 3
        assert final_record["fields"]["summary"] == "已补充导出样例并确认进入下个迭代。"

        # Final owner discovery confirms failed cross-project write changed nothing.
        owner_final_discover, _ = replay.discover(
            owner, "product-workspace",
            note="V5 failed cross-project update left organization intact",
        )
        assert owner_final_discover.get("organization_revision") == 2
        final_area = (owner_final_discover.get("visible_areas") or owner_final_discover.get("areas") or [])[0]
        assert final_area["resource"] == "dataset.product_items"

        evidence["V5"] = {
            "readonly_agent_can_read_feedback": True,
            "readonly_agent_write_reason": daily_write.get("reason") or daily_write.get("detail"),
            "data_only_agent_annotation_read_denied": True,
            "data_only_agent_annotation_write_denied": True,
            "other_project_discovery_denied": True,
            "ungranted_dataset_denied": True,
            "ungranted_dataset_canary_returned": False,
            "feedback_cannot_bypass_source_authorization": True,
            "cross_project_binding_reason": cross_resp.get("reason"),
            "cross_project_write_left_rules_unchanged": True,
            "source_annotation_count_after_denied_attempts": len(final_rows),
            "revocation_covered_by": "tests/test_r4_annotations.py::test_c1_permissions_project_ownership_and_revocation and tests/test_r4_collaboration.py::test_b_combined_agent_candidate_human_review_retry",
        }
        evidence["V6"] = {
            "page_session_controls_covered_by": "tests/test_r4_annotations.py::test_c2_http_session_actor_and_annotation_operations and examples/r4/verify_browser.py",
            "source_update_and_replacement_covered_by": "tests/test_r4_annotations.py::test_c1_source_update_version_gap_delete_recreate_and_replace",
        }
        evidence["V7"] = {
            "browser_replay": "examples/r4/verify_browser.py",
            "desktop_mobile_annotations": "covered by browser replay with screenshots",
        }
        evidence["V2"] = {
            "builder_preview_publish_recovery_covered_by": "tests/test_r4_collaboration.py::test_b2_record_table_card_opt_in_and_readonly_isolation and tests/test_r4_organization.py::test_a2_builder_blocks_cross_project_and_unowned_bindings",
        }

        replay.steps.append({
            "seq": len(replay.steps) + 1,
            "session": "owner-verify",
            "actor": "human-owner",
            "method": "CHECK",
            "path": "/api/v1/data/annotations/operations+dataset.product_items",
            "status": 200,
            "ok": True,
            "note": "V4 fresh owner client confirms persisted records and feedback",
        })

        report = replay.build_report()
        report["evidence"] = evidence
        serialized = json.dumps(report, ensure_ascii=False)
        for secret in SECRETS:
            if secret in serialized:
                raise AssertionError("secret leaked into replay trace")
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write the sanitized JSON trace")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    report = run()
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(text)
    metrics = report["metrics"]
    print(
        f"R4 dual-session replay OK: {metrics['http_calls']} HTTP calls, "
        f"{metrics['response_bytes']} response bytes (~{metrics['estimated_tokens']} est. tokens), "
        f"{metrics['human_mutations']} human mutations, {metrics['agent_mutations']} agent mutations, "
        "0 model calls"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
