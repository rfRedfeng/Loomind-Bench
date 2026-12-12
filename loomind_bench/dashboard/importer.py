"""Import an owned Dashboard snapshot into a new, isolated Bench instance."""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from loomind_bench.config import DEFAULT_MODULES, AuthConfig, SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.domain_codes import project_code, stage_code
from loomind_bench.seed import seed_records


SNAPSHOT = "dashboard:snapshot"
SOURCE_FILES = (
    "projects", "project_details", "project_types", "evidence", "schedule",
    "actions", "decisions", "courses", "sources", "collect_state", "finance",
    "usage", "ideas_overlay", "idea_notes",
)


def _letters(folder: Path) -> list[dict]:
    records = []
    for path in sorted(folder.glob("*.md")):
        if path.name.upper().startswith(("STYLE", "SOURCES", "README")):
            continue
        raw = path.read_text(encoding="utf-8")
        match = re.match(r"(\d{3})-(\d{4}-\d{2}-\d{2})", path.stem)
        head, _, tail = raw.partition("\n")
        body = tail if tail and (head.strip().startswith("#") or "来信" in head) else raw
        records.append({"num": match[1] if match else "", "day": match[2] if match else path.stem,
                        "title": head.strip().lstrip("#").strip().split("·")[-1].strip(), "body": body})
    return records


def _load_source(root: Path) -> dict:
    content = root / "content"
    data = {}
    for key in SOURCE_FILES:
        path = content / (key + ".json")
        if path.is_file():
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError(f"Expected a JSON object in {path.name}")
            data[key] = value
    if not data.get("projects", {}).get("projects"):
        raise ValueError("Dashboard source must contain content/projects.json with project records")
    box = content / "letters"
    data["letters"] = _letters(box)
    data["replies"] = _letters(box / "inbox") + _letters(box / "inbox" / "archived")
    return data


def _sample() -> dict:
    today = date.today()
    deadline = (today + timedelta(days=10)).isoformat()
    day = today.isoformat()
    project = {"slug": "atlas-core", "name": "Atlas Core · 遥测工作台", "main": True,
               "status": "进行", "deadline": deadline, "domain": "后端工程",
               "what": "用 SQLite 保存设备遥测并提供可复现的查询。",
               "doing": "已验证写入和回放。", "next": "补齐数据归档说明。"}
    idea = {"slug": "workspace-notes", "title": "让工程结论连到原始证据", "type": "产品构思",
            "stage": "构思中", "date": day, "excerpt": "记录结论、依据和下一步。",
            "body": "工作台保存项目事实，让 Agent 按权限查看和更新。"}
    source = {"id": "sample-git", "name": "示例仓库", "mode": "auto", "status": "ok",
              "scope": "示例项目提交", "last_success": day, "count": 1}
    return {
        "projects": {"projects": [project, {"slug": "docs-portal", "name": "Docs Portal · 技术文档",
                      "status": "收尾", "what": "整理接口和部署文档。", "next": "检查快速开始。"}]},
        "project_details": {"projects": {"atlas-core": {"brief": project["what"], "goal": "完成遥测数据闭环。",
                              "progress": [{"date": day, "text": "写入、读取与回放测试完成。"}]}}},
        "actions": {"actions": [{"title": "补齐归档说明", "project": project["name"], "source": "示例"}]},
        "decisions": {"decisions": [{"id": "decision-1", "question": "首先提供哪种导出格式？",
                                    "project": project["name"], "options": ["JSON", "CSV"]}]},
        "schedule": {"items": [{"date": deadline, "title": "演示版本交付"}]},
        "evidence": {"generated_at": day, "ideas": {"items": [idea]}, "sources": [source],
                     "activities": [{"date": day, "project": project["name"], "slug": "atlas-core",
                                     "h": "demo", "text": "增加遥测数据回放示例"}]},
        "sources": {"sources": [source]},
        "finance": {"brief": "虚构数据，仅用于展示面板。", "kpi": {"cards": [
            {"label": "示例经费", "value": "¥2,000"}, {"label": "示例支出", "value": "¥600"}]},
            "assets": [{"name": "演示项目预算", "amount": "¥2,000", "cls": "演示",
                        "note": "用于展示资产与收支表格"}]},
        "letters": [{"num": "001", "day": day, "title": "演示记录",
                     "body": "本周把项目进展和待确认事项汇总到一个工作台。"}],
        "usage": {"generated": day, "pc_status": "ok",
                  "totals": {"tokens": 125000, "input": 90000, "output": 35000, "cost": 0.25},
                  "sources": [{"key": "sample", "name": "演示 Agent", "tokens": 125000,
                               "input": 90000, "output": 35000, "cost": 0.25}],
                  "days": {day: {"total": 125000, "byd": {"sample": 125000}}},
                  "models": [{"name": "示例模型", "tokens": 125000, "cost": 0.25}],
                  "day_cost": {day: 0.25}},
    }


