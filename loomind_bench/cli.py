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
    if not demo_dir.is_dir():
        import sysconfig
        demo_dir = Path(sysconfig.get_path("data")) / "share" / "loomind-bench" / "demo"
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


def cmd_dashboard_init(args: argparse.Namespace) -> int:
    from loomind_bench.dashboard.importer import initialize

    out = Path(args.out).expanduser().resolve()
    try:
        counts = initialize(out, Path(args.source) if args.source else None)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Dashboard initialization failed: {exc}", file=sys.stderr)
        return 2
    print(f"Created Dashboard instance: {out / 'site.json'}")
    print(f"Imported records: {counts}")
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
    folders = ("loomind_bench", "plugins", "skills", "examples", "tests")
    if out_dir == src_root or src_root.is_relative_to(out_dir) or any(out_dir.is_relative_to(src_root / name) for name in folders):
        print("ERROR: export target must not overwrite source directories.", file=sys.stderr)
        return 1
    readme = src_root / "README_OSS.md"
    if not readme.exists():
        readme = src_root / "README.md"
    required = [src_root / "loomind_bench", src_root / "pyproject.toml", src_root / "LICENSE", readme]
    if any(not path.exists() for path in required):
        print("ERROR: source package, pyproject, README and LICENSE are required.", file=sys.stderr)
        return 1
    if out_dir.exists():
        if not args.force:
            print("ERROR: Target %s exists (pass --force to overwrite)." % out_dir, file=sys.stderr)
            return 1
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    patterns = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "*.db*", "*.sqlite*", ".pytest_cache", "config.json",
        ".env", ".env.*", "node_modules", ".venv", "*.egg-info", "instance", "uploads",
    )
    def ignore(folder, names):
        return set(patterns(folder, names)) | {name for name in names if (Path(folder) / name).is_symlink()}
    for folder in folders:
        src = src_root / folder
        if src.exists():
            shutil.copytree(src, out_dir / folder, ignore=ignore)
    for fname in ("pyproject.toml", "babel.cfg", "LICENSE", "install.md", "install.sh"):
        src = src_root / fname
        if src.exists():
            shutil.copy2(src, out_dir / fname)
    shutil.copy2(readme, out_dir / "README.md")
    for name in ("i18n-design.md", "i18n.md", "architecture-2026-12-09/README.md", "page-system.md", "dashboard-demo.md", "semantic-discovery.md"):
        src = src_root / "docs" / name
        if src.is_file():
            target = out_dir / "docs" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)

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


