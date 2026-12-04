# Loomind 页面系统方案

> 供外部审核。所有「现状」描述均来自代码实际情况，不是设想。

---

## 一、要解决的问题

Loomind 是一个**人和 AI 共读的状态面板**。用户打开网页看自己的项目、进度、账目；agent（Claude Code / Codex / Hermes 等）通过 MCP 读写这些信息。

当前的问题：

1. **两套页面机制**。内置页面（总览、项目、动态、用量、连接）写死在 `web/src/pages/*.tsx`，各自发明自己的数据获取方式；自定义页面走另一套（`site.json` 的 `custom_pages` + Jinja 模板，现已删）。两者契约不同，改一处要动两处。

2. **agent 不知道页面是干什么的**。现有 MCP 工具（`loomind_status` / `loomind_claim` / `loomind_progress` 等 11 个）只覆盖内置业务对象（项目、想法、决策），agent 无法回答「有哪些页面、各自什么用途、现在什么状态」。

3. **布局被固定 schema 锁死**。上一轮实现过 `note/kpis/table/items/body` 五区块渲染器，意味着页面只能长成这五种样子。用户要一个热力图、一个两列布局，做不到。

---

## 二、核心抽象

**一个页面 = 定义 + 数据 + 组件。**

```
定义  page.json      这个页面是什么、要什么数据、什么时候该更新
数据  site_kv 表     现在有什么数据
组件  component.jsx  数据怎么画
```

三者独立：

- 改布局只动 `component.jsx`
- 改数据只走 MCP/API，不碰文件
- 改「页面要什么」才动 `page.json`

内置页面和自定义页面走完全相同的抽象，区别只有一处：

| | 组件在哪 | 谁维护 |
|---|---|---|
| 内置页面 | 源码 `web/src/pages/`，打包进 bundle | 项目作者 |
| 自定义页面 | `instance/pages/<id>/component.jsx`，运行时加载 | 用户 / agent |

两者对外契约一致，都是 `({ data, reload }) => ReactNode`。

---

## 三、文件结构

```
<instance>/
└── pages/
    └── fitness/
        ├── page.json        定义（含 schema）
        └── component.jsx    组件源码

    └── fitness/component.js   构建产物，服务端从 /custom-pages/fitness.js 提供
```

`page.json`：

```json
{
  "route": "/fitness",
  "label": { "zh-CN": "健身", "en-US": "Fitness" },
  "order": 120,
  "hidden": false,

  "purpose": "记录每周训练内容和容量，用来判断训练量是否过量",
  "when": "每次训练结束后写入当次记录",

  "schema": {
    "type": "object",
    "required": ["sessions"],
    "properties": {
      "sessions": {
        "type": "array",
        "items": {
          "type": "object",
          "required": ["date", "name", "sets"],
          "properties": {
            "date": { "type": "string", "format": "date" },
            "name": { "type": "string", "maxLength": 40 },
            "sets": { "type": "integer", "minimum": 1, "maximum": 30 },
            "note": { "type": "string", "maxLength": 500 }
          }
        }
      }
    }
  }
}
```

字段说明：

| 字段 | 必需 | 作用 |
|---|---|---|
| `route` | 是 | URL 路径，缺省 `/<id>` |
| `label` | 是 | 导航显示名，字符串或双语对象 |
| `order` | 否 | 导航排序，默认 100 |
| `hidden` | 否 | `true` 则不显示在导航 |
| `purpose` | **是** | **给 AI 看**：这个页面干什么用 |
| `when` | **是** | **给 AI 看**：什么时机该写 |
| `schema` | 是 | JSON Schema，约束数据形状 |

`purpose` 和 `when` 是这套设计的核心——它们让 agent 不需要人告诉它「该动哪个页面」，靠这两个字段自己判断。同时 `purpose` 会显示在页面顶部，用户也能看到。

---

## 四、数据存储

**复用现有 `site_kv` 表**，不新建表。

现状（`loomind_bench/core/db.py:281`）：

```sql
CREATE TABLE IF NOT EXISTS site_kv (
    key         TEXT PRIMARY KEY,
    value_json  TEXT NOT NULL,
    updated_at  TEXT
);
```

页面数据的 key 约定为 `page:<id>`：

```
key = "page:fitness"
value_json = {"sessions": [...]}
```

理由：

- 表已存在，读写函数 `get_kv` / `set_kv` 已有（`db.py:1272` / `1282`）
- 页面数据是整块读写，不需要按字段查询建索引
- 迁移成本接近零

如果将来某个页面的数据量大到需要按字段查询（例如按日期检索条目），再为那一个页面单独建表，不影响其他页面。

---

## 五、MCP 工具

