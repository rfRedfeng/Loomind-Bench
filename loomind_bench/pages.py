"""Scaffolding for instance-private pages (`custom_pages`).

Everything here operates on the *instance* directory: it writes templates into
``instance/pages/``, records the entry in ``site.json`` and seeds a ``site_kv``
row. The core rendering path is untouched — ``server.py`` already mounts whatever
is listed in ``custom_pages``.

Design goals, in order:

1. A user who does not know JSON or Jinja can add a page with one command.
2. A mistake fails loudly at validation time, not as a blank page later.
3. Generated templates use only core CSS classes, so pages look consistent.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PAGE_TYPES = ("list", "table", "kpi", "markdown")

# Shared scaffolding: every generated page extends base.html and uses the same
# header + empty-state markup, so all instance pages share one visual grammar.
_HEAD = """{{% extends "base.html" %}}
{{% block content %}}
<section class="page-head">
  <h1>{title}</h1>
  <p class="lede">{{{{ data.note or '{lede}' }}}}</p>
</section>
"""

_LIST_BODY = """
{{% set items = data.get('items', []) if data else [] %}}
{{% if not items %}}
<div class="card"><p class="empty">{empty}</p></div>
{{% else %}}
<div class="stack">
  {{% for it in items %}}
  <article class="card">
    <div class="row-between">
      <b>{{{{ it.title or '—' }}}}</b>
      {{{{ it.date or '' }}}}
    </div>
    {{% if it.body %}}<div class="md">{{{{ md_to_html(it.body) }}}}</div>{{% endif %}}
    {{% if it.tags %}}<div class="chips">{{% for t in it.tags %}}<span class="chip">{{{{ t }}}}</span>{{% endfor %}}</div>{{% endif %}}
  </article>
  {{% endfor %}}
</div>
{{% endif %}}
"""

_TABLE_BODY = """
{{% set columns = data.get('columns', []) %}}
{{% set rows = data.get('rows', []) if data else [] %}}
{{% if not rows %}}
<div class="card"><p class="empty">{empty}</p></div>
{{% else %}}
<div class="card">
  <div class="table-wrap">
    <table class="dt">
      <thead><tr>
        {{% if columns %}}
          {{% for c in columns %}}<th>{{{{ c.label if c is mapping else c }}}}</th>{{% endfor %}}
        {{% else %}}
          {{% for k in rows[0].keys() %}}<th>{{{{ k }}}}</th>{{% endfor %}}
        {{% endif %}}
      </tr></thead>
      <tbody>
        {{% for r in rows %}}
        <tr>
          {{% if columns %}}
            {{% for c in columns %}}<td>{{{{ r.get(c.key if c is mapping else c, '') }}}}</td>{{% endfor %}}
          {{% else %}}
            {{% for v in r.values() %}}<td>{{{{ v }}}}</td>{{% endfor %}}
          {{% endif %}}
        </tr>
        {{% endfor %}}
      </tbody>
    </table>
  </div>
</div>
{{% endif %}}
"""

_KPI_BODY = """
{{% set cards = (data.get('kpi') or {{}}).get('cards', []) if data else [] %}}
{{% set groups = data.get('groups', []) if data else [] %}}
{{% if not cards and not groups %}}
<div class="card"><p class="empty">{empty}</p></div>
{{% else %}}
{{% if cards %}}
<div class="kpi-grid">
  {{% for c in cards %}}
  <div class="kpi-card"><div class="kpi-k">{{{{ c.label }}}}</div><div class="kpi-v">{{{{ c.value }}}}</div></div>
  {{% endfor %}}
</div>
{{% endif %}}
{{% for g in groups %}}
<details class="acc"{{% if loop.first %}} open{{% endif %}}>
  <summary>{{{{ g.title }}}}</summary>
  <div class="acc-body">
    {{% if g.body %}}<div class="md">{{{{ md_to_html(g.body) }}}}</div>{{% endif %}}
    {{% if g.items %}}
    <div class="table-wrap"><table class="dt"><tbody>
      {{% for it in g.items %}}<tr><th>{{{{ it.label }}}}</th><td>{{{{ it.value }}}}</td></tr>{{% endfor %}}
    </tbody></table></div>
    {{% endif %}}
  </div>
