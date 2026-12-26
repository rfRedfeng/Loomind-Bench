"""Schedule projections shared by the project gallery and unified calendar."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def schedule_stamp(raw: str, tz: ZoneInfo, source_zone: str = "") -> tuple[str, str]:
    """Leave calendar dates alone. Local personal times carry an IANA zone separately."""
    if not raw:
        return "", ""
    try:
        if len(raw) == 10:
            return date.fromisoformat(raw).isoformat(), ""
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if not value.tzinfo:
            value = value.replace(tzinfo=ZoneInfo(source_zone) if source_zone else tz)
        local = value.astimezone(tz)
        return local.date().isoformat(), local.strftime("%H:%M")
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        return "", ""


def task_kind(task_id: str, read_only: bool = False) -> str:
    """Preserve the R6 source convention for workflow items."""
    if task_id.upper().startswith("D"):
        return "delivery"
    if task_id.upper().startswith("V"):
        return "verification"
    return "review" if read_only else "task"


def unscheduled_groups(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """D-series deliveries are a distinct bucket. Working is a subset of both buckets."""
    groups: dict[str, dict[str, Any]] = {}
    for entry in entries:
        slug = entry.get("project_slug") or ""
        group = groups.setdefault(slug, {
            "project_slug": slug, "project_name": entry.get("project_name") or slug or "无归属",
            "total": 0, "tasks": 0, "deliveries": 0, "working": 0,
        })
        group["total"] += 1
        group["deliveries" if entry.get("kind") == "delivery" else "tasks"] += 1
        group["working"] += int(entry.get("state") == "working")
    return sorted(groups.values(), key=lambda group: (-group["total"], group["project_slug"]))


def project_unscheduled_counts(db: Any, visible: Iterable[str]) -> dict[str, int]:
    """Use only the caller's visible projects. Do not load the entire collaboration graph."""
    slugs = tuple(set(visible))
    if not slugs:
        return {}
    with db._connect() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_tasks'").fetchone():
            return {}
        rows = conn.execute(
            "SELECT t.project_slug, t.task_id FROM r6_tasks t "
            "JOIN r6_workflows w USING(project_slug, workflow_id) "
            "WHERE t.status NOT IN ('removed','submitted','verified','accepted') AND trim(coalesce(t.due,'')) = '' "
            f"AND t.project_slug IN ({','.join('?' for _ in slugs)})", slugs,
        )
        groups = unscheduled_groups(
            {"project_slug": row["project_slug"], "kind": task_kind(row["task_id"])} for row in rows
        )
    return {group["project_slug"]: group["total"] for group in groups}
