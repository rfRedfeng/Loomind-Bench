"""Command-line interface for Loomind v2."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import List, Optional

from loomind_bench.config import load_config
from loomind_bench.core.db import LoomindDB


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def cmd_init(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    demo_dir = _repo_root() / "examples" / "demo"
    cfg_dst = out_dir / "site.json"

    if cfg_dst.exists() and not args.force:
        print("Config already exists at %s (pass --force to overwrite)" % cfg_dst)
    else:
        raw = json.loads((demo_dir / "site.json").read_text(encoding="utf-8"))
        raw["db_path"] = "loomind.db"
        cfg_dst.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("Created config: %s" % cfg_dst)

    if args.demo:
        from loomind_bench.seed import seed_from_json

        cfg = load_config(str(cfg_dst))
        db = LoomindDB(cfg.resolved_db_path(), cfg)
        counts = seed_from_json(demo_dir / "seed.json", db)
        print("Seeded demo data into %s: %s" % (db.db_path, counts))
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    from loomind_bench.seed import seed_from_json

    cfg = load_config(args.config)
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    counts = seed_from_json(Path(args.file), db)
    st = db.get_status()
    print("Seeded from %s -> %s" % (args.file, db.db_path))
    print("Counts: %s" % counts)
    print("Available projects (%d): %s" % (
        len(st["available"]),
        ", ".join(x["slug"] for x in st["available"]),
    ))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    from loomind_bench.web.server import create_app

    cfg = load_config(args.config)
    host = args.host or cfg.host
    port = int(args.port or cfg.port)
    app = create_app(config=cfg)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from loomind_bench.agent.mcp import run_stdio

    cfg = load_config(args.config)
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    run_stdio(db, cfg)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    db_path = cfg.resolved_db_path()
    print("Config file : %s" % (cfg.config_file or "<default>"))
    print("Database    : %s (exists=%s)" % (db_path, db_path.exists()))
    if not db_path.exists():
        print("ERROR: Database does not exist yet. Run 'loomind init --demo' or 'loomind seed --file <seed.json>'.")
        return 1
    db = LoomindDB(db_path, cfg)
    if not db.health_check():
        print("ERROR: SQLite health check failed.")
        return 1
    st = db.get_status()
    projs = db.list_projects()
    plugins = db.list_plugin_data()
    print("Site title  : %s" % cfg.site_title)
    print("Projects    : %d total, %d available, %d claimed" % (len(projs), len(st["available"]), len(st["claimed"])))
    print("Decisions   : %d open" % len(st["blocked"]))
    print("Plugins     : %s" % (", ".join(plugins.keys()) if plugins else "none"))
    print("Status      : OK")
    return 0


def cmd_export_oss(args: argparse.Namespace) -> int:
    src_root = _repo_root()
    out_dir = Path(args.out).expanduser().resolve()
    if out_dir.exists():
        if not args.force:
            print("ERROR: Target %s exists (pass --force to overwrite)." % out_dir, file=sys.stderr)
            return 1
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ignore = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "*.db", "*.db-wal", "*.db-shm", ".pytest_cache", "config.json"
    )
    for folder in ("loomind", "plugins", "skills", "examples", "tests"):
        src = src_root / folder
        if src.exists():
            shutil.copytree(src, out_dir / folder, ignore=ignore)

    for fname in ("pyproject.toml", "babel.cfg"):
        src = src_root / fname
        if src.exists():
            shutil.copy2(src, out_dir / fname)

    public_docs = out_dir / "docs"
    public_docs.mkdir(exist_ok=True)
    for name in ("i18n-design.md", "i18n.md"):
        doc = src_root / "docs" / name
        if doc.exists():
            shutil.copy2(doc, public_docs / name)

    readme_oss = src_root / "README_OSS.md"
    if readme_oss.exists():
        shutil.copy2(readme_oss, out_dir / "README.md")

    gitignore = "\n".join(
        [
            ".venv/",
            "instance/",
            "loomind-oss/",
            "*.db",
            "*.db-wal",
            "*.db-shm",
            ".pytest_cache/",
            "__pycache__/",
            "*.pyc",
            "*.egg-info/",
            ".env",
        ]
    ) + "\n"
    (out_dir / ".gitignore").write_text(gitignore, encoding="utf-8")
    print("Exported clean open-source tree to %s" % out_dir)
    return 0


def cmd_i18n(args: argparse.Namespace) -> int:
    from loomind_bench.i18n.catalog import run_catalog_command
    return run_catalog_command(args.action)



def _site_path(args: argparse.Namespace) -> Path:
    """Resolve the site.json path used by the `page` subcommands."""
    from loomind_bench.config import find_config_path

    found = find_config_path(getattr(args, "config", None))
    if not found:
        raise SystemExit(
            "site.json not found. Run `loomind init --out instance` first, "
            "or pass --config /path/to/site.json"
        )
    return Path(found)


def cmd_page_new(args: argparse.Namespace) -> int:
    from loomind_bench.pages import PageScaffoldError, scaffold_page

    site = _site_path(args)
    try:
        result = scaffold_page(
            site, page_id=args.id, label=args.label, label_en=args.label_en or "",
            route=args.route or "", page_type=args.type, kv_key=args.kv_key or "",
            icon=args.icon or "", force=args.force,
        )
    except PageScaffoldError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    print("Created page %r" % result["id"])
    print("  route      %s" % result["route"])
    print("  template   %s" % result["template"])
    print("  data key   site_kv[%r]%s" % (
        result["kv_key"], " (seeded)" if result["db_seeded"] else " (already present)"))
    if result["replaced"]:
        print("  note       existing entry was replaced (--force)")
    print()
    print("Restart the server to pick it up, then open http://<host>:<port>%s" % result["route"])
    return 0


def cmd_page_list(args: argparse.Namespace) -> int:
    from loomind_bench.pages import PageScaffoldError, list_pages

    site = _site_path(args)
    try:
        rows = list_pages(site)
    except PageScaffoldError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    if not rows:
        print("No custom pages defined.")
        return 0
    print("%-16s %-16s %-20s %-8s %s" % ("ID", "ROUTE", "TEMPLATE", "OK", "KV KEY"))
    for r in rows:
        label = r.get("label")
        if isinstance(label, dict):
            label = "/".join(str(v) for v in label.values() if v)
        print("%-16s %-16s %-20s %-8s %s" % (
            r["id"], r["route"], r["template"],
            "yes" if r["template_exists"] else "MISSING", r["kv_key"] or "-"))
        if label:
            print("  label: %s" % label)
    return 0


def cmd_page_remove(args: argparse.Namespace) -> int:
    from loomind_bench.pages import PageScaffoldError, remove_page

    site = _site_path(args)
    try:
        result = remove_page(site, args.id, delete_template=args.delete_template)
    except PageScaffoldError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("Removed page %r from site.json" % result["id"])
    if result["template_deleted"]:
        print("  deleted template %s" % result["template_deleted"])
    else:
        print("  template kept on disk (pass --delete-template to remove it)")
    if args.drop_kv:
        import sqlite3
        site_data = json.loads(site.read_text(encoding="utf-8"))
        db_path = site.parent / (site_data.get("db_path") or "loomind.db")
        if db_path.exists():
            conn = sqlite3.connect(str(db_path))
            conn.execute("DELETE FROM site_kv WHERE key = ?", (args.id,))
            conn.commit()
            conn.close()
            print("  dropped site_kv[%r]" % args.id)
    return 0


def cmd_page_check(args: argparse.Namespace) -> int:
    from loomind_bench.pages import PageScaffoldError, check_pages

    site = _site_path(args)
    try:
        errors, warnings = check_pages(site)
    except PageScaffoldError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    for w in warnings:
        print("warning: %s" % w, file=sys.stderr)
    for e in errors:
        print("error: %s" % e, file=sys.stderr)

    if errors:
        print("\n%d error(s), %d warning(s)" % (len(errors), len(warnings)), file=sys.stderr)
        return 1
    if not warnings:
        print("All custom pages look good.")
    else:
        print("%d warning(s), no errors." % len(warnings))
    return 0


def cmd_page_migrate_labels(args: argparse.Namespace) -> int:
    from loomind_bench.pages import PageScaffoldError, migrate_labels

    site = _site_path(args)
    try:
        result = migrate_labels(site)
    except PageScaffoldError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if result["changed"]:
        print("Converted %d label(s) to locale mappings." % result["changed"])
        print('Add an "en-US" key to each to translate the navigation entry.')
    else:
        print("Nothing to migrate.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="loomind", description="Loomind v2 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_i18n = sub.add_parser("i18n", help="Extract, check or compile translation catalogs")
    p_i18n.add_argument("action", choices=("extract", "check", "compile"))
    p_i18n.set_defaults(func=cmd_i18n)

    p_init = sub.add_parser("init", help="Initialize an instance directory")
    p_init.add_argument("--out", default="instance", help="Target instance directory")
    p_init.add_argument("--demo", action="store_true", help="Seed with sample demo data")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing site.json")
    p_init.set_defaults(func=cmd_init)

    p_seed = sub.add_parser("seed", help="Seed SQLite database from a JSON seed file")
    p_seed.add_argument("--file", required=True, help="Path to seed JSON file")
    p_seed.add_argument("--config", default=None, help="Path to site.json")
    p_seed.set_defaults(func=cmd_seed)

    p_srv = sub.add_parser("serve", help="Start dynamic FastAPI + MCP web server")
    p_srv.add_argument("--config", default=None, help="Path to site.json")
    p_srv.add_argument("--host", default=None, help="Bind host")
    p_srv.add_argument("--port", type=int, default=None, help="Bind port")
    p_srv.set_defaults(func=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="Run MCP server on stdio")
    p_mcp.add_argument("--config", default=None, help="Path to site.json")
    p_mcp.set_defaults(func=cmd_mcp)

    p_doc = sub.add_parser("doctor", help="Check config and database health")
    p_doc.add_argument("--config", default=None, help="Path to site.json")
    p_doc.set_defaults(func=cmd_doctor)

    p_exp = sub.add_parser("export-oss", help="Export clean parameter-free open-source bundle")
    p_exp.add_argument("--out", required=True, help="Output directory")
    p_exp.add_argument("--force", action="store_true", help="Overwrite existing output directory")
    p_exp.set_defaults(func=cmd_export_oss)

    p_page = sub.add_parser("page", help="Manage instance-private custom pages")
    page_sub = p_page.add_subparsers(dest="page_cmd", required=True)

    p_pnew = page_sub.add_parser("new", help="Create a custom page (template + config + kv row)")
    p_pnew.add_argument("id", help="Page id, lowercase (e.g. fitness)")
    p_pnew.add_argument("--label", required=True, help="Navigation label (zh-CN)")
    p_pnew.add_argument("--label-en", default="", help="English navigation label")
    p_pnew.add_argument("--route", default="", help="URL route (default: /<id>)")
    p_pnew.add_argument("--type", default="list", choices=("list", "table", "kpi", "markdown"))
    p_pnew.add_argument("--kv-key", default="", help="site_kv key (default: <id>)")
    p_pnew.add_argument("--icon", default="", help="SVG path data for the nav icon")
    p_pnew.add_argument("--config", default=None, help="Path to site.json")
    p_pnew.add_argument("--force", action="store_true", help="Overwrite an existing page")
    p_pnew.set_defaults(func=cmd_page_new)

    p_plist = page_sub.add_parser("list", help="List custom pages and their templates")
    p_plist.add_argument("--config", default=None)
    p_plist.set_defaults(func=cmd_page_list)

    p_prm = page_sub.add_parser("remove", help="Remove a custom page from site.json")
    p_prm.add_argument("id")
    p_prm.add_argument("--delete-template", action="store_true")
    p_prm.add_argument("--drop-kv", action="store_true")
    p_prm.add_argument("--config", default=None)
    p_prm.set_defaults(func=cmd_page_remove)

    p_pchk = page_sub.add_parser("check", help="Validate custom page templates")
    p_pchk.add_argument("--config", default=None)
    p_pchk.set_defaults(func=cmd_page_check)

    p_pmig = page_sub.add_parser("migrate-labels", help="Convert plain labels to locale mappings")
    p_pmig.add_argument("--config", default=None)
    p_pmig.set_defaults(func=cmd_page_migrate_labels)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
