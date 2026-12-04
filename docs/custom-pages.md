# Custom Pages

Loomind ships ten built-in pages. Anything else lives in the **instance**, not in
the core package — so `git pull` never overwrites your pages and `export-oss` never
leaks them.

This page covers the supported way to add one.

---

## Quick start

```bash
loomind page new fitness --label 健身 --label-en Fitness --type list
```

That single command:

1. writes `instance/pages/fitness.html` from a skeleton
2. appends an entry to `custom_pages` in `instance/site.json`
3. seeds an empty `site_kv['fitness']` row

Restart the server and the page is at `/fitness`, in both languages.

```bash
loomind page list      # what exists, and whether the template is present
loomind page check     # validate every template against the contract
loomind page remove fitness --delete-template --drop-kv
```

---

## Four skeletons

`--type` picks the body. Every generated template already extends `base.html`,
so navigation and layout come for free.

| `--type` | Renders | Expected data shape |
|---|---|---|
| `list` | Card list, title + date + Markdown body + tags | `{"items": [{"title", "date", "body", "tags"}]}` |
| `table` | Scrollable table | `{"columns": [{"key","label"}], "rows": [{...}]}` |
| `kpi` | Metric cards + collapsible groups | `{"kpi": {"cards": [{"label","value"}]}, "groups": [{"title","body","items"}]}` |
| `markdown` | One long-form article | `{"body": "..."}` |

Empty data is handled: each skeleton shows a readable empty state instead of a
blank page.

---

## The contract

A custom page template is three things and nothing more:

```jinja
{% extends "base.html" %}
{% block content %}
<section class="page-head">
  <h1>Your title</h1>
  <p class="lede">One line describing the page.</p>
</section>
... your content ...
{% endblock %}
```

**Injected for you:**

| Variable | What it is |
|---|---|
| `data` | whatever is stored at `site_kv[<kv_key>]` |
| `md_to_html` | Markdown → HTML (use for any user-authored text) |
| `page_class` | layout width, from `custom_pages[].page_class` |

**Never** put `<html>`, `<head>` or `<body>` in a custom template — you would end
up with two navigation bars. `loomind page check` flags this.

---

## Available styles

Do not write CSS for common widgets; the core stylesheet already has them.

| Class | Use |
|---|---|
| `page-head` + `lede` | Page title and description |
| `card` + `empty` | Container / empty state |
| `table-wrap` + `dt` | Table that scrolls horizontally on mobile |
| `kpi-grid` · `kpi-card` · `kpi-k` · `kpi-v` | Metric tiles |
| `acc` + `acc-body` | `<details>` collapsible section |
| `md` | Markdown output area |
| `chips` + `chip` | Tag row |
| `row-between` | Label left, value right |

Page-specific styling goes in `instance/static/custom.css`, served at
`/custom-static/custom.css`. Nothing to register.

---

## Labels and languages

`label` accepts two forms:

```json
"label": "健身"
```

```json
"label": {"zh-CN": "健身", "en-US": "Fitness"}
```

Use the mapping if the navigation entry should follow the interface language.
A plain string is always rendered verbatim — it is **not** passed through gettext,
because instance content is not a translation catalogue.

Convert existing plain labels in one step:

```bash
loomind page migrate-labels
```

That rewrites each string into `{"zh-CN": "<original>"}`; add an `en-US` key to
translate it.

---

## Config reference

```json
{
  "custom_pages": [
    {
      "id": "fitness",
      "label": {"zh-CN": "健身", "en-US": "Fitness"},
      "route": "/fitness",
      "template": "fitness.html",
      "kv_key": "fitness",
      "page_class": "page--wide",
      "icon": ""
    }
  ]
}
```

| Field | Rules |
|---|---|
| `id` | lowercase, digits, `_`, `-`; 2–30 chars. Also the `modules` switch key. |
| `route` | must match `/[a-z][a-z0-9_-]*`; must be unique across pages |
| `template` | bare filename ending in `.html` — no paths, no `..` |
| `kv_key` | data row in `site_kv`; defaults to `id` |
| `page_class` | `page--wide` (default) or `page--read` |
| `icon` | raw SVG `path` data; omit for the default icon |

All of it is validated at startup. A typo fails loudly with a readable message
instead of producing a blank page.

---

## Writing data

Custom page data lives in the `site_kv` table. There is deliberately **no MCP
tool** for it: `courses`, `finance`, `letters` are instance-specific concepts and
do not belong in the public agent API.

Three ways to write it:

```bash
# 1. SQL directly
sqlite3 instance/loomind.db \
  "update site_kv set value_json='{\"items\":[]}' where key='fitness'"

# 2. Seed file (replaces the whole key)
loomind seed --file my_data.json

# 3. From Python, using the public store API
python - <<'PY'
from loomind_bench.config import load_config
from loomind_bench.db import LoomindDB
cfg = load_config("instance/site.json")
db = LoomindDB(cfg)
db.set_kv("fitness", {"items": [{"title": "第一周", "date": "2026-12-04"}]})
PY
```

---

## Troubleshooting

**Page 404s**
`modules` may have the id set to `false`, or the server has not been restarted
since `custom_pages` changed.

**Page renders with no navigation bar**
The template is missing `{% extends "base.html" %}`. Run `loomind page check`.

**Label shows as `{'zh-CN': ...}` in the page title**
The template is on an older revision that stringifies the label. Upgrade, or set
`label` back to a plain string.

**`loomind page check` says template not found**
Templates live in the directory named by `extra_templates_dir` (default `pages`),
resolved relative to `site.json`. Check the file is actually there.

**Two warnings about `<html>` / `<body>`**
You copied a whole HTML document instead of writing a block. Keep only the
`{% block content %}` part.
