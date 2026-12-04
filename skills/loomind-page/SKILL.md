---
name: loomind-page
description: Use when 给 Loomind 加自定义页面。按站点规范生成数据或组件。
---

# Loomind 自定义页面

用户说「我要一个 XX 页」时加载本技能。产出的是**两个文件**，不需要改配置、不需要重启。

## 先判断：要不要写组件

```
用户要的东西80% 是这几种？
├─ 一串记录（记账、训练、日记）      → 只写 .json，用 items
├─ 几个数字 + 明细                   → 只写 .json，用 kpis + table
├─ 一篇文章                          → 只写 .json，用 body
└─ 上面几种的组合                    → 只写 .json，拼多个区块
```

**只有这几种才写组件**：

- 明确要求特殊布局（两列、三列、侧栏）
- 需要可视化（进度条、热力图、图表、环形）
- 需要交互（折叠、切换、筛选）
- 需要实时刷新

不满足就不写。**组件是代码，多一份就要多维护一份。**

## 文件位置

```
<instance>/pages/
├── <id>.json     必须有
├── <id>.jsx      可选，只在上一步判定「要写」时才建
└── <id>.js       build 产物，不由你手写
```

`<id>` 规则：小写字母开头，只含 `a-z0-9_-`。文件名即 URL。

## 一、写数据文件

```json
{
  "label": { "zh-CN": "健身", "en-US": "Fitness" },
  "note": "每周训练记录",
  "kpis": [{ "label": "本月次数", "value": 12, "hint": "目标 16" }],
  "items": [{ "title": "推胸", "date": "2026-12-04", "body": "**4×8** 60kg", "tags": ["胸"] }]
}
```

**保留字段**（不会被当成数据渲染）：

| 字段 | 说明 | 默认 |
|---|---|---|
| `label` | 字符串或 `{"zh-CN": …, "en-US": …}` | 用 id |
| `route` | URL 路径 | `/<id>` |
| `order` | 导航位置 | `100` |
| `hidden` | `true` 则不进导航 | `false` |

**五个区块的字段**：

| 区块 | 结构 |
|---|---|
| `note` | 字符串，一段说明 |
| `kpis` | `[{label, value, hint?}]` |
| `table` | `{columns: [{key, label, align?}], rows: [{key: value}]}` |
| `items` | `[{title, date?, body?, tags?}]` |
| `body` | Markdown 字符串 |

`items.body` 和 `body` 支持 Markdown：标题、列表、**粗体**、`代码`、[链接](url)、> 引用、``` 代码块。

## 二、写组件（仅当上一步判定需要）

### 硬性契约

```jsx
function Fitness({ data, reload }) {
  const items = (data && data.items) || [];
  return <div>…</div>;
}

// 最后两行必须有，否则页面回退到区块渲染
window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.fitness = Fitness;
```

| prop | 内容 |
|---|---|
| `data` | `.json` 里除保留字段外的全部内容 |
| `reload` | 调用后重新拉取 `data` |

**禁止 `import`**。用全局 `React`：

```jsx
const [open, setOpen] = React.useState(false);
const total = React.useMemo(() => items.reduce(…), [items]);
```

写了 `import React from "react"` 会报 `React is not defined`。

### 构建

```bash
loomind page build fitness --config <instance>/site.json
```

没装 esbuild 的话，可以直接手写 `fitness.js`（不用 JSX，用 `React.createElement`），契约相同。

## 三、样式规范（必须遵守）

### 颜色只能用语义 class

主题是可切换的（暖棕 / 深色 / 冷色），**硬编码颜色在切主题时会崩**。

| 用途 | 用 | 不要用 |
|---|---|---|
| 页面底 | `bg-bg` | `bg-white` `bg-gray-50` |
| 卡片底 | `bg-panel` | `bg-white` |
| 次级底 | `bg-panel2` | `bg-gray-100` |
| 边框 | `border-line` | `border-gray-200` |
| 正文 | `text-ink` | `text-black` |
| 次要文字 | `text-dim` | `text-gray-600` |
| 极弱文字 | `text-faint` | `text-gray-400` |
| 强调 | `text-accent` `bg-accent` | `text-blue-500` |
| 成功 / 警告 / 失败 | `text-ok` / `text-warn` / `text-bad` | `text-green-500` |

透明度可用：`bg-accent/10`、`border-bad/40`。

### 卡片只有一个写法

```jsx
<article className="rounded-card border border-line bg-panel p-4">
```

不要自己发明圆角、加阴影、改边框粗细——三个页面三种卡片，用户一眼看出是拼凑的。

### 数字要对齐

```jsx
<div className="text-2xl font-semibold tabular-nums">{total}</div>
```

`tabular-nums` 保证数字等宽，列表里不会跳。

### 小标题统一

```jsx
<div className="text-xs uppercase tracking-wide text-faint">本月次数</div>
```

## 四、多端兼容

**移动优先**，默认样式写窄屏，用 `sm:` `md:` `lg:` 往后加。

```jsx
// 手机单列，平板两列，桌面四列
<div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">