现有 11 个工具（`loomind_bench/agent/mcp.py`）保持不变，新增 4 个页面工具。

### 5.1 `loomind_pages()` — 一次看全

无参数，返回所有页面的**用途 + 当前状态**：

```json
{
  "pages": [
    {
      "id": "fitness",
      "label": "健身",
      "purpose": "记录每周训练内容和容量，用来判断训练量是否过量",
      "when": "每次训练结束后写入当次记录",
      "shape": "sessions[2]  {date, name, sets, note?}",
      "updated": "2026-12-04 15:20",
      "has_component": true
    },
    {
      "id": "ledger",
      "label": "账本",
      "purpose": "记录日常开销，按月汇总",
      "when": "每次花钱后",
      "shape": "entries[47]  {date, item, amount, category?}",
      "updated": "2026-12-04 21:05",
      "has_component": false
    }
  ]
}
```

`shape` 是**从 schema 和数据自动生成**的紧凑描述：数组有几条、每条有哪些字段、哪些可选。agent 扫一眼就知道每个页面现在装了多少东西，不需要逐个 read。

`has_component: false` 表示这个页面还没写组件，网页上不显示（见 §7）。

### 5.2 `loomind_page(id)` — 看详情

```json
{
  "id": "fitness",
  "label": "健身",
  "purpose": "...",
  "when": "...",
  "schema": { ... },
  "data": { "sessions": [...] },
  "updated": "2026-12-04 15:20"
}
```

### 5.3 `loomind_page_write(id, data)` — 写入

流程：

```
1. 读 instance/pages/<id>/page.json 拿 schema
2. 用 jsonschema 校验 data
3. 不通过 → 返回结构化错误，不写库
4. 通过 → set_kv("page:<id>", data)
5. 返回 { ok, shape, updated }
```

校验失败的错误结构：

```json
{
  "ok": false,
  "reason": "schema_violation",
  "errors": [
    {
      "path": "sessions[0].sets",
      "expected": "integer >= 1",
      "actual": "\"四\""
    }
  ]
}
```

**不接受部分写入**——整页替换。agent 的工作流是 read → 改 → write，schema 保证结构不坏。

### 5.4 `loomind_page_new(id, route, label, purpose, when, schema)` — 建页面

创建一个只有定义、没有组件的页面。建完 agent 就可以直接 `loomind_page_write` 往里写数据，网页上暂不显示，等组件写好才出现。

### 5.5 为什么写入之后要返回 shape

原文：

```json
{ "ok": true, "shape": "sessions[3]", "updated": "..." }
```

agent 写完后立刻知道「现在有三条了」，不需要再 read 一次确认。省一轮往返。

---

## 六、HTTP API

沿用 `/api/v1` 前缀。

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/api/v1/pages` | 页面列表（含 purpose / shape / has_component） |
| GET | `/api/v1/pages/{id}` | `{ id, label, route, schema, data, updated }` |
| POST | `/api/v1/pages/{id}/data` | 写入（组件内部用，写权限校验） |

`GET /api/v1/pages/{id}` 在数据不符合当前 schema 时返回 422 并在 `detail` 里说明哪一项不对，**不静默返回空数据**。

---

## 七、组件契约

```jsx
// instance/pages/fitness/component.jsx
function Fitness({ data, reload }) {
  const sessions = data.sessions || [];
  return (
    <div className="grid gap-3">
      {sessions.map((s, i) => (
        <article key={i} className="rounded-card border border-line bg-panel p-4">
          <b>{s.name}</b>
          <span className="ml-2 text-xs text-faint tabular-nums">{s.sets} 组</span>
        </article>
      ))}
    </div>
  );
}

