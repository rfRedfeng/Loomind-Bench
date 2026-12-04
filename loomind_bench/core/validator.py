"""Locale-independent engineering style and field validation."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional

from loomind_bench.config import SiteConfig
from loomind_bench.core.domain_codes import IDEA_STAGES as STAGE_CODES, PROJECT_STATUSES as STATUS_CODES, stage_code

IDEA_STAGES = tuple(STAGE_CODES.values())
PROJECT_STATUSES = tuple(STATUS_CODES.values())
PROJECT_KINDS = ("code", "doc", "hardware")
PROJECT_VISIBILITIES = ("public", "internal")
HHMM_RE = re.compile(r"\b\d{2}:\d{2}\b")
LOCAL_PATH_RE = re.compile(r"(?:/(?:mnt|home|Users)/[^\s）)，。;\"'`]+|[A-Za-z]:\\[^\s）)，。;\"'`]+)")


class StyleValidationError(ValueError):
    def __init__(self, errors: list[dict]):
        self.error_details = errors
        self.errors = [e["code"] for e in errors]
        super().__init__("; ".join(self.errors))


def issue(code: str, field: str, **params) -> dict:
    return {"code": code, "field": field, "params": params}


def _find_banned(text: str, field_name: str, banned_phrases: Iterable[str]) -> list[dict]:
    return [issue("validation.banned_phrase", field_name, phrase=p) for p in banned_phrases if p and p in text]


def validate_progress_text(text: str, config: SiteConfig, next_step: Optional[str] = None) -> None:
    errors = []
    clean = (text or "").strip()
    if not clean:
        errors.append(issue("validation.required", "doing"))
    if len(clean) > 140:
        errors.append(issue("validation.max_length", "doing", max=140, actual=len(clean)))
    if HHMM_RE.search(clean):
        errors.append(issue("validation.timestamp", "doing"))
    errors.extend(_find_banned(clean, "doing", config.banned_phrases))
    if next_step is not None and next_step.strip():
        clean_next = next_step.strip()
        if len(clean_next) > 120:
            errors.append(issue("validation.max_length", "next", max=120, actual=len(clean_next)))
        errors.extend(_find_banned(clean_next, "next", config.banned_phrases))
    if errors:
        raise StyleValidationError(errors)


def validate_idea_input(title: str, stage: str, body: str, summary: str, config: SiteConfig) -> None:
    errors = []
    if not (title or "").strip():
        errors.append(issue("validation.required", "title"))
    errors.extend(_find_banned(title or "", "title", config.banned_phrases))
    if stage_code(stage) is None:
        errors.append(issue("validation.enum", "stage", allowed=list(STAGE_CODES)))
    if len((summary or "").strip()) > 150:
        errors.append(issue("validation.max_length", "summary", max=150, actual=len(summary.strip())))
    errors.extend(_find_banned(summary or "", "summary", config.banned_phrases))
    errors.extend(_find_banned(body or "", "body", config.banned_phrases))
    if errors:
        raise StyleValidationError(errors)


def validate_decision_input(question: str, options: List[str], evidence: str, impact: str, config: SiteConfig) -> None:
    errors = []
    if not (question or "").strip():
        errors.append(issue("validation.required", "question"))
    errors.extend(_find_banned(question or "", "question", config.banned_phrases))
    clean = [str(o).strip() for o in (options or []) if str(o).strip()]
    if not clean:
        errors.append(issue("validation.required", "options"))
    for idx, option in enumerate(clean):
        errors.extend(_find_banned(option, "options[%d]" % idx, config.banned_phrases))
    errors.extend(_find_banned(evidence or "", "evidence", config.banned_phrases))
    errors.extend(_find_banned(impact or "", "impact", config.banned_phrases))
    if errors:
        raise StyleValidationError(errors)


def redact_text(text: str, config: SiteConfig) -> str:
    out = str(text or "")
    for rule in config.redact_rules:
        out = re.sub(rule.pattern, rule.replacement, out) if rule.regex else out.replace(rule.pattern, rule.replacement)
    return LOCAL_PATH_RE.sub("local-path", out)
