"""Deterministic fallback parser for R5 one-sentence panel requests."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional


def _today_iso() -> str:
    return date.today().isoformat()

TIME_PART = r"(?:\s*(?:上午|下午|晚上)?\s*(?P<hour>\d{1,2})\s*(?:[:：]\s*(?P<minute>\d{2})?|[点时]\s*(?:(?P<half>半)|(?P<minute2>\d{1,2})\s*分?)?)?)?"
DATE_PATTERNS = [
    re.compile(r"(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})(?:[ T]\s*(?P<hour>\d{1,2})[:：]\s*(?P<minute>\d{2}))?"),
    re.compile(r"(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*[日号]" + TIME_PART),
    re.compile(r"(今天|明天|后天)" + TIME_PART),
    re.compile(r"(?<!\d)(?P<day>\d{1,2})\s*[日号]" + TIME_PART),
]

CREATE_HINT = re.compile(r"(新建|建一个|创建|搭建|做一个|生成一个|生成面板)")


def _time_from_match(match: re.Match, text: str) -> str:
    """Return HH:MM or an empty string when only a date was given."""
    hour = match.groupdict().get("hour")
    if not hour:
        return ""
    minute = match.groupdict().get("minute") or match.groupdict().get("minute2")
    if minute is None or minute == "":
        minute = "30" if match.groupdict().get("half") else "00"
    h = int(hour)
    m = int(minute)
    segment = match.group(0)
    if h < 12 and any(word in segment for word in ("下午", "晚上")):
        h += 12
    if h > 23 or m > 59:
        return ""
    return f"{h:02d}:{m:02d}"


def _date_from_match(match: re.Match, today: date) -> Optional[date]:
    g = match.groupdict()
    relative = match.group(1) if match.lastindex and match.re is DATE_PATTERNS[2] else None
    if relative:
        return today + timedelta(days={"今天": 0, "明天": 1, "后天": 2}[relative])
    try:
        if g.get("year"):
            return date(int(g["year"]), int(g["month"]), int(g["day"]))
        if g.get("month"):
            return date(today.year, int(g["month"]), int(g["day"]))
        if g.get("day"):
            return date(today.year, today.month, int(g["day"]))
    except (TypeError, ValueError):
        return None
    return None


def _find_dates(message: str, today: date) -> tuple[Dict[str, str], List[str]]:
    found: List[Dict[str, Any]] = []
    occupied: List[tuple[int, int]] = []
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(message):
            span = match.span()
            if any(not (span[1] <= a or span[0] >= b) for a, b in occupied):
                continue
            parsed = _date_from_match(match, today)
            if parsed is None:
                continue
            occupied.append(span)
            found.append({"start": span[0], "end": span[1], "date": parsed.isoformat(), "time": _time_from_match(match, message)})
    found.sort(key=lambda item: item["start"])
    fields: Dict[str, str] = {}
    missing: List[str] = []
    ambiguous: List[Dict[str, Any]] = []
    for item in found:
        after = message[item["end"]:item["end"] + 8]
        before = message[max(0, item["start"] - 8):item["start"]]
        if any(word in after for word in ("交付", "提交", "交", "截止")):
            target = "due_delivery"
        elif any(word in after for word in ("审", "评审")):
            target = "due_review"
        elif any(word in before for word in ("审阅", "评审", "审", "ddl")):
            target = "due_review"
        elif any(word in before for word in ("交付", "提交", "交")):
            target = "due_delivery"
        else:
            ambiguous.append(item)
            continue
        value = item["date"] + (f"T{item['time']}:00+08:00" if item["time"] else "")
        fields[target] = value
        if not item["time"]:
            missing.append("期限缺少具体时刻（例如 17:00）")
    if ambiguous:
        missing.append("无法判断该时间是审阅期限还是交付期限")
    return fields, missing


def parse_sentence(message: str, projects: List[Dict[str, Any]], *, actor_name: str = "",
                   scene: str = "team", today: Optional[str] = None,
                   project_slug: Optional[str] = None) -> Dict[str, Any]:
    message = (message or "").strip()
    today_date = date.fromisoformat(today or _today_iso())
    if not message:
        return {"kind": "create_project", "project_slug": "", "fields": {}, "sources": [], "missing": ["指令为空"]}
    mentioned = [p for p in projects if p.get("slug") and (
        p["slug"].lower() in message.lower() or (p.get("name") and p["name"] in message)
    )]
    create_intent = bool(CREATE_HINT.search(message[:12]))
    if "新建" in message or "建一个" in message or "创建" in message[:12]:
        create_intent = True
    due_fields, missing = _find_dates(message, today_date)
    sources = [{"type": "message", "excerpt": message[:500], "fields": sorted(due_fields)}]

    target_project = None
    if project_slug and not create_intent:
        target_project = next((p for p in projects if p.get("slug") == project_slug), None) or {
            "slug": project_slug, "name": project_slug,
        }
    if target_project is None and mentioned and not create_intent:
        if len(mentioned) > 1:
            missing.append("命中多个项目，请确认归属：" + "、".join(p["name"] for p in mentioned[:4]))
            return {"kind": "update_project", "project_slug": "", "fields": {}, "sources": sources,
                    "missing": missing, "candidates": [p["slug"] for p in mentioned[:4]]}
        target_project = mentioned[0]
    if target_project is not None and not create_intent:
        fields = {k: v for k, v in due_fields.items() if v}
        if "审阅" in message and ("照旧" in message or "不变" in message or "仍" in message):
            fields.pop("due_review", None)
        owner_match = re.search(r"([\u4e00-\u9fa5]{2,4})\s*(?:负责|牵头)", message)
        if owner_match and owner_match.group(1) not in {"我来", "请来", "由他来"}:
            fields["owner"] = owner_match.group(1)
        if not fields:
            missing.append("未识别到可更新的字段（例如交付期限或负责人）")
        return {"kind": "update_project",
                "project_slug": target_project["slug"], "project_name": target_project.get("name") or target_project["slug"],
                "fields": fields, "sources": sources, "missing": missing}

    # Create a new project draft. Do not fabricate an overview from missing context.
    title_match = re.search(r"(?:新建一个|新建|建一个|创建|搭建|做一个|生成一个)\s*([^，。,.]*?)(?:面板|项目|看板|工作台)?(?:[，。,.]|$)", message)
    name = (title_match.group(1).strip() if title_match else "") or message.split("，")[0].split(",")[0][:30].strip() or "新项目"
    name = re.sub(r"^(一个|一下)", "", name).strip()
    owner = ""
    owner_match = re.search(r"([\u4e00-\u9fa5]{2,4})\s*(?:负责|牵头)", message)
    if owner_match and owner_match.group(1) not in {"我来", "请来", "由他来"}:
        owner = owner_match.group(1)
    elif "我负责" in message and actor_name:
        owner = actor_name
    deliverable_match = re.search(r"(?:交付|提交|交)\s*([^，。,.;；]+)", message)
    deliverable_title = deliverable_match.group(1).strip() if deliverable_match else ""
    fields: Dict[str, Any] = {
        "name": name, "owner": owner, "deliverable_title": deliverable_title,
        "due_review": due_fields.get("due_review", ""),
        "due_delivery": due_fields.get("due_delivery", ""),
        "overview_md": "", "brief_md": message,
        "template": scene,
    }
    if not owner:
        missing.append("负责人待确认")
    if not fields["due_delivery"]:
        missing.append("交付期限待确认")
    if not deliverable_title:
        missing.append("交付物名称待确认")
    missing.append("项目概述待整理（未从当前对话推断长期方向）")
    same_name = next((p for p in projects if (p.get("name") or "").strip().lower() == name.strip().lower()), None)
    if same_name:
        missing.append(f"已有同名项目「{same_name['name']}」，请确认是否更新现有项目")
        fields["existing_conflict_slug"] = same_name["slug"]
    return {"kind": "create_project", "project_slug": "", "project_name": name,
            "fields": fields, "sources": sources, "missing": missing}
