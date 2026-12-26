"""Shared page definitions and adapters for the existing business tables."""
from __future__ import annotations
import json
from datetime import date, timedelta
from pathlib import Path
from loomind_bench.core import page_bindings, page_files
from loomind_bench.i18n.messages import present_result
from loomind_bench.web.viewmodels import build_calendar_viewmodel

BUILTIN_DIR = Path(__file__).resolve().parent.parent / 'page_system' / 'pages'
SYSTEM_PAGES = [dict(id='connections', route='/connections', label='数据连接', kind='system'), dict(id='settings', route='/settings', label='设置', kind='system')]
BUSINESS_VIEW_IDS = frozenset({'overview', 'projects', 'ideas', 'activity', 'calendar', 'usage'})


def has_business_view(page_id):
    """Whether a page id is backed by a read-only business projection.

    The answer is part of the backend data contract. It must not depend on
    whether the page definition currently comes from the package or an
    instance override.
    """
    return page_id in BUSINESS_VIEW_IDS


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


def usage_data(db, cfg, locale=None):
    """用量的完整视图：指标卡、进度条、热力图、分层柱、来源表。

    老版本在 web_render.build_usage_viewmodel 里算这些，换成页面系统之后
    只剩 totals/trend/sources 三个粗数，页面上的今日/昨日/近7天/日均、
    26 周热力图、按 agent 分层的柱图全没了。这里按老口径重算一遍。
    """
    if hasattr(db, "get_connections"):
        from loomind_bench.core.business_ops.observability import usage_snapshot
        snapshot = usage_snapshot(db, locale)
    else:  # Keep the read-model adapter usable with simple data sources.
        row = db.get_plugin_data(cfg.usage_plugin_id)
        snapshot = {
            "plugin_id": cfg.usage_plugin_id,
            "health": "unverified" if row else "empty",
            "snapshot_at": row.get("updated_at") if row else None,
            "report_status": row.get("status") if row else None,
            "error": row.get("error", "") if row else "",
            "retained_snapshot": bool(row),
            "connection": None,
            "raw": row.get("payload") if row else None,
        }
    raw = snapshot.get('raw') or {}
    totals_raw = raw.get('totals') or {}
    sources = raw.get('sources') or []
    days = raw.get('days') or {}
    day_cost = raw.get('day_cost') or {}

    values = {k: totals_raw.get(k, sum(s.get(k, 0) or 0 for s in sources))
              for k in ('tokens', 'cost', 'input', 'output')}

    def day_tokens(key):
        slot = days.get(key)
        if isinstance(slot, dict):
            return int(slot.get('total') or 0)
        return int(slot or 0)

    def by_day(key):
        slot = days.get(key)
        return (slot.get('byd') or {}) if isinstance(slot, dict) else {}

    def human(n):
        try:
            v = int(n or 0)
        except (TypeError, ValueError):
            v = 0
        if v >= 100_000_000:
            return '%.2f 亿' % (v / 100_000_000.0)
        if v >= 10_000:
            return '%.2f 万' % (v / 10_000.0)
        return '{:,}'.format(v)

    def money(n):
        try:
            return '$%.2f' % float(n or 0)
        except (TypeError, ValueError):
            return '$0.00'

    today = date.today()
    tkey = today.strftime('%Y-%m-%d')
    ykey = (today - timedelta(days=1)).strftime('%Y-%m-%d')
    t_tok, y_tok = day_tokens(tkey), day_tokens(ykey)
    t_cost, y_cost = float(day_cost.get(tkey) or 0), float(day_cost.get(ykey) or 0)

    last7 = [(today - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(7)]
    w7 = sum(day_tokens(k) for k in last7)
    w7c = sum(float(day_cost.get(k) or 0) for k in last7)
    active7 = len([k for k in last7 if day_tokens(k) > 0])
    active = len([k for k in days if day_tokens(k) > 0]) or 1
    total_tok = int(values['tokens'] or 0)

    if y_tok <= 0:
        delta, tone = ('新增', 'up') if t_tok > 0 else ('—', 'flat')
    else:
        ratio = 100.0 * (t_tok - y_tok) / y_tok
        delta, tone = ('↑ %.0f%%' % ratio, 'up') if ratio >= 0 else ('↓ %.0f%%' % abs(ratio), 'down')

    tiles = [
        dict(label='今日', value=human(t_tok), delta=delta, tone=tone,
             note='%s · 对比昨日 %s' % (money(t_cost), human(y_tok))),
        dict(label='昨日', value=human(y_tok), delta='', tone='flat', note=money(y_cost)),
        dict(label='近 7 天', value=human(w7), delta='', tone='flat',
             note='%s · %d 天有使用' % (money(w7c), active7)),
        dict(label='累计', value=human(total_tok), delta='', tone='flat',
             note='%s · %d 个活跃日' % (money(values['cost']), active)),
        dict(label='日均', value=human(total_tok / active if active else 0), delta='', tone='flat',
             note='累计 ÷ 活跃天数'),
    ]

    health_labels = {
        "ok": ("采集成功", "up"),
        "empty": ("尚未上报", "flat"),
        "unverified": ("待验证", "flat"),
        "partial": ("部分成功", "flat"),
        "failed": ("采集失败", "down"),
        "stale": ("数据过期或已离线", "down"),
    }
    label, tone = health_labels[snapshot["health"]]
    stamp = snapshot["snapshot_at"] or "等待采集器发送快照"
    note = f"保留的快照 · {stamp}" if snapshot["retained_snapshot"] else stamp
    tiles.insert(0, dict(label="采集状态", value=label, tone=tone, note=note))

    avg7 = (w7 / 7.0) if w7 else 0
    pct = int(min(100, round(100.0 * t_tok / avg7))) if avg7 else 0
    bar_tone = 'good' if pct < 90 else ('warn' if pct < 130 else 'bad')

    # 色阶按分位数切，避免一条特别大的日子把整张图拉平
    vals = sorted(day_tokens(k) for k in days if day_tokens(k) > 0)
    q1 = vals[int(len(vals) * 0.25)] if vals else 1
    q2 = vals[int(len(vals) * 0.55)] if vals else 1
    q3 = vals[int(len(vals) * 0.85)] if vals else 1

    def level(v):
        if v <= 0:
            return 0
        if v >= q3:
            return 4
        if v >= q2:
            return 3
        if v >= q1:
            return 2
        return 1

    palette = ['#4c8dff', '#f0883e', '#3fb950', '#d2a8ff', '#f778ba',
               '#39c5cf', '#e3b341', '#ff7b72', '#8b949e', '#a5d6ff']
    color_of = {s.get('key'): palette[i % len(palette)] for i, s in enumerate(sources)}
    name_of = {s.get('key'): (s.get('name') or s.get('key')) for s in sources}

    start = (today - timedelta(days=today.weekday())) - timedelta(days=25 * 7)
    cells = []
    cur = start
    while cur <= today:
        key = cur.strftime('%Y-%m-%d')
        v = day_tokens(key)
        parts = sorted(by_day(key).items(), key=lambda kv: -kv[1])[:5]
        detail = '%s · %s tokens · %s' % (key, '{:,}'.format(v), money(day_cost.get(key) or 0))
        detail += (' ｜ ' + ' · '.join('%s %s' % (name_of.get(k, k), human(n)) for k, n in parts)) if parts else ' ｜ 无记录'
        cells.append(dict(date=key, level=level(v), title=detail))
        cur += timedelta(days=1)

    recent14 = [(today - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(13, -1, -1)]
    maxv = max([day_tokens(k) for k in recent14] or [1]) or 1
    bars = []
    for key in recent14:
        segs = [dict(name=name_of.get(k, k), color=color_of.get(k, '#666'),
                     value=float(n), height=round(max(1.5, 100.0 * n / maxv), 1),
                     title='%s %s' % (name_of.get(k, k), human(n)))
                for k, n in sorted(by_day(key).items(), key=lambda kv: -kv[1])]
        bars.append(dict(label=key[5:], total=human(day_tokens(key)) if day_tokens(key) else '', segs=segs))

    legend = [dict(name=s.get('name') or s.get('key'), color=color_of.get(s.get('key'), '#666'))
              for s in sources]

    src_rows = []
    base = total_tok or 1
    for s in sources:
        key = s.get('key')
        t_all = int(s.get('tokens') or 0)
        src_rows.append(dict(
            name=s.get('name') or key, color=color_of.get(key, '#666'),
            today=human(int((by_day(tkey) or {}).get(key) or 0)),
            w7=human(sum(int((by_day(k) or {}).get(key) or 0) for k in last7)),
            tokens=human(t_all), cost=money(s.get('cost')),
            share=int(round(100.0 * t_all / base)),
        ))

    return dict(
        snapshot={key: value for key, value in snapshot.items() if key != 'raw'},
        raw=raw,
        totals=values, tiles=tiles,
        progress=dict(label='今天已用 %s tokens' % human(t_tok),
                      right='近 7 天日均 %s' % human(avg7),
                      pct=pct, tone=bar_tone,
                      note='相当于日均的 %d%%' % pct),
        heat=dict(title='每日用量 · 近 26 周', hint='点格子看当天明细', cells=cells),
        bars=dict(title='每日 Token · 近 14 天', hint='按 agent 分层', cols=bars, legend=legend),
        trend=[dict(label=k, value=day_tokens(k)) for k in sorted(days)[-14:]],
        sources=src_rows,
    )


def _r6_projections(db, visible):
    """Read-only collaboration projections for standard components & custom panels (graceful fallback)."""
    runs, handoffs, tasks = [], [], []
    try:
        with db._connect() as conn:
            has_runs = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_runs'").fetchone()
            if has_runs:
                for row in conn.execute(
                    "SELECT run_id, project_slug, workflow_id, task_id, actor_label, status, liveness, current_action, started_at, expires_at "
                    "FROM r6_runs WHERE status IN ('claimed','working','waiting_human','waiting_dependency','paused','offline') "
                    "ORDER BY started_ts DESC LIMIT 20"
                ).fetchall():
                    if row["project_slug"] in visible:
                        runs.append(dict(row))
            has_hf = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_handoffs'").fetchone()
            if has_hf:
                for row in conn.execute(
                    "SELECT handoff_id, source_project, source_task, target_project, target_task, summary, status, created_at "
                    "FROM r6_handoffs ORDER BY created_ts DESC LIMIT 20"
                ).fetchall():
                    if row["target_project"] in visible and row["source_project"] in visible:
                        handoffs.append(dict(row))
            has_tasks = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r6_tasks'").fetchone()
            if has_tasks:
                for row in conn.execute(
                    "SELECT project_slug, workflow_id, task_id, title, status, due FROM r6_tasks WHERE status!='removed' AND due!='' ORDER BY due ASC LIMIT 20"
                ).fetchall():
                    if row["project_slug"] in visible:
                        tasks.append(dict(row))
    except Exception:
        return dict(collab_runs=[], collab_handoffs=[], unified_schedule=[])
    return dict(collab_runs=runs, collab_handoffs=handoffs, unified_schedule=tasks)


def business_data(page_id, db, cfg, locale=None, project_filter=None, principal=None):
    if page_id == 'usage':
        return usage_data(db, cfg, locale)
    projects = db.list_projects(include_children=page_id == "projects" and principal is not None)
    if project_filter is not None:
        projects = [p for p in projects if project_filter(p)]
    visible = {p.get('slug') for p in projects}
    if page_id == 'overview':
        status = db.get_status()
        recent = db.get_timeline(days=14)['items']
        if project_filter is not None:
            status = dict(status)
            if status.get('focus') and status['focus'].get('slug') not in visible:
                status['focus'] = None
            for key in ('available', 'claimed'):
                status[key] = [item for item in (status.get(key) or []) if item.get('slug') in visible]
            status['blocked'] = [d for d in (status.get('blocked') or [])
                                 if not d.get('project') or d.get('project') in visible]
            recent = [item for item in recent if not item.get('slug') or item.get('slug') in visible]
        if locale:
            status = present_result(status, locale)
        focus = status.get('focus')
        if focus:
            full = next((p for p in projects if p['slug'] == focus['slug']), {})
            focus = dict(full, **focus)
        ideas = db.list_ideas()
        r6_proj = _r6_projections(db, visible)
        return dict(
            summary=dict(projects=len(projects), available=len(status['available']), claimed=len(status['claimed']), blocked=len(status['blocked']), ideas=len(ideas), days_left=focus.get('days_left') if focus else None),
            focus=focus, blocked=status['blocked'],
            projects=[p for p in projects if not focus or p['slug'] != focus['slug']],
            recent=recent[:6], ideas=ideas[:4],
            collab_runs=r6_proj['collab_runs'],
            collab_handoffs=r6_proj['collab_handoffs'],
            unified_schedule=r6_proj['unified_schedule'],
        )
    if page_id == 'projects':
        if principal is not None:
            from .r8_covers import attach_covers
            from .r8_schedule import project_unscheduled_counts
            counts = project_unscheduled_counts(db, visible)
            attach_covers(db, principal, 'projects', projects)
            prefs = db.project_preferences(principal.principal_id, visible)
            with db._connect() as conn:
                delivery = {}
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='r5_deliverables'").fetchone():
                    for item in conn.execute("SELECT project_slug,due_delivery FROM r5_deliverables ORDER BY sort_order,id"):
                        delivery.setdefault(item["project_slug"], item["due_delivery"])
            for row in projects:
                row['unscheduled_count'] = counts.get(row['slug'], 0)
                row['preferences'] = prefs.get(row['slug'], {})
                row['due_delivery'] = delivery.get(row['slug']) or row.get('deadline') or ''
            top = [p for p in projects if not p.get('parent')]
            return dict(main=[p for p in top if p.get('is_main')], others=[p for p in top if not p.get('is_main')],
                        children=[p for p in projects if p.get('parent')],
                        layout=prefs.get('', {}).get('layout', 'gallery'), can_personalize='write' in principal.permissions)
        return dict(main=[p for p in projects if p.get('is_main')], others=[p for p in projects if not p.get('is_main')])
    if page_id == 'ideas':
        return dict(ideas=db.list_ideas())
    if page_id == 'activity':
        items = db.get_timeline(days=14)['items']
        if project_filter is not None:
            items = [item for item in items if not item.get('slug') or item.get('slug') in visible]
        return dict(items=items)
    if page_id == 'calendar':
        r6_proj = _r6_projections(db, visible)
        return dict(months=build_calendar_viewmodel(projects, db.get_kv('schedule', {}), locale).get('months', []),
                    unified_schedule=r6_proj['unified_schedule'])
    raise KeyError(page_id)


def public_definition(rec, locale=''):
    return {k: v for k, v in dict(rec, label=page_files.label_for(rec, locale)).items() if k not in ('path', 'data')}
