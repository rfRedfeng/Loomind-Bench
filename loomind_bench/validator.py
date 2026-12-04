"""Objective engineering style and field validation rules."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional

from .config import SiteConfig

IDEA_STAGES = ("想法", "构思中", "方案", "成稿", "待整理")
PROJECT_STATUSES = ("进行", "收尾", "限期", "维持", "暂停")
PROJECT_KINDS = ("code", "doc", "hardware")
PROJECT_VISIBILITIES = ("public", "internal")

HHMM_RE = re.compile(r"\b\d{2}:\d{2}\b")
LOCAL_PATH_RE = re.compile(r"(?:/(?:mnt|home|Users)/[^\s）)，。;\"'`]+|[A-Za-z]:\\[^\s）)，。;\"'`]+)")


class StyleValidationError(ValueError):
    """Raised when input violates Loomind objective style or field constraints."""

    def __init__(self, errors: List[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def _find_banned(text: str, field_name: str, banned_phrases: Iterable[str]) -> List[str]:
    errs: List[str] = []
    if not text:
        return errs
    for phrase in banned_phrases:
        if phrase and phrase in text:
            errs.append("%s 包含违禁聊天/流水账词「%s」" % (field_name, phrase))
    return errs


def validate_progress_text(text: str, config: SiteConfig, next_step: Optional[str] = None) -> None:
    errors: List[str] = []
    clean = (text or "").strip()
    if not clean:
        errors.append("进展内容不能为空")
    else:
        if len(clean) > 140:
            errors.append("doing 长度不能超过 140 字（当前 %d 字）" % len(clean))
        if HHMM_RE.search(clean):
            errors.append("doing 禁止包含 HH:MM 流水账时间戳")
        errors.extend(_find_banned(clean, "doing", config.banned_phrases))

    if next_step is not None and next_step.strip():
        clean_next = next_step.strip()
        if len(clean_next) > 120:
            errors.append("next 长度不能超过 120 字（当前 %d 字）" % len(clean_next))
        errors.extend(_find_banned(clean_next, "next", config.banned_phrases))

    if errors:
        raise StyleValidationError(errors)


def validate_idea_input(
    title: str,
    stage: str,
    body: str,
    summary: str,
    config: SiteConfig,
) -> None:
    errors: List[str] = []
    clean_title = (title or "").strip()
    if not clean_title:
        errors.append("想法标题不能为空")
    else:
        errors.extend(_find_banned(clean_title, "title", config.banned_phrases))

    clean_stage = (stage or "").strip()
    if clean_stage not in IDEA_STAGES:
        errors.append("非法 stage '%s'，允许值：%s" % (clean_stage, " / ".join(IDEA_STAGES)))

    clean_summary = (summary or "").strip()
    if len(clean_summary) > 150:
        errors.append("summary 长度不能超过 150 字（当前 %d 字）" % len(clean_summary))
    errors.extend(_find_banned(clean_summary, "summary", config.banned_phrases))
    errors.extend(_find_banned((body or "").strip(), "body", config.banned_phrases))

    if errors:
        raise StyleValidationError(errors)


def validate_decision_input(
    question: str,
    options: List[str],
    evidence: str,
    impact: str,
    config: SiteConfig,
) -> None:
    errors: List[str] = []
    clean_q = (question or "").strip()
    if not clean_q:
        errors.append("question 不能为空")
    else:
        errors.extend(_find_banned(clean_q, "question", config.banned_phrases))

    clean_opts = [str(o).strip() for o in (options or []) if str(o).strip()]
    if not clean_opts:
        errors.append("options 必须是非空列表且至少包含一项有效选项")
    else:
        for idx, opt in enumerate(clean_opts):
            errors.extend(_find_banned(opt, "options[%d]" % idx, config.banned_phrases))

    errors.extend(_find_banned((evidence or "").strip(), "evidence", config.banned_phrases))
    errors.extend(_find_banned((impact or "").strip(), "impact", config.banned_phrases))

    if errors:
        raise StyleValidationError(errors)


def redact_text(text: str, config: SiteConfig) -> str:
    if not text:
        return text
    out = str(text)
    for rule in config.redact_rules:
        if rule.regex:
            out = re.sub(rule.pattern, rule.replacement, out)
        else:
            out = out.replace(rule.pattern, rule.replacement)
    out = LOCAL_PATH_RE.sub("local-path", out)
    return out