def _store(data: dict, db: LoomindDB) -> dict:
    projects = data["projects"].pop("projects")
    details = data.get("project_details", {}).get("projects", {})
    for project in projects:
        detail = details.get(project["slug"], {})
        for field in ("goal", "brief", "blocks", "issues", "resources", "progress", "detail_type"):
            if field in detail:
                project[field] = detail[field]
        if not project_code(project.get("status")):
            project["status"] = "暂停"
    evidence = data.setdefault("evidence", {})
    idea_box = evidence.get("ideas") or {}
    ideas = idea_box.pop("items", [])
    overlays = data.pop("ideas_overlay", {}).get("items", {})
    notes = data.pop("idea_notes", {}).get("items", {})
    labels = {p["name"]: p["slug"] for p in projects}

    def project_id(label: str) -> str:
        return labels.get(label) or next((slug for name, slug in labels.items()
                                         if label and name.split(" · ")[0] == label), "")

    reserved = {idea["slug"] for idea in ideas}
    used = set()
    for idea in ideas:
        old_slug = idea["slug"]
        if old_slug in used:
            suffix = 2
            while f"{old_slug}-{suffix}" in reserved | used:
                suffix += 1
            idea["slug"] = f"{old_slug}-{suffix}"
        used.add(idea["slug"])
        stem = (idea.get("file") or "").rsplit(".", 1)[0] or idea["slug"]
        override = overlays.get(stem, {})
        idea["type"] = override.get("type") or idea.get("type") or "待整理"
        stage = override.get("stage") or idea.get("stage")
        idea["stage"] = stage if stage_code(stage) else "待整理"
        idea["project"] = override.get("project", idea.get("project", ""))
        idea["project_slug"] = project_id(idea["project"])
        idea["summary"] = override.get("summary") or override.get("excerpt") or idea.get("excerpt") or ""
        idea["notes"] = notes.get(stem, idea.get("notes") or [])
    actions = data.pop("actions", {}).get("actions", [])
    for index, action in enumerate(actions, 1):
        action.setdefault("id", f"act-{index}")
        action.setdefault("project_slug", project_id(action.get("project", "")))
    decisions = data.pop("decisions", {})
    opened = decisions.get("decisions") or []
    closed = decisions.get("closed") or []
    for decision in opened + closed:
        decision.setdefault("project_slug", project_id(decision.get("project", "")))
    schedule = data.pop("schedule", {"items": []})
    for index, item in enumerate(schedule.get("items") or [], 1):
        item.setdefault("id", f"schedule-{index}")
    counts = seed_records({"projects": projects, "ideas": ideas, "actions": actions,
                           "decisions": opened + closed, "schedule": schedule}, db)
    with db._connect() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for decision in closed:
            conn.execute("UPDATE decisions SET status='resolved', resolution=?, closed_at=? WHERE id=?",
                         (decision.get("resolution", ""), decision.get("closed_at", ""), decision["id"]))
        for idea in ideas:
            conn.execute("UPDATE ideas SET created_at=?, updated_at=?, shelved=? WHERE slug=?",
                         (idea["date"], idea["date"], int(bool(idea.get("shelved"))), idea["slug"]))
            conn.executemany("INSERT INTO idea_notes(idea_slug,date,text,source) VALUES(?,?,?,'dashboard')",
                             [(idea["slug"], note["date"], note["text"]) for note in idea["notes"]])
    data["project_order"] = [p["slug"] for p in projects]
    data["idea_order"] = [i["slug"] for i in ideas]
    data["idea_projects"] = {i["slug"]: i["project"] for i in ideas if i.get("project")}
    data["decision_order"] = [d["id"] for d in opened]
    data["action_order"] = [a["id"] for a in actions]
    db.set_kv(SNAPSHOT, data)
    return counts


def initialize(out: Path, source: Path | None) -> dict:
    """Initialize privately and publish the completed directory with one rename."""
    out = out.expanduser().resolve()
    if out.exists():
        raise FileExistsError(f"Instance already exists: {out}")
    if source is not None:
        source = source.expanduser().resolve()
        if out.is_relative_to(source):
            raise ValueError("Choose an output directory outside the Dashboard source")
    data = _load_source(source) if source else _sample()
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dashboard-", dir=out.parent) as temp:
        staged = Path(temp) / "instance"
        staged.mkdir(mode=0o700)
        cfg = SiteConfig(dashboard_view="private" if source else "demo", site_title="Loomind Dashboard",
                         db_path="loomind.db", display_time_zone="Asia/Shanghai",
                         modules={**DEFAULT_MODULES, "usage": True},
                         auth=AuthConfig(enabled=True, user_token=secrets.token_urlsafe(32),
                                         read_token=secrets.token_urlsafe(32), write_token=secrets.token_urlsafe(32),
                                         collector_tokens={"usage-tracker": secrets.token_urlsafe(32)}))
        db = LoomindDB(staged / cfg.db_path, cfg)
        counts = _store(data, db)
        path = staged / "site.json"
        path.touch(mode=0o600)
        path.write_text(cfg.model_dump_json(indent=2) + "\n", encoding="utf-8")
        staged.rename(out)
    return counts