window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.fitness = Fitness;
```

| prop | 内容 |
|---|---|
| `data` | `site_kv["page:<id>"]` 的内容，**保证符合 schema** |
| `reload` | 重新拉取 data |

**全局 `React`**，不写 `import`。原因：自定义组件没有打包环境，主应用把 React 挂到 `window`，避免两份 React 实例导致 hooks 崩溃。

**没有组件 = 页面不存在。** 不提供「通用渲染器」兜底——兜底会让「页面可以没有组件」变成合法状态，等于承认两套机制。

---

## 八、内置页面如何统一

现状：内置页面在 `App.tsx` 里手写路由表，每个页面自己 `fetch` 数据。

目标：

```tsx
// web/src/pages/Overview.tsx
export const page = {
  route: "/overview",
  label: { "zh-CN": "总览", "en-US": "Overview" },
  order: 10,
  purpose: "当前在做什么、有什么卡住、有什么待拍板",
  component: Overview,
};
```

`App.tsx` 扫描 `pages/*.tsx` 的 `page` 导出，汇总成路由表，不再手写。

数据来源不变（`/api/v1/status` 等），但**改为通过同一个 `usePageData(id)` hook 获取**，与自定义页面同一条路径。

这样「内置」和「自定义」的差别只剩组件加载方式。

### 不属于页面机制的部分

总览页的「认领/释放」按钮、项目的状态切换，这些是**写操作**，走 `POST /api/v1/*` 和 MCP 工具，不通过页面数据通道。页面数据通道只管「读出来画」。

---

## 九、schema 校验

用 `jsonschema`（Python 包，成熟、无额外依赖负担）。

- 启动时扫描所有 `page.json`，schema 本身不合法的记录日志并跳过该页面
- 写入时校验数据
- 错误信息要指出 **路径 + 期望 + 实际值**，不能只说「校验失败」

**校验失败不写库，不降级，不静默跳过。**

---

## 十、实施顺序

| 阶段 | 内容 | 依赖 |
|---|---|---|
| 1 | `page.json` 解析 + `site_kv` 读写 + 4 个 MCP 工具 | 无 |
| 2 | `GET /api/v1/pages*` 两个接口 | 1 |
| 3 | 前端组件加载（已完成 `loadPage.ts`）+ 去掉兜底渲染器 | 2 |
| 4 | 内置页面改为 `page` 导出 + 统一 hook | 3 |
| 5 | `agent_pages.md` 与 skill 重写（删掉五区块描述） | 1–4 |

阶段 1、2 不碰前端，可独立验收。

---

## 十一、已完成 / 待改

**已实现（commit `9db021a`）**

- `core/page_files.py`：扫描 `instance/pages/*.json`，文件名即 id
- `GET /api/v1/pages` 和 `GET /api/v1/pages/{id}`
- `/custom-pages/*` 静态服务
- `web/src/lib/loadPage.ts`：`<script>` 标签加载组件，错误显式抛出
- `main.tsx`：React 挂 `window`
- `loomind page build <id>`：esbuild 编译 `.jsx` → IIFE
- 实测：agent 写的两列布局组件加载成功，自定义 `grid-template-columns` 生效

**待改**

- 数据从 `data.json` 迁到 `site_kv`（当前直接读文件）
- `page.json` 加 `purpose` / `when` / `schema`
- 4 个 MCP 工具
- 删 `components/AutoRender.tsx`（通用渲染器，已于本轮加入，需移除）
- 删 `components/CustomBlocks.tsx`（五区块，已删）
- 内置页面改 `page` 导出
- 文件结构从 `pages/<id>.json` 改为 `pages/<id>/page.json`

---

## 十二、未决问题

1. **schema 版本迁移。** 用户改了 schema（比如给 `sessions` 加一个必填字段），已有数据不符合新 schema。是拒绝加载、自动补默认值、还是标记为「待迁移」？倾向标记并在页面上显示提示，不自动改数据。

2. **内置页面的 `purpose` 谁来写。** 是项目作者写死，还是也允许用户在 `site.json` 里覆盖？

3. **组件构建的依赖问题。** `loomind page build` 依赖 esbuild。用户机器可能没有 node。方案里保留「手写 `.js`，不用 JSX」的退路，但这样 agent 写出来的代码可读性差。是否要求 `install.sh` 强制装 node？

4. **多语言。** `label` 支持双语，但 `purpose` / `when` 目前只有一份中文。agent 是中文语境，暂时够用；如果要给英文用户看，需要扩展成 `{"zh-CN": ..., "en-US": ...}`。

5. **页面数量增长的性能。** 每个页面一次 `site_kv` 读，`loomind_pages()` 要读全部页面的数据来算 `shape`。页面数超过几十个时是否需要缓存？

---

## 十三、风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| agent 写出不合 schema 的数据 | 页面渲染崩溃 | 写入前校验，拒绝不合法数据 |
| agent 写出的组件有 JS 错误 | 页面白屏 | 加载失败显式报错，不用兜底掩盖 |
| schema 过严 | agent 反复被拒，用户体验差 | `purpose`/`when` 要说清楚；错误信息要具体到字段 |
| schema 过松 | 数据脏，组件要写大量防御代码 | 关键字段设 `required` 和类型约束 |
| 用户不会写 schema | 建页面成本高 | agent 代写；提供 `loomind page new` 的交互式引导 |

---

## 附：与现有设计的关系

这套方案替代了此前尝试过的两条路线：

1. **Jinja 模板**（已删）：用户要会写模板，且无法统一风格
2. **五区块渲染器**（已删）：页面被锁死在五种样子

保留下来的核心判断：**布局权归组件，机制归核心**。核心只负责「页面有哪些、数据怎么存、什么时候该写」，画成什么样由组件决定。
