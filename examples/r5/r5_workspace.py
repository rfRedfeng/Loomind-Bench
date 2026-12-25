"""Deterministic R5 example workspace (InkFrame · IF-07 review flow)."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict

from loomind_bench.config import load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.r5_store import R5Store

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent
MEDIA = ASSETS / "media"
FIXED_NOW = "2026-12-24T09:00:00+08:00"
TOKENS = {
    "owner": "r5-owner-token",
    "read": "r5-read-token",
    "write": "r5-write-token",
    "teacher": "r5-teacher-token",
    "student_a": "r5-student-a-token",
    "student_b": "r5-student-b-token",
    "agent_builder": "r5-agent-builder-token",
    "agent_builder_2": "r5-agent-builder-2-token",
    "agent_editor": "r5-agent-editor-token",
    "agent_reader": "r5-agent-reader-token",
    "agent_outsider": "r5-agent-outsider-token",
}


def read_seed() -> Dict[str, Any]:
    return json.loads((ASSETS / "seed.json").read_text(encoding="utf-8"))


def write_site_config(out_dir: Path, *, port: int = 8130, with_auth: bool = False) -> Path:
    auth: Dict[str, Any] = {"enabled": False}
    if with_auth:
        auth = {
            "enabled": True,
            "user_token": TOKENS["owner"],
            "read_token": TOKENS["read"],
            "write_token": TOKENS["write"],
            "users": {
                "teacher": {"token": TOKENS["teacher"], "name": "王老师", "role": "write"},
                "student-a": {"token": TOKENS["student_a"], "name": "学生甲", "role": "write"},
                "student-b": {"token": TOKENS["student_b"], "name": "学生乙", "role": "write"},
            },
            "agents": {
                "agent-builder": {"token": TOKENS["agent_builder"], "role": "write", "resources": ["projects", "r5:requests", "project:ink-frame"]},
                "agent-builder-2": {"token": TOKENS["agent_builder_2"], "role": "write", "resources": ["projects", "r5:requests", "project:ink-frame"]},
                "agent-editor": {"token": TOKENS["agent_editor"], "role": "write", "resources": ["project:ink-frame"]},
                "agent-reader": {"token": TOKENS["agent_reader"], "role": "read", "resources": ["project:ink-frame"]},
                "agent-outsider": {"token": TOKENS["agent_outsider"], "role": "write", "resources": ["project:tempo-note"]},
            },
        }
    site = {
        "site_title": "Loomind R5",
        "site_subtitle": "对话建板与方案审阅",
        "owner": "示例用户",
        "base_url": f"http://127.0.0.1:{port}",
        "host": "127.0.0.1",
        "port": port,
        "db_path": str((out_dir / "workspace.sqlite").resolve()),
        "display_time_zone": "Asia/Shanghai",
        "modules": {"usage": False},
        "semantic_search": {"enabled": False},
        "auth": auth,
    }
    path = out_dir / "site.json"
    path.write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _seed_projects(db: LoomindDB, projects: list[Dict[str, Any]]) -> None:
    with sqlite3.connect(db.db_path) as conn:
        for proj in projects:
            conn.execute(
                "INSERT OR IGNORE INTO projects (slug, name, kind, status, domain, deadline,"
                " what, goal, brief, doing, next, is_main, updated_at, revision)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (proj["slug"], proj["name"], proj.get("kind", "code"), proj.get("status", "进行"),
                 proj.get("domain", ""), proj.get("deadline", ""), proj.get("what", ""),
                 proj.get("goal", ""), proj.get("brief", ""), proj.get("doing", ""),
                 proj.get("next", ""), int(proj.get("is_main") or 0), FIXED_NOW),
            )


def _copy_media(out_dir: Path, r5: R5Store) -> None:
    r5.media_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(MEDIA.glob("*.svg")):
        dest = r5.media_dir / src.name
        if not dest.is_file() or dest.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dest)


def _seed_r5(r5: R5Store, seed: Dict[str, Any]) -> None:
    for slug, content in seed["contents"].items():
        if r5.content(slug) is None:
            r5.save_content(slug, content)
    existing_deliverables = {item["id"] for item in r5.deliverables()}
    for item in seed["deliverables"]:
        if item["id"] not in existing_deliverables:
            r5.save_deliverable(item)
    existing_evidence = {item["id"] for item in r5.evidence()}
    for item in seed["evidence"]:
        if item["id"] not in existing_evidence:
            r5.save_evidence(item)
    for spec in seed["documents"]:
        doc_id = spec["id"]
        if r5.document_row(doc_id) is not None:
            continue
        versions = spec["versions"]
        v1 = versions[0]
        r5.save_document({**spec["meta"], "id": doc_id}, blocks=v1["blocks"],
                         version_summary=v1.get("summary", ""), author=v1.get("author", ""))
        for version in versions[1:]:
            r5.create_version(
                doc_id, base_version=int(version["version"]) - 1, blocks=version["blocks"],
                summary=version.get("summary", ""), author=version.get("author", ""),
                request_id=f"r5-seed-{doc_id}-v{version['version']}",
            )
        with r5.db._connect() as conn:
            for version in versions:
                conn.execute(
                    "UPDATE r5_document_versions SET created_at=? WHERE doc_id=? AND version=?",
                    (version.get("created_at") or "", doc_id, int(version["version"])),
                )
            conn.execute(
                "UPDATE r5_documents SET created_at=?, updated_at=? WHERE id=?",
                (versions[0].get("created_at") or "", versions[-1].get("created_at") or "", doc_id),
            )
            conn.execute(
                "UPDATE r5_reviews SET updated_at=? WHERE doc_id=?",
                (versions[-1].get("created_at") or "", doc_id),
            )
        for index, ann in enumerate(spec.get("annotations") or []):
            r5.add_annotation(
                doc_id, {
                    "version": ann.get("version", versions[-1]["version"]),
                    "paragraph_id": ann["paragraph_id"],
                    "quote": ann["quote"],
                    "comment": ann["comment"],
                    "intent": ann.get("intent", "comment"),
                },
                author_id=ann.get("author_id", "seed:reviewer"),
                author_label=ann.get("author_label", "审阅人"),
                request_id=f"r5-seed-{doc_id}-ann-{index}",
            )


def _seed_members(db: LoomindDB, r5: R5Store) -> None:
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE projects SET visibility='private' WHERE slug='ink-frame'")
    existing = {(m["project_slug"], m["principal_id"]) for m in r5.members("ink-frame")}
    for principal_id, display, role in (
        ("human:teacher", "王老师", "owner"),
        ("human:student-a", "学生甲", "editor"),
    ):
        if ("ink-frame", principal_id) not in existing:
            r5.save_member("ink-frame", {"principal_id": principal_id, "display_name": display, "role": role})


def build_workspace(out_dir: Path, *, port: int = 8130, with_auth: bool = False) -> Any:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = write_site_config(out_dir, port=port, with_auth=with_auth)
    cfg = load_config(str(cfg_path))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    seed = read_seed()
    _seed_projects(db, seed["projects"])
    r5 = R5Store(db, out_dir)
    _copy_media(out_dir, r5)
    _seed_r5(r5, seed)
    if with_auth:
        _seed_members(db, r5)
    return cfg


def serve(out_dir: Path, port: int) -> None:
    import uvicorn
    from loomind_bench.web.server import create_app

    cfg = load_config(str(Path(out_dir) / "site.json"))
    uvicorn.run(create_app(config=cfg), host="127.0.0.1", port=port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build or serve the R5 InkFrame example workspace")
    parser.add_argument("--out", default="/tmp/loomind-r5-example")
    parser.add_argument("--port", type=int, default=8130)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    out_dir = Path(args.out)
    if args.serve:
        if not (out_dir / "site.json").is_file():
            build_workspace(out_dir, port=args.port)
        serve(out_dir, args.port)
        return
    build_workspace(out_dir, port=args.port)
    print(f"R5 example workspace built at {out_dir}")


if __name__ == "__main__":
    main()
