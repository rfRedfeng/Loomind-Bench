"""Stable domain codes with lossless v1 storage compatibility."""
from __future__ import annotations

from typing import Literal

IdeaStageCode = Literal["idea", "developing", "proposal", "drafted", "untriaged"]

PROJECT_STATUSES = {
    "active": "进行", "wrapping_up": "收尾", "deadline_driven": "限期",
    "maintained": "维持", "paused": "暂停",
}
IDEA_STAGES = {
    "idea": "想法", "developing": "构思中", "proposal": "方案",
    "drafted": "成稿", "untriaged": "待整理",
}


def code_of(value: str | None, values: dict[str, str]) -> str | None:
    if value in values:
        return value
    return next((key for key, legacy in values.items() if legacy == value), None)


def project_code(value: str | None) -> str | None:
    return code_of(value, PROJECT_STATUSES)


def stage_code(value: str | None) -> str | None:
    return code_of(value, IDEA_STAGES)


def legacy_project(value: str | None) -> str:
    code = project_code(value)
    if code is None:
        raise ValueError("Unknown project status")
    return PROJECT_STATUSES[code]


def legacy_stage(value: str | None = None, code: str | None = None, default: str = "idea") -> str:
    resolved = stage_code(value) if value else None
    if value and resolved is None:
        raise ValueError("Unknown idea stage")
    if code and code not in IDEA_STAGES:
        raise ValueError("Unknown idea stage_code")
    if resolved and code and resolved != code:
        raise ValueError("stage and stage_code conflict")
    return IDEA_STAGES[code or resolved or default]


def add_codes(value):
    """Add codes to project/idea records without rewriting user text or other statuses."""
    if isinstance(value, list):
        return [add_codes(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = dict(value)
    if "focus" in out and "available" in out:
        out["focus"] = add_codes(out["focus"])
        out["available"] = add_codes(out["available"])
    if "status" in out and ("kind" in out or "doing" in out or "action" in out):
        out["status_code"] = project_code(out["status"])
    if "stage" in out:
        out["stage_code"] = stage_code(out["stage"])
    return out
