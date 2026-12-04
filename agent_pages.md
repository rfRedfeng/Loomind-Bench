# Agent: adding a page

You are generating a page for a Loomind workspace. Read this file, then write
files. Nothing else is required — no config edits, no restart.

---

## Where things go

```
<instance>/pages/
├── <id>.json      page metadata + static data
└── <id>.jsx       optional React component (layout you design)
    └── <id>.js    build output, served at /custom-pages/<id>.js
```

`<id>` becomes the URL: `fitness.json` → `/fitness`.

Rules for `<id>`: lowercase letters, digits, `_`, `-`; must start with a letter.

**The `.json` is mandatory. The component is optional.**

| You write | Result |
|---|---|
| only `.json` | Data rendered with the generic block renderer |
| `.json` + `.jsx` + build | Your component owns the page body |

---

## The `.json` file

```json
{
  "label": { "zh-CN": "健身", "en-US": "Fitness" },
  "note": "每周训练记录",
  "kpis": [{ "label": "本月次数", "value": 12, "hint": "目标 16" }],
  "table": {
    "columns": [{ "key": "date", "label": "日期" },
                { "key": "sets", "label": "组数", "align": "right" }],
    "rows": [{ "date": "12-04", "sets": 4 }]
  },
  "items": [{ "title": "推胸", "date": "2026-12-04", "body": "**4×8** 60kg", "tags": ["胸"] }],
  "body": "## 计划\n\n- 周一：推\n- 周三：拉"
}
```

**Reserved keys** (never rendered as data):

| key | meaning | default |
|---|---|---|
| `label` | string, or `{"zh-CN": ..., "en-US": ...}` | the id |
| `route` | URL path | `/<id>` |
| `order` | sidebar position | `100` |
| `hidden` | `true` keeps it out of the nav | `false` |

Everything else is handed to the renderer. The five block names above are
conventional — if you supply a component, you can use any shape you like.

---

## When to write a component

Write one when the generic blocks cannot express the layout the user asked for:

- "两列，左边统计右边列表"
- "日历热力图"
- "带封面图的卡片墙"
- "一个进度环"

Do **not** write one for a plain list or a plain table — the blocks already do
that, and every component is code someone has to maintain.

---

## The component contract

```jsx
// <instance>/pages/fitness.jsx
function Fitness({ data, reload }) {
  const items = (data && data.items) || [];
  return (
    <div className="grid grid-cols-2 gap-4">
      {items.map((it, i) => (
        <article key={i} className="rounded-card border border-line bg-panel p-4">
          <b>{it.title}</b>
          <p className="text-xs text-faint">{it.date}</p>
        </article>
      ))}
    </div>
  );
}

window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.fitness = Fitness;
```

**Props**

| prop | content |
|---|---|
| `data` | the non-reserved keys of your `.json`, as an object |
| `reload` | call to re-fetch `data` after you change it |

**Global `React`** is available — `React.useState`, `React.useMemo`, etc.
Do **not** write `import React from "react"`; there is no resolver.

**Styling** — reuse the app's Tailwind classes so the page looks native:

```
rounded-card border border-line bg-panel p-4     卡片
text-xs uppercase tracking-wide text-faint       小标签
text-2xl font-semibold tabular-nums              大数字
chip                                             标签胶囊
btn / btn-primary / input                        控件
```

Inline `style` works too when you need something specific.

---

## Build

```bash
loomind page build fitness --config <instance>/site.json
```

Writes `fitness.js` next to the `.jsx`. The server serves it from
`/custom-pages/fitness.js`; the client loads it the next time the page opens.

If the machine has no esbuild, you may write `<id>.js` **by hand** instead — it
just has to assign to `window.__LOOMIND_PAGES__[id]` using `React.createElement`
(no JSX). Same contract, no build step.

---

## Runtime data

Static data lives in the `.json`. Anything that changes — counts, recent
entries, progress — should come from the workspace API, not be baked into the
component.

```jsx
React.useEffect(() => {
  fetch("/api/v1/status")
    .then((r) => r.json())
    .then(setLive);
}, []);
```

The agent driving this workspace can also update `<id>.json` through the normal
file tools and the next page load reflects it. Reserved keys are preserved when
you rewrite the file — just keep them.

---

## Examples

**记账页（只要数据，不要组件）**

```json
{
  "label": { "zh-CN": "账本", "en-US": "Ledger" },
  "kpis": [
    { "label": "本月支出", "value": "¥2,480" },
    { "label": "结余", "value": "¥320", "hint": "生活费 2800" }
  ],
  "table": {
    "columns": [
      { "key": "date", "label": "日期" },
      { "key": "item", "label": "项目" },
      { "key": "amount", "label": "金额", "align": "right" }
    ],
    "rows": [
      { "date": "12-04", "item": "午饭", "amount": "18" },
      { "date": "12-03", "item": "地铁", "amount": "6" }
    ]
  }
}
```

**阅读清单（组件，带进度条）**

```jsx
function Reading({ data }) {
  const books = (data && data.books) || [];
  return (
    <div className="grid gap-3">
      {books.map((b, i) => (
        <article key={i} className="rounded-card border border-line bg-panel p-4">
          <div className="flex items-center justify-between">
            <b>{b.title}</b>
            <span className="text-xs text-faint">{b.done}/{b.total} 页</span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-panel2">
            <div className="h-full bg-accent" style={{ width: `${(b.done / b.total) * 100}%` }} />
          </div>
        </article>
      ))}
    </div>
  );
}
window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.reading = Reading;
```

```json
{
  "label": { "zh-CN": "在读", "en-US": "Reading" },
  "books": [
    { "title": "线性代数应该这样学", "done": 120, "total": 320 }
  ]
}
```

---

## Failure modes

| symptom | cause |
|---|---|
| 页面显示「自定义组件加载失败」 | `.jsx` 存在但没 build，或 build 出错 |
| 页面显示的数据是空白 | `.json` 不存在或 JSON 语法错 |
| 组件不出现，回退到区块渲染 | `.js` 里没有 `window.__LOOMIND_PAGES__[id] = 组件` |
| 报 `React is not defined` | 组件里写了 `import`，改成直接用全局 `React` |

Broken `.json` files are skipped with a server log line, never take the whole
workspace down.
