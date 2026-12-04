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
    from loomind_bench.config import find_config_path

    found = find_config_path(getattr(args, "config", None))
    if not found:
        raise SystemExit(
            "site.json not found. Run `loomind init --out instance` first, "
            "or pass --config /path/to/site.json"
        )
    return Path(found)


def _seed_payload() -> dict:
    """Starting shape for a new custom page. All five blocks empty."""
    return {"note": "", "kpis": [], "table": {"columns": [], "rows": []}, "items": [], "body": ""}


def cmd_page_new(args: argparse.Namespace) -> int:
    import json as _json

    site = _site_path(args)
    data = _json.loads(site.read_text(encoding="utf-8"))
    pages = list(data.get("custom_pages") or [])

    page_id = args.id
    if not page_id or not page_id[0].islower() or not all(
        c.islower() or c.isdigit() or c in "_-" for c in page_id
    ):
        print("error: id must be lowercase letters/digits/_/- (%r)" % page_id, file=sys.stderr)
        return 2

    route = args.route or ("/" + page_id)
    for existing in pages:
        if existing.get("id") == page_id and not args.force:
            print("error: page %r already exists (use --force)" % page_id, file=sys.stderr)
            return 2
        if existing.get("route") == route and existing.get("id") != page_id:
            print("error: route %r already used by %r" % (route, existing.get("id")), file=sys.stderr)
            return 2

    label = {"zh-CN": args.label, "en-US": args.label_en} if args.label_en else args.label
    entry = {
        "id": page_id,
        "label": label,
        "route": route,
        "template": page_id + ".html",
        "kv_key": page_id,
    }

    replaced = False
    for i, existing in enumerate(pages):
        if existing.get("id") == page_id:
            pages[i] = entry
            replaced = True
            break
    if not replaced:
        pages.append(entry)

    data["custom_pages"] = pages
    site.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    seeded = False
    db_path = site.parent / (data.get("db_path") or "loomind.db")
    if db_path.exists():
        import sqlite3

        conn = sqlite3.connect(str(db_path))
        row = conn.execute("SELECT 1 FROM site_kv WHERE key = ?", (page_id,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO site_kv (key, value_json, updated_at) VALUES (?, ?, datetime('now'))",
                (page_id, json.dumps(_seed_payload(), ensure_ascii=False)),
            )
            conn.commit()
            seeded = True
        conn.close()

    print("Created page %r" % page_id)
    print("  route    %s" % route)
    print("  data key site_kv[%r]%s" % (page_id, " (seeded)" if seeded else " (exists)"))
    print()
    print("Add data with:")
    print("  sqlite3 %s \\" % db_path.relative_to(site.parent))
    print("    \"UPDATE site_kv SET value_json='{\\\"items\\\":[{\\\"title\\\":\\\"第一条\\\"}]}' WHERE key='%s'\"" % page_id)
    print()
    print("Or from Python: store.set_kv(%r, {...})" % page_id)
    return 0


def cmd_page_list(args: argparse.Namespace) -> int:
    import json as _json

    site = _site_path(args)
    data = _json.loads(site.read_text(encoding="utf-8"))
    pages = data.get("custom_pages") or []
    if not pages:
        print("No custom pages defined.")
        return 0

    db_path = site.parent / (data.get("db_path") or "loomind.db")
    keys = {}
    if db_path.exists():
        import sqlite3

        conn = sqlite3.connect(str(db_path))
        keys = {r[0]: r[1] for r in conn.execute("SELECT key, length(value_json) FROM site_kv")}
        conn.close()

    print("%-16s %-18s %-10s %s" % ("ID", "ROUTE", "KV SIZE", "LABEL"))
    for cp in pages:
        label = cp.get("label")
        if isinstance(label, dict):
            label = " / ".join(str(v) for v in label.values() if v)
        size = keys.get(cp.get("kv_key") or cp.get("id") or "", 0)
        print("%-16s %-18s %-10s %s" % (
            cp.get("id"), cp.get("route"), ("%d B" % size) if size else "empty", label or "-"))
    return 0


def cmd_page_remove(args: argparse.Namespace) -> int:
    import json as _json

    site = _site_path(args)
    data = _json.loads(site.read_text(encoding="utf-8"))
    pages = list(data.get("custom_pages") or [])
    keep = [p for p in pages if p.get("id") != args.id]
    if len(keep) == len(pages):
        print("error: no page with id %r" % args.id, file=sys.stderr)
        return 2

    data["custom_pages"] = keep
    site.write_text(_json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Removed page %r from site.json" % args.id)

    if args.drop_kv:
        db_path = site.parent / (data.get("db_path") or "loomind.db")
        if db_path.exists():
            import sqlite3

            conn = sqlite3.connect(str(db_path))
            conn.execute("DELETE FROM site_kv WHERE key = ?", (args.id,))
            conn.commit()
            conn.close()
            print("  dropped site_kv[%r]" % args.id)
    return 0


def cmd_page_build(args: argparse.Namespace) -> int:
    """Compile instance/pages/<id>.jsx into <id>.js that the SPA can load.

    The component uses the global `React` (the app already put it on window), so
    there is no import resolution and no node_modules on the user's machine.
    esbuild is looked up from PATH, then npx, so a machine with node works out of
    the box.
    """
    import shutil as _shutil
    import subprocess

    site = _site_path(args)
    page_dir = site.parent / "pages"
    src = page_dir / (args.id + ".jsx")
    out = page_dir / (args.id + ".js")

    if not src.exists():
        # Allow a plain .js source too — some agents write JS directly.
        alt = page_dir / (args.id + ".js.src")
        if alt.exists():
            src = alt
        else:
            print("error: no %s.jsx in %s" % (args.id, page_dir), file=sys.stderr)
            print("       write one first, then run this command again.", file=sys.stderr)
            return 2

    # Look for esbuild in PATH, then in the bundled web/ toolchain (vite ships
    # one), then fall back to npx. A user machine with node installed will have
    # at least one of these.
    esbuild = _shutil.which("esbuild")
    if not esbuild:
        repo = Path(__file__).resolve().parents[1]
        local = repo / "web" / "node_modules" / ".bin" / "esbuild"
        if local.exists():
            esbuild = str(local)
    if not esbuild:
        esbuild = _shutil.which("npx")
    if not esbuild:
        print(
            "error: esbuild not found.\n"
            "       Install node, then:  npm i -g esbuild\n"
            "       Or skip building — write plain JS that assigns to\n"
            "       window.__LOOMIND_PAGES__['%s'] and name the file %s.js"
            % (args.id, args.id),
            file=sys.stderr,
        )
        return 2

    cmd = [esbuild]
    if esbuild.endswith("npx"):
        cmd += ["--yes", "esbuild"]

    cmd += [
        str(src),
        "--bundle",
        "--format=iife",
        "--jsx=transform",
        "--jsx-factory=React.createElement",
        "--jsx-fragment=React.Fragment",
        "--target=es2020",
        "--outfile=" + str(out),
        "--log-level=warning",
    ]

    print("building %s → %s" % (src.name, out.name))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print("error: esbuild failed", file=sys.stderr)
        print((result.stderr or "").strip()[:800], file=sys.stderr)
        return result.returncode

    size = out.stat().st_size
    print("  ok  %s (%d bytes)" % (out.name, size))
    print()
    print("Reload the page to pick it up — the server serves it from /custom-pages/%s.js" % args.id)
    return 0


def cmd_page_data(args: argparse.Namespace) -> int:
    """Replace the data half of a page file, keeping label/route intact."""
    import json as _json

    site = _site_path(args)
    path = site.parent / "pages" / (args.id + ".json")
    if not path.exists():
        print("error: %s not found (run `loomind page new %s` first)" % (path, args.id),
              file=sys.stderr)
        return 2

    try:
        payload = _json.loads(args.json)
    except _json.JSONDecodeError as exc:
        print("error: --json is not valid JSON (%s)" % exc, file=sys.stderr)
        return 2

    if not isinstance(payload, dict):
        print("error: --json must be an object", file=sys.stderr)
        return 2

    current = _json.loads(path.read_text(encoding="utf-8"))
    for key in ("label", "route", "order", "hidden"):
        if key in current:
            payload.setdefault(key, current[key])

    path.write_text(_json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Updated %s" % path)
    return 0


def cmd_layout_check(args: argparse.Namespace) -> int:
    """Validate instance/pages/<id>/layout.json against the page's components."""
    from loomind_bench.core import page_files
    from loomind_bench.core.layout import check_layout, format_errors

    site = _site_path(args)
    page_dir = site.parent / "pages" / args.id
    layout_path = page_dir / "layout.json"

    if not layout_path.exists():
        print("error: %s not found" % layout_path, file=sys.stderr)
        return 2

    page_json = page_dir / "page.json"
    if not page_json.exists():
        print("error: %s not found" % page_json, file=sys.stderr)
        return 2
    rec = page_files.load_page_file(page_json)

    components = rec.get("components") or []
    layout = json.loads(layout_path.read_text(encoding="utf-8"))

    total = 0
    for bp, boxes in layout.items():
        if bp in ("revision", "version") or not isinstance(boxes, list):
            continue
        errors = check_layout(
            components, boxes, bp,
            enforce_width=(bp == "desktop"),
        )
        if errors:
            total += len(errors)
            print(format_errors(errors), file=sys.stderr)

    if total:
        return 1

    print("layout OK (%s)" % args.id)
    return 0


def cmd_layout_auto(args: argparse.Namespace) -> int:
    """Generate a non-overlapping layout from the declared components."""
    from loomind_bench.core import page_files
    from loomind_bench.core.layout import auto_place, check_layout, stack_layout

    site = _site_path(args)
    page_dir = site.parent / "pages" / args.id
    page_json = page_dir / "page.json"
    if not page_json.exists():
        print("error: %s not found" % page_json, file=sys.stderr)
        return 2
    rec = page_files.load_page_file(page_json)

    components = rec.get("components") or []
    if not components:
        print("error: page.json declares no components", file=sys.stderr)
        return 2

    desktop = auto_place(components, 12)
    mobile = stack_layout(components, 12)  # narrow screens: one per row, full width

    errors = check_layout(components, desktop, "desktop")
    if errors:
        print("error: auto layout failed validation (this is a bug)", file=sys.stderr)
        return 3

    layout = {"revision": "1", "desktop": desktop, "mobile": mobile}
    out = page_dir / "layout.json"
    if out.exists() and not args.force:
        print("error: %s exists, pass --force to overwrite" % out, file=sys.stderr)
        return 2

    out.write_text(json.dumps(layout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote %s (%d components, no overlaps)" % (out, len(desktop)))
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

    p_lay = sub.add_parser("layout", help="Validate or generate page layouts")
    lay_sub = p_lay.add_subparsers(dest="layout_cmd", required=True)

    p_lc = lay_sub.add_parser("check", help="Validate layout.json")
    p_lc.add_argument("id")
    p_lc.add_argument("--config", default=None)
    p_lc.set_defaults(func=cmd_layout_check)

    p_la = lay_sub.add_parser("auto", help="Generate a non-overlapping layout")
    p_la.add_argument("id")
    p_la.add_argument("--force", action="store_true")
    p_la.add_argument("--config", default=None)
    p_la.set_defaults(func=cmd_layout_auto)

    p_page = sub.add_parser("page", help="Manage instance-private custom pages")
    page_sub = p_page.add_subparsers(dest="page_cmd", required=True)

    p_pnew = page_sub.add_parser("new", help="Create a custom page (config + empty data row)")
    p_pnew.add_argument("id", help="Page id, lowercase (e.g. fitness)")
    p_pnew.add_argument("--label", required=True, help="Navigation label (zh-CN)")
    p_pnew.add_argument("--label-en", default="", help="English navigation label")
    p_pnew.add_argument("--route", default="", help="URL route (default: /<id>)")
    p_pnew.add_argument("--config", default=None)
    p_pnew.add_argument("--force", action="store_true", help="Overwrite an existing entry")
    p_pnew.set_defaults(func=cmd_page_new)

    p_pb = page_sub.add_parser("build", help="Compile <id>.jsx into a loadable <id>.js")
    p_pb.add_argument("id")
    p_pb.add_argument("--config", default=None)
    p_pb.set_defaults(func=cmd_page_build)

    p_pd = page_sub.add_parser("data", help="Replace a page's data from a JSON string")
    p_pd.add_argument("id")
    p_pd.add_argument("--json", required=True, help="JSON object, e.g. '{\"items\":[]}'")
    p_pd.add_argument("--config", default=None)
    p_pd.set_defaults(func=cmd_page_data)

    p_plist = page_sub.add_parser("list", help="List custom pages")
    p_plist.add_argument("--config", default=None)
    p_plist.set_defaults(func=cmd_page_list)

    p_prm = page_sub.add_parser("remove", help="Remove a custom page from site.json")
    p_prm.add_argument("id")
    p_prm.add_argument("--drop-kv", action="store_true", help="Also delete its data row")
    p_prm.add_argument("--config", default=None)
    p_prm.set_defaults(func=cmd_page_remove)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
