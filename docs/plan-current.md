# Loomind 页面系统：当前方案

## 一句话

**一个页面 = 一份数据 + 一套布局 + 一个组件。数据在库里，布局用户能改，组件 AI 来写。**

---

## 三样东西

| | 存哪 | 谁动 |
|---|---|---|
| **数据** | SQLite（`site_kv`，key = `page:<id>`） | agent 通过 MCP 写 |
| **布局** | SQLite（`site_kv`，key = `layout:<id>`） | 用户拖动，或 agent 提议 |
| **组件** | `instance/pages/<id>/component.jsx` | agent 写，esbuild 编译 |

页面的元信息（路由、标题、用途、数据 schema）放 `instance/pages/<id>/page.json`。

```
instance/pages/fitness/
├── page.json       路由 / 标题 / purpose / when / schema
├── component.jsx   AI 写的 React 组件
└── component.js    编译产物
```

---

## 两种页面，一个容器

### 声明式页面（默认）

`component.jsx` 不写具体代码，只写一句话：

```jsx
import { Page } from "@loomind/runtime";

export default function Fitness() {
  return (
    <Page id="fitness">
      <Metric bind="summary.count" label="本月次数" span={3} />
      <BarChart bind="trend" title="近 30 天" span={9} />
      <DataTable bind="sessions" span={12} />
    </Page>
  );
}
```

- 用户能改：`span`、顺序、显隐、标题
- 因为 `<Page>` 把子元素的布局存进 `layout:fitness`，用户拖动只改那份 JSON

### 自由页面（特殊需求）

```jsx
export default function Topology({ data }) {
  // 自己想怎么画怎么画
  return <svg>...</svg>;
}
```

- 用户改不了布局
- 用于：拓扑图、自定义可视化、复杂交互

**判断标准**：能用现成组件拼出来 → 声明式；拼不出来 → 自由页。

---

## MCP 工具（4 个）

```
loomind_pages()              所有页面 + purpose + 数据概况
loomind_page(id)             单页详情：schema + data
loomind_page_write(id, data) 写数据，schema 校验
loomind_page_layout(id, layout)  改布局
```

`loomind_pages()` 返回长这样，agent 一眼看到该动哪儿：

```json
{
  "pages": [
    {
      "id": "fitness",
      "label": "健身",
      "purpose": "记录每周训练内容和容量",
      "when": "每次训练结束后",
      "data": "sessions[2]",
      "updated": "2026-12-04 15:20"
    }
  ]
}
```

---

## 标准组件（先做这 8 个）

| 组件 | 干什么 |
|---|---|
| `Metric` | 一个大数字 + 说明 |
| `DataTable` | 表格 |
| `BarChart` | 柱状图 |
| `Timeline` | 时间线 |
| `Progress` | 进度条 |
| `StatusList` | 状态列表（项目/设备） |
| `Markdown` | 正文 |
| `Card` | 容器 |

现有的 `Card` `Chip` `Stat` `DataTable` `BarChart` `ListRow` 已经有一半了，补齐就行。

每个组件声明自己能改什么：

```jsx
Metric.editable = {
  label:  { type: "string", label: "标题" },
  tone:   { type: "select", options: ["default","ok","warn","bad"] },
  span:   { type: "number", min: 1, max: 12 },
};
```

Workbench 读这个生成编辑面板。

---

## 技术选择（不折腾）

| 项 | 用什么 | 为什么 |
|---|---|---|
| 框架 | **React 18**（现状） | 已经跑起来了，不动 |
| 构建 | **esbuild → IIFE**（现状） | 简单，用户机器不用装 node |
| 注册 | `window.__LOOMIND_PAGES__[id] = Comp`（现状） | 已经通了 |
| 数据 | SQLite + `revision` 列 | 现有表加一列 |

**不引入**：ESM/importmap、Web Components、第三方位图库、拖拽库。

需要拖拽时自己写 60 行 `onMouseDown` + `transform`，比引一个 50KB 的库划算。

---

## 内置页面怎么办

8 个内置页面**先不改**。

只做一件事：每个页面尾部加 5 行，声明自己：

```tsx
export const page = {
  id: "overview", route: "/", label: { "zh-CN": "总览" }, order: 10,
};
```

`App.tsx` 从"手写 8 条 Route"改成"遍历注册表"。行为不变，但路线统一了。

以后重构某一个页面时再换成声明式，不一次性全改。

---

## 用户的编辑能力（这是重点）

三个层次，逐步做：

**第一层：改顺序和显隐**

```
┌─ 编辑模式 ─────────────┐
│ ☰ 本月次数        [×]  │  ← 拖动排序，点击隐藏
│ ☰ 训练趋势        [×]  │
│ ☰ 训练记录        [×]  │
└────────────────────────┘
```

**第二层：改宽度**

每个组件旁边一个「窄 / 中 / 宽 / 整行」四选一。

**第三层：改属性**

标题、颜色、显示条数——从组件的 `editable` 声明自动生成表单。

**存哪**：`layout:fitness` = `{"order": [...], "span": {...}, "hidden": [...]}`

**冲突处理**：agent 改数据不碰布局；agent 要加新组件，先写 `proposed_layout`，页面顶部出现「有新内容」提示，用户点了才生效。

---

## 静态部署

`loomind build --out dist/`：

1. 读所有 `page.json` + 数据库里的 data 和 layout
2. 生成 `dist/data.json`（一个文件装所有页面数据）
3. 跑 `vite build`
4. 产物直接扔 GitHub Pages

`runtime` 判断：有 `window.__LOOMIND_DATA__` 就用它，没有才 fetch。

静态版的编辑存 localStorage，要同步回仓库就导出 JSON。

---

## 分几步做

| 步骤 | 做什么 | 能看到什么 |
|---|---|---|
| 1 | `revision` 列 + 4 个 MCP 工具 | agent 能读写页面数据 |
| 2 | 补 8 个标准组件 + `editable` 声明 | 能拼出页面 |
| 3 | `<Page>` 容器 + layout 存储 | 用户能改顺序显隐 |
| 4 | 编辑模式 UI | 用户真的能拖 |
| 5 | 内置页面加 `export const page` | 路由统一 |
| 6 | `loomind build` 静态产物 | 能发 GitHub Pages |

1 和 2 做完就能用起来了，3-4 是"用户能改"，5-6 是收尾。

---

## 不做

- 自由拖拽画布（只做顺序 + 四档宽度）
- 任意 JSX 的可视化编辑（做不到）
- 组件市场
- Web Components
- 多 Agent 分布式锁（SQLite 事务够）
- 提前设计完整的 schema 演进（留版本字段即可）

---

## 一个判断

**不要做"万能的声明式引擎"。**

做「8 个够用的组件 + 一个能改布局的容器」。用户想要别的，让 AI 写自由组件。

声明式负责 80% 的日常页面，自由 JSX 负责剩下的 20%。这个比例稳定了，再考虑扩展组件库。

现在就想"支持任意组件任意布局"，会做出一个谁都用不明白的东西。