// 手机上 16px 边距，桌面上 24px
<div className="px-4 sm:px-6">
```

**禁止**固定像素宽度：

```jsx
❌ <div style={{ width: 800 }}>
✅ <div className="w-full max-w-3xl">
```

表格必须能横滑：

```jsx
<div className="overflow-x-auto">
  <table className="w-full text-sm">…</table>
</div>
```

超标文案要换行：

```jsx
<div className="truncate">…</div>        // 单行截断
<div className="line-clamp-2">…</div>    // 两行截断
```

## 五、动态数据

静态内容写进 `.json`。**会变的东西不要烘焙进组件**。

```jsx
function Activities() {
  const [rows, setRows] = React.useState([]);

  React.useEffect(() => {
    fetch("/api/v1/timeline?days=7")
      .then((r) => r.json())
      .then((d) => setRows(d.items || []))
      .catch(() => setRows([]));
  }, []);

  return <div>…</div>;
}
```

可用接口：

| 接口 | 内容 |
|---|---|
| `/api/v1/status` | 焦点 / 可领取 / 待拍板 |
| `/api/v1/projects` | 项目列表 |
| `/api/v1/timeline?days=N` | 动态 |
| `/api/v1/ideas` | 想法 |
| `/api/v1/calendar` | 日程 |
| `/api/v1/usage` | 用量 |
| `/api/v1/connections` | 采集健康 |

写操作走 MCP 工具（`loomind_progress`、`loomind_idea` 等），不在组件里做。

## 六、交付前自检

**数据文件**

- [ ] `<id>.json` 是合法 JSON（逗号、引号、括号）
- [ ] `label` 有中文；要英文界面再加 `en-US`
- [ ] `id` 是小写、只含 `a-z0-9_-`

**组件（如果写了）**

- [ ] 没有 `import`，只用全局 `React`
- [ ] 最后两行注册了 `window.__LOOMIND_PAGES__[id]`
- [ ] 跑过 `loomind page build <id>`，生成了 `<id>.js`
- [ ] 颜色全是 `bg-panel` / `text-dim` / `border-line` 这类语义 class
- [ ] 卡片是 `rounded-card border border-line bg-panel`
- [ ] 数字带 `tabular-nums`
- [ ] 窄屏能用（没有固定像素宽）
- [ ] 表格外层有 `overflow-x-auto`

**验证**

```bash
curl -s http://127.0.0.1:<port>/api/v1/pages | grep <id>
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/custom-pages/<id>.js
```

第二个返回 200 才说明组件能被加载。

## 七、常见错误

| 现象 | 原因 |
|---|---|
| 页面空白，控制台报 `React is not defined` | 组件里写了 `import` |
| 页面显示「自定义组件加载失败」 | `.jsx` 没 build，或 build 报错 |
| 页面回退成区块渲染 | `.js` 里没写 `window.__LOOMIND_PAGES__[id] = 组件` |
| 切换深色主题后一片白 | 用了 `bg-white` / `text-black` |
| 手机上横向滚动条 | 用了固定宽度，或表格没包 `overflow-x-auto` |
| 数字列表上下跳动 | 没加 `tabular-nums` |

## 八、两个完整例子

**记账（只要数据）**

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

**阅读清单（要组件，带进度条）**

```jsx
function Reading({ data }) {
  const books = (data && data.books) || [];
  return (
    <div className="grid gap-3">
      {books.map((b, i) => (
        <article key={i} className="rounded-card border border-line bg-panel p-4">
          <div className="flex items-center justify-between gap-3">
            <b className="truncate">{b.title}</b>
            <span className="shrink-0 text-xs text-faint tabular-nums">
              {b.done}/{b.total}
            </span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-panel2">
            <div
              className="h-full bg-accent transition-all"
              style={{ width: Math.min(100, (b.done / b.total) * 100) + "%" }}
            />
          </div>
        </article>
      ))}
    </div>
  );
}

window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.reading = Reading;
```