</details>
{{% endfor %}}
{{% endif %}}
"""

_MARKDOWN_BODY = """
{{% if not data or not data.get('body') %}}
<div class="card"><p class="empty">{empty}</p></div>
{{% else %}}
<article class="card"><div class="md">{{{{ md_to_html(data.get('body')) }}}}</div></article>
{{% endif %}}
"""

_BODIES = {
    "list": _LIST_BODY,
    "table": _TABLE_BODY,
    "kpi": _KPI_BODY,
    "markdown": _MARKDOWN_BODY,
}

# Starting data shape per type, so the page renders something sensible immediately.
_SEEDS: Dict[str, Dict[str, Any]] = {
    "list": {"note": "", "items": []},
    "table": {"note": "", "columns": [], "rows": []},
    "kpi": {"note": "", "kpi": {"cards": []}, "groups": []},
    "markdown": {"note": "", "body": ""},
}


class PageScaffoldError(Exception):
    """Raised when scaffolding cannot proceed; message is user-facing."""


def _slug_ok(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9_-]{1,29}", value or ""))


def render_template(page_type: str, title: str, lede: str, empty: str) -> str:
    if page_type not in _BODIES:
        raise PageScaffoldError(
            "unknown page type %r (choose from: %s)" % (page_type, ", ".join(PAGE_TYPES))
        )
    head = _HEAD.format(title=title, lede=lede or "在这里记录。")
    body = _BODIES[page_type].format(empty=empty or "还没有内容。")
    return head + body + "{% endblock %}\n"


def _load_site(site_path: Path) -> Dict[str, Any]:
    try:
        return json.loads(site_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PageScaffoldError(
            "site.json not found at %s — run `loomind init --out <dir>` first" % site_path
        )
    except json.JSONDecodeError as exc:
        raise PageScaffoldError("site.json is not valid JSON (%s)" % exc)


def _save_site(site_path: Path, data: Dict[str, Any]) -> None:
    site_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def scaffold_page(
    site_path: Path,
    page_id: str,
    label: str,
    label_en: str = "",
    route: str = "",
    page_type: str = "list",
    kv_key: str = "",
    icon: str = "",
    force: bool = False,
) -> Dict[str, Any]:
    """Create a page: template file + site.json entry + empty kv row."""
    if not _slug_ok(page_id):
        raise PageScaffoldError(
            "id must be lowercase letters/digits/_/- and 2-30 chars (got %r)" % page_id
        )
    if page_type not in _BODIES:
        raise PageScaffoldError(
            "unknown type %r (choose from: %s)" % (page_type, ", ".join(PAGE_TYPES))
        )

    route = route or ("/" + page_id)
    if not re.fullmatch(r"/[a-z][a-z0-9_-]*", route):
        raise PageScaffoldError(
            "route must look like /fitness (lowercase, no trailing slash): %r" % route
        )

    site = _load_site(site_path)
    pages: List[Dict[str, Any]] = list(site.get("custom_pages") or [])

    for existing in pages:
        if existing.get("id") == page_id:
            if not force:
                raise PageScaffoldError(
                    "page id %r already exists (use --force to overwrite the template)" % page_id
                )
        if existing.get("route") == route and existing.get("id") != page_id:
            raise PageScaffoldError(
                "route %r is already used by page %r" % (route, existing.get("id"))
            )

    # Template goes next to site.json, in the configured templates dir.
    tpl_dir = site.get("extra_templates_dir") or "pages"
    tpl_dir_path = (site_path.parent / tpl_dir).resolve()
    tpl_dir_path.mkdir(parents=True, exist_ok=True)
    tpl_file = tpl_dir_path / ("%s.html" % page_id)

    if tpl_file.exists() and not force:
        raise PageScaffoldError(
            "template %s already exists (use --force to overwrite)" % tpl_file
        )

    tpl_file.write_text(
        render_template(page_type, label, "", ""), encoding="utf-8"
    )

    kv_key = kv_key or page_id
    entry: Dict[str, Any] = {
        "id": page_id,
        "label": {"zh-CN": label, "en-US": label_en} if label_en else label,
        "route": route,
        "template": "%s.html" % page_id,
        "kv_key": kv_key,
        "page_class": "page--read" if page_type == "markdown" else "page--wide",
    }
    if icon:
        entry["icon"] = icon

    replaced = False
    for idx, existing in enumerate(pages):
        if existing.get("id") == page_id:
            pages[idx] = entry
            replaced = True
            break
    if not replaced:
        pages.append(entry)

    site["custom_pages"] = pages
    if "extra_templates_dir" not in site:
        site["extra_templates_dir"] = tpl_dir
    _save_site(site_path, site)

    # Seed an empty kv row so the page has a stable shape from the first visit.
    db_seeded = False
    db_path = site_path.parent / (site.get("db_path") or "loomind.db")
    if db_path.exists():
        try:
            import sqlite3

            conn = sqlite3.connect(str(db_path))
            existing = conn.execute(
                "SELECT 1 FROM site_kv WHERE key = ?", (kv_key,)
            ).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO site_kv (key, value_json, updated_at) VALUES (?, ?, datetime('now'))",
                    (kv_key, json.dumps(_SEEDS[page_type], ensure_ascii=False)),
                )
                conn.commit()
                db_seeded = True
            conn.close()
        except Exception as exc:  # pragma: no cover - defensive
            raise PageScaffoldError("template and config written, but seeding kv failed: %s" % exc)

    return {
        "id": page_id,
        "route": route,
        "template": str(tpl_file),
        "kv_key": kv_key,
        "type": page_type,
        "replaced": replaced,
        "db_seeded": db_seeded,
    }


def list_pages(site_path: Path) -> List[Dict[str, Any]]:
    site = _load_site(site_path)
    tpl_dir = (site_path.parent / (site.get("extra_templates_dir") or "pages")).resolve()
    out = []
    for cfg in site.get("custom_pages") or []:
        tpl = tpl_dir / str(cfg.get("template") or "")
        out.append(
            {
                "id": cfg.get("id"),
                "route": cfg.get("route"),
                "template": cfg.get("template"),
                "template_exists": tpl.exists(),
                "kv_key": cfg.get("kv_key") or "",
                "label": cfg.get("label"),
            }
        )
    return out


def remove_page(site_path: Path, page_id: str, delete_template: bool = False) -> Dict[str, Any]:
    site = _load_site(site_path)
    pages = list(site.get("custom_pages") or [])
    keep = [p for p in pages if p.get("id") != page_id]
    if len(keep) == len(pages):
        raise PageScaffoldError("no page with id %r" % page_id)

    target = next(p for p in pages if p.get("id") == page_id)
    site["custom_pages"] = keep
    _save_site(site_path, site)

    deleted = ""
    if delete_template and target.get("template"):
        tpl_dir = (site_path.parent / (site.get("extra_templates_dir") or "pages")).resolve()
        tpl = tpl_dir / str(target["template"])
        if tpl.exists():
            tpl.unlink()
            deleted = str(tpl)

    return {"id": page_id, "removed": True, "template_deleted": deleted}


_EXTENDS = re.compile(r"{%\s*extends\s+[\"']base\.html[\"']\s*%}")
_BLOCK = re.compile(r"{%\s*block\s+content\s*%}")
_UNKNOWN_VAR = re.compile(r"{{{\s*data\b")


def check_pages(site_path: Path) -> Tuple[List[str], List[str]]:
    """Validate every custom page template. Returns (errors, warnings)."""
    errors: List[str] = []
    warnings: List[str] = []
    try:
        site = _load_site(site_path)
    except PageScaffoldError as exc:
        return [str(exc)], []

    tpl_dir = (site_path.parent / (site.get("extra_templates_dir") or "pages")).resolve()
    seen_routes: Dict[str, str] = {}

    for cfg in site.get("custom_pages") or []:
        pid = cfg.get("id") or "(missing id)"
        route = cfg.get("route") or ""
        template = cfg.get("template") or ""

        if route in seen_routes:
            errors.append("page %r reuses route %r (also used by %r)" % (pid, route, seen_routes[route]))
        elif route:
            seen_routes[route] = pid

        if not template:
            errors.append("page %r has no template" % pid)
            continue

        tpl = tpl_dir / template
        if not tpl.exists():
            core = Path(__file__).parent / "web" / "templates" / template
            if core.exists():
                warnings.append(
                    "page %r uses core template %r — add %s to make it instance-owned"
                    % (pid, template, tpl)
                )
                continue
            errors.append("page %r: template %s not found in %s" % (pid, template, tpl_dir))
            continue

        try:
            src = tpl.read_text(encoding="utf-8")
        except Exception as exc:
            errors.append("page %r: cannot read %s (%s)" % (pid, template, exc))
            continue

        if not _EXTENDS.search(src):
            errors.append(
                "page %r: %s must start with {%% extends \"base.html\" %%} or it will render "
                "without navigation" % (pid, template)
            )
        if not _BLOCK.search(src):
            errors.append(
                "page %r: %s has no {%% block content %%} — nothing will be rendered"
                % (pid, template)
            )
        if "<html" in src.lower() or "<body" in src.lower():
            warnings.append(
                "page %r: %s contains its own <html>/<body>; use blocks instead"
                % (pid, template)
            )
        if _UNKNOWN_VAR.search(src):
            warnings.append(
                "page %r: %s references an undefined variable starting with 'data'"
                % (pid, template)
            )

    return errors, warnings


def migrate_labels(site_path: Path) -> Dict[str, Any]:
    """Rewrite plain-string labels into a mapping so both locales resolve."""
    site = _load_site(site_path)
    changed = 0
    for cfg in site.get("custom_pages") or []:
        label = cfg.get("label")
        if isinstance(label, str) and label:
            cfg["label"] = {"zh-CN": label}
            changed += 1
    if changed:
        _save_site(site_path, site)
    return {"changed": changed}
