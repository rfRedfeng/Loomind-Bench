"""Shared page definitions and adapters for the existing business tables."""
from __future__ import annotations
import json
from pathlib import Path
from loomind_bench.core import page_bindings, page_files
from loomind_bench.i18n.messages import present_result
from loomind_bench.web.viewmodels import build_calendar_viewmodel

BUILTIN_DIR = Path(__file__).resolve().parent.parent / 'page_system' / 'pages'
SYSTEM_PAGES = [dict(id='connections', route='/connections', label='数据连接', kind='system'), dict(id='settings', route='/settings', label='设置', kind='system')]


def definitions(pages_dir):
    """Merge shipped pages with the user's copies.

    An instance copy wins. Editing a built-in page has to write somewhere, and
    the only writable place is `instance/`; if the packaged version took
    precedence the edit would look like it did nothing.

    A private page still cannot take over a system route (settings, connections)
    — those are wired in the frontend, not described by a page.json.
    """
    builtins = page_files.scan_pages(BUILTIN_DIR)
    custom = page_files.scan_pages(Path(pages_dir))

    system_ids = {p['id'] for p in SYSTEM_PAGES}
    system_routes = {p['route'] for p in SYSTEM_PAGES}

    by_id = {p['id']: p for p in builtins}
    overridden = {p['id'] for p in custom}
    merged = [p for p in builtins if p['id'] not in overridden]

    # Custom pages must not collide with a system id or route they do not own.
    for p in custom:
        if p['id'] in system_ids or p['route'] in system_routes:
            continue
        # 只调过布局的页面没有 instance 版 binding.json。绑定属于页面定义，
        # 不跟着布局走，所以这里回落到包里那份；否则组件会全部失去数据。
        base = by_id.get(p['id'])
        if base and not p.get('bindings'):
            p['bindings'] = base.get('bindings') or {}
        merged.append(p)

    # 绑定可以单独覆盖：用户只改数据来源时不需要连页面定义一起接管。
    # 三份文件各自独立判断，所以这里按 id 找 instance 版的 binding.json。
    pages_root = Path(pages_dir)
    for rec in merged:
        override = pages_root / rec['id'] / page_bindings.BINDING_FILE
        if override.exists():
            try:
                rec['bindings'] = page_bindings.load_binding(override)
            except page_bindings.BindingError as exc:
                raise page_files.PageFileError(str(exc))

    merged.sort(key=lambda r: (r.get('order', 100), r['id']))
    return merged


def business_data(page_id, db, cfg, locale=None):
    if page_id == 'overview':
        status = db.get_status()
        if locale:
            status = present_result(status, locale)
        projects = db.list_projects()
        focus = status.get('focus')
        return dict(summary=dict(projects=len(projects), available=len(status['available']), claimed=len(status['claimed']), blocked=len(status['blocked'])), focus=focus, blocked=status['blocked'], projects=[p for p in projects if not focus or p['slug'] != focus['slug']])
    if page_id == 'projects':
        projects = db.list_projects()
        return dict(main=[p for p in projects if p.get('is_main')], others=[p for p in projects if not p.get('is_main')])
    if page_id == 'ideas':
        return dict(ideas=db.list_ideas())
    if page_id == 'activity':
        return dict(items=db.get_timeline(days=14)['items'])
    if page_id == 'calendar':
        return dict(months=build_calendar_viewmodel(db.list_projects(), db.get_kv('schedule', {}), locale).get('months', []))
    if page_id == 'usage':
        row = db.get_plugin_data(cfg.usage_plugin_id)
        raw = row['payload'] if row else {}
        totals = raw.get('totals') or {}
        sources = raw.get('sources') or []
        values = {k: totals.get(k, sum(s.get(k, 0) or 0 for s in sources)) for k in ['tokens', 'cost', 'input', 'output']}
        return dict(totals=values, trend=[dict(label=k, value=v.get('total', 0) if isinstance(v, dict) else v) for k, v in sorted((raw.get('days') or {}).items())[-14:]], sources=[dict(s, name=s.get('name') or s.get('key', '')) for s in sources])
    raise KeyError(page_id)


def public_definition(rec, locale=''):
    return {k: v for k, v in dict(rec, label=page_files.label_for(rec, locale)).items() if k not in ('path', 'data')}