def cmd_semantic(args: argparse.Namespace) -> int:
    from loomind_bench.semantic.index import SemanticIndex
    from loomind_bench.semantic.provider import SemanticUnavailable

    cfg = load_config(args.config)
    index = SemanticIndex(LoomindDB(cfg.resolved_db_path(), cfg))
    try:
        if args.action == "purge":
            result = index.purge(args.resource, args.id)
        else:
            if not 1 <= args.limit <= 64 or (args.id and not args.resource):
                raise ValueError("Use limit 1–64 and provide --resource with --id")
            if args.action == "rebuild":
                index.check_ready(args.resource)
                index.purge(args.resource, args.id)
            result = index.sync(args.resource, args.id, limit=args.limit)
    except (SemanticUnavailable, ValueError) as exc:
        print(f"Unavailable: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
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
    """Create a file-only workspace page; no database or site.json edits."""
    from loomind_bench.core.page_files import ID_RE
    from loomind_bench.core.page_store import _atomic_write
    from loomind_bench.core.layout import auto_place, stack_layout
    if not ID_RE.fullmatch(args.id):
        print('error: invalid page id', file=sys.stderr)
        return 2
    directory = _site_path(args).parent / 'pages' / args.id
    if directory.exists():
        print('error: page directory already exists; existing data and layouts are preserved', file=sys.stderr)
        return 2
    definition = dict(formatVersion=1, schemaVersion=1, revision='1', id=args.id, route=args.route or '/'+args.id, label=args.label, purpose='说明页面用途', when='业务数据更新时', schema=dict(type='object', required=['body'], properties=dict(body=dict(type='string'))), components=[dict(id='body',type='Markdown',bind='/body',props=dict(heading=args.label),defaultSize=[12,5],minSize=[3,2],maxSize=[12,20])])
    for name, value in [('page',definition),('data',dict(body='开始记录。')),('layout',dict(revision='0', desktop=auto_place(definition['components']),mobile=stack_layout(definition['components'])))]:
        _atomic_write(directory/(name+'.json'), json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    print('Created '+str(directory))
    return 0


def cmd_page_list(args: argparse.Namespace) -> int:
    from loomind_bench.core.page_runtime import definitions
    for rec in definitions(_site_path(args).parent/'pages'):
        print('%s  %s  %s' % (rec['id'], rec['route'], rec['purpose']))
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
    from loomind_bench.core.page_store import PageStore, PageError
    cfg = load_config(args.config)
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    try:
        result = PageStore(db, _site_path(args).parent/'pages').write_data(args.id, json.loads(args.json), args.revision)
    except (PageError, ValueError) as exc:
        print('error: '+str(exc),file=sys.stderr)
        return 2
    print(json.dumps(result,ensure_ascii=False))
    return 0


def cmd_workspace_build(args: argparse.Namespace) -> int:
    from loomind_bench.page_system.workspace import static_build
    snapshots = None
    if not args.pages:
        print('error: --pages is required; static exports must select their page scope',file=sys.stderr)
        return 2
    try:
        if args.snapshot:
            from datetime import datetime, timezone
            from loomind_bench.core.page_store import PageStore
            cfg=load_config(args.config)
            db=LoomindDB(cfg.resolved_db_path(),cfg)
            store=PageStore(db,_site_path(args).parent/'pages')
            snapshots={}
            for page_id in args.pages:
                current=store.read_data(page_id,locale=cfg.default_locale)
                snapshots[page_id]={
                    '__snapshot__':True,
                    'data':current['data'],
                    'revision':current.get('revision',0),
                    'updated':current.get('updated'),
                    'as_of':datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z'),
                }
        result=static_build(_site_path(args).parent,Path(args.out),args.pages,snapshots)
    except Exception as exc:
        print('error: '+str(exc),file=sys.stderr)
        return 2
    print('Built %d pages into %s'%(len(result),args.out))
    return 0


def cmd_page_check(args: argparse.Namespace) -> int:
    from loomind_bench.core.page_files import load_page_file
    from loomind_bench.page_system.workspace import inspect_page
    folder=_site_path(args).parent/'pages'/args.id
    try:
        rec=load_page_file(folder/'page.json')
        data=json.loads((folder/'data.json').read_text(encoding='utf-8'))
        layout=json.loads((folder/'layout.json').read_text(encoding='utf-8'))
        inspect_page(rec,data,layout,folder.parent.parent/'components')
    except Exception as exc:
        print('error: '+str(exc),file=sys.stderr)
        return 2
    print('Page schema, bindings, components and layouts OK: '+args.id)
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

    from loomind_bench.core.page_store import PageStore, PageError
    try:
        revision = args.revision if out.exists() else 0
        PageStore(None, site.parent/'pages').write_layout(args.id,layout,revision)
    except Exception as exc:
        print('error: '+str(exc),file=sys.stderr)
        return 2
    print("wrote %s (%d components, no overlaps)" % (out, len(desktop)))
    return 0


def cmd_component_build(args: argparse.Namespace) -> int:
    """Type-check trusted TSX before atomically replacing the IIFE artifact."""
    import subprocess
    import tempfile
    from loomind_bench.core.page_files import ID_RE
    if not __import__('re').fullmatch(r'[A-Za-z][A-Za-z0-9_-]*',args.id):
        print('error: invalid component id',file=sys.stderr)
        return 2
    folder=_site_path(args).parent/'components'/args.id
    repo=_repo_root()
    source=folder/'index.tsx'
    manifest=folder/'component.json'
    try:
        raw=json.loads(manifest.read_text(encoding='utf-8'))
        if raw['id']!=args.id:
            raise ValueError('component manifest id must match the folder name')
        # 新版清单用 inputs 声明每个输入；旧版只有一个 dataSchema。
        schema=raw.get('dataSchema') or (raw.get('inputs') or {}).get('data')
        if not schema:
            raise ValueError('component manifest needs inputs.data or dataSchema')
        import jsonschema
        jsonschema.Draft202012Validator.check_schema(schema)
        source.read_text(encoding='utf-8')
    except Exception as exc:
        print('error: '+str(exc),file=sys.stderr)
        return 2
    node=shutil.which('node')
    if not node:
        print('error: Node is required for component development',file=sys.stderr)
        return 2
    tools=repo/'web'/'node_modules'
    with tempfile.TemporaryDirectory(prefix='loomind-component-') as tmp:
        temp=Path(tmp)
        config=dict(compilerOptions=dict(target='ES2020',module='ESNext',moduleResolution='bundler',jsx='react',strict=True,noEmit=True,skipLibCheck=True,esModuleInterop=True,lib=['ES2020','DOM'],typeRoots=[str(tools/'@types')],baseUrl=str(repo/'web'),paths={'react':[str(tools/'@types/react')]}),files=[str(source.resolve())])
        (temp/'tsconfig.json').write_text(json.dumps(config),encoding='utf-8')
        result=subprocess.run([node,str(tools/'typescript/bin/tsc'),'-p',str(temp/'tsconfig.json')],capture_output=True,text=True)
        if result.returncode:
            print(result.stdout+result.stderr,file=sys.stderr)
            return result.returncode
        # Bridge React imports to the host's React 18 instance; never bundle a second copy.
        exports=['useState','useEffect','useMemo','useCallback','useRef','useReducer','useContext','useLayoutEffect','createElement','Fragment','Component','createContext','memo','forwardRef','useId','useSyncExternalStore']
        bridge='const React = window.React; export default React;\n'+''.join('export const %s = React.%s;\n'%(name,name) for name in exports)
        (temp/'react.js').write_text(bridge,encoding='utf-8')
        entry="import React from 'react'; import View from %s; window.__LOOMIND_COMPONENTS__ = window.__LOOMIND_COMPONENTS__ || {}; window.__LOOMIND_COMPONENTS__[%s] = View;"%(json.dumps(str(source.resolve())),json.dumps(args.id))
        (temp/'entry.tsx').write_text(entry,encoding='utf-8')
        result=subprocess.run([str(tools/'.bin/esbuild'),str(temp/'entry.tsx'),'--bundle','--format=iife','--jsx=transform','--jsx-factory=React.createElement','--jsx-fragment=React.Fragment','--inject:'+str(temp/'react.js'),'--alias:react='+str(temp/'react.js'),'--outfile='+str(temp/'index.js')],capture_output=True,text=True)
        if result.returncode:
            print(result.stderr,file=sys.stderr)
            return result.returncode
        from loomind_bench.core.page_store import _atomic_write
        _atomic_write(folder/'index.js',(temp/'index.js').read_text(encoding='utf-8'))
    print('Type-checked and built '+str(folder/'index.js'))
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

    p_dash = sub.add_parser("dashboard-init", help="Create a Dashboard instance from local content or a sample")
    p_dash.add_argument("--out", required=True, help="A new instance directory")
    p_dash.add_argument("--source", help="Dashboard checkout containing content/; omit for public sample data")
    p_dash.set_defaults(func=cmd_dashboard_init)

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

    p_semantic = sub.add_parser("semantic", help="Maintain the optional local vector index")
    p_semantic.add_argument("action", choices=("sync", "purge", "rebuild"))
    p_semantic.add_argument("--config", default=None)
    p_semantic.add_argument("--resource", choices=("projects", "ideas", "actions"))
    p_semantic.add_argument("--id")
    p_semantic.add_argument("--limit", type=int, default=32)
    p_semantic.set_defaults(func=cmd_semantic)

    p_exp = sub.add_parser("export-oss", help="Export clean parameter-free open-source bundle")
    p_exp.add_argument("--out", required=True, help="Output directory")
    p_exp.add_argument("--force", action="store_true", help="Overwrite existing output directory")
    p_exp.set_defaults(func=cmd_export_oss)

    p_build = sub.add_parser('build', help='Build a standalone static workspace without a database')
    p_build.add_argument('--out', required=True)
    p_build.add_argument('--config', default=None)
    p_build.add_argument('--pages', nargs='+', default=None)
    p_build.add_argument('--snapshot', action='store_true', help='Read latest committed PageStore values for every selected page')
    p_build.set_defaults(func=cmd_workspace_build)

    p_lay = sub.add_parser("layout", help="Validate or generate page layouts")
    lay_sub = p_lay.add_subparsers(dest="layout_cmd", required=True)

    p_lc = lay_sub.add_parser("check", help="Validate layout.json")
    p_lc.add_argument("id")
    p_lc.add_argument("--config", default=None)
    p_lc.set_defaults(func=cmd_layout_check)

    p_la = lay_sub.add_parser("auto", help="Generate a non-overlapping layout")
    p_la.add_argument("id")
    p_la.add_argument("--force", action="store_true")
    p_la.add_argument("--revision",type=int,default=None,help="Required when replacing an existing layout")
    p_la.add_argument("--config", default=None)
    p_la.set_defaults(func=cmd_layout_auto)

    p_component = sub.add_parser('component', help='Develop a reusable trusted TSX widget')
    component_sub = p_component.add_subparsers(dest='component_cmd', required=True)
    p_cb=component_sub.add_parser('build')
    p_cb.add_argument('id')
    p_cb.add_argument('--config',default=None)
    p_cb.set_defaults(func=cmd_component_build)

    p_page = sub.add_parser("page", help="Manage instance-private custom pages")
    page_sub = p_page.add_subparsers(dest="page_cmd", required=True)

    p_check = page_sub.add_parser('check', help='Validate schema, bindings, components and grid layouts')
    p_check.add_argument('id')
    p_check.add_argument('--config', default=None)
    p_check.set_defaults(func=cmd_page_check)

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
    p_pd.add_argument("--revision", type=int, required=True)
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
