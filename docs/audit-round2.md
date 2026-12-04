# 第二轮审计：结合现有代码的回答

> 对应 `docs/审查结果.md` 第十八节的 12 个问题。
> 每个回答按：代码事实 → 问题 → 原因 → 机制 → 可复用 → 新增 → 风险 → 验收。

---

## Q1. 现有页面加载机制能复用多少？

### 代码事实

| 文件 | 行数 | 作用 |
|---|---|---|
| `web/src/App.tsx` | 57 | 硬编码 8 个 `<Route>`，尾部挂动态 custom 路由 |
| `web/src/hooks/useData.ts` | 15 | 每个页面一个 hook，直接调 `api.xxx()` |
| `web/src/lib/loadPage.ts` | 92 | `<script>` 标签加载 `/custom-pages/<id>.js` |
| `loomind_bench/core/page_files.py` | 146 | 扫 `instance/pages/*.json`，文件名即 id |
| `loomind_bench/web/server.py` | ~520 | `/api/v1/pages`、`/custom-pages/*` 静态服务 |

### 可以原样复用

- **`loadPage.ts` 整体复用**。它只做一件事：加载脚本 → 从 `window.__LOOMIND_PAGES__` 取组件 → 失败时抛明确错误。这套机制与「组件是官方的还是 agent 写的」无关。
- **`/custom-pages/*` 静态挂载**。
- **`main.tsx` 把 React 挂 `window`**。
- **`loomind page build`**（esbuild 编译），只需扩展输出路径。
- **`api.ts` 的 181 行类型定义**。

### 必须调整

| 项 | 原因 |
|---|---|
| `App.tsx` 硬编码 8 个 Route | 官方页面要能声明自己，不能靠手写 |
| `useData.ts` 每页面一个 hook | 官方页面和自定义页面的数据获取路径不同 |
| `page_files.py` 单文件 `.json` | 要改成 `pages/<id>/` 目录（page.json + layout.json） |
| `CustomBlocks.tsx`（还在） | 五区块固定 schema，与「布局自由」冲突 |

### 结论

**约 60% 可复用**。加载链路（前端）几乎不用动，改动集中在「路由表怎么来」和「数据怎么分发」两处。

---

## Q2. 如何用最少的代码实现统一页面注册及运行契约？

### 代码事实

现在路由来自两处：`App.tsx:40-48` 硬编码 8 条，`App.tsx:50-52` 遍历 `custom` 数组。

### 机制：一个注册表 + 一个运行时

**新增 `web/src/lib/registry.ts`（约 80 行）**

```ts
export type PageDef = {
  id: string;
  route: string;
  label: Record<string, string>;
  order?: number;
  purpose?: string;
  when?: string;
  component: ComponentType<{ data: unknown; reload: () => void }>;
  source: "builtin" | "file";
};

const registry = new Map<string, PageDef>();

export function registerPage(def: PageDef) { registry.set(def.id, def); }
export function listPages() { return [...registry.values()].sort((a,b)=>(a.order??100)-(b.order??100)); }
export function getPage(id: string) { return registry.get(id); }
```

**新增 `web/src/lib/runtime.ts`（约 60 行）**

```ts
export function usePageData(id: string) {
  // 动态环境：GET /api/v1/pages/:id
  // 静态环境：读内联的 __LOOMIND_DATA__[id]
  // 两条路返回同一个 { data, revision, loading, error, reload }
}
```

**改 `App.tsx`（57 → 约 30 行）**

```tsx
{listPages().map(p => (
  <Route key={p.id} path={p.route} element={<PageHost page={p} />} />
))}
```

`PageHost` 统一做：调 `usePageData` → 处理 loading/error → 传给组件。

**官方页面声明自己**（`pages/Overview.tsx` 尾部加 5 行）：

```tsx
export const page = { id: "overview", route: "/", label: {...}, order: 10, component: Overview };
```

然后 `pages/index.ts` 集中 `registerPage(page)`。

### 新增代码量

| 文件 | 行数 |
|---|---|
| `lib/registry.ts` | ~80 |
| `lib/runtime.ts` | ~60 |
| `pages/index.ts` | ~15 |
| 改 `App.tsx` | -27 |
| 8 个官方页面各加 1 行 `export const page` | +8 |
| **合计** | **约 +136 行** |

### 验收

删掉 `App.tsx` 里所有 `<Route>` 硬编码后，8 个页面照常访问。

---

## Q3. 如何让官方组件和自定义 JSX 共享同一个能力声明机制？

### 代码事实

现有组件都是纯 React 函数：`Card({children, header, headerRight, flush})`、`Stat({label, value, hint, tone})`。**没有任何元数据**。

### 机制：能力声明挂在组件函数上

```jsx
function Heatmap({ data, config }) { … }

Heatmap.contract = {
  id: "heatmap",
  version: "1",
  name: "热力图",
  data: { required: ["cells"], empty: "显示暂无数据" },
  layout: { columns: 6, rows: 2, minColumns: 3, resizable: true },
  config: [
    { key: "title",   type: "string",  label: "标题",   editable: true },
    { key: "days",    type: "number",  label: "天数",   default: 30, min: 7, max: 365, editable: true },
    { key: "color",   type: "color",   label: "配色",   default: "accent", editable: true },
    { key: "showOffline", type: "boolean", label: "显示离线", default: false, editable: true },
  ],
  runtime: { static: true, needsApi: false },
};
```

**关键点：官方组件和自定义组件写的是同一个属性名、同一个结构。**
差异只在「谁加载它」——官方走静态 import，自定义走 `<script>`。

框架从组件本身读 `contract`，不需要额外 `component.json`，避免审查指出的「重复维护多份元数据」。

### 为什么要挂在函数上而不是文件里

- 用 `page build` 编译后，`contract` 会跟着组件一起进 `.js`，加载完就能读
- 官方组件同样可以这么写，两边完全一致
- 不会出现「组件改了但 json 忘了改」

### 可复用

`components/Stat.tsx` 等 8 个组件改造成本很低——只需在尾部加一个 `X.contract = {...}`，组件内部不动。

### 风险

ESM 编译后，函数上的静态属性是否保留？——esbuild 的 IIFE 输出会保留，已实测 `window.__LOOMIND_PAGES__` 赋值有效。

---

## Q4. 如何实现 Workbench，同时保留自由页面和混合页面？

### 机制：三种页面形式，一个布局容器

| 形式 | 结构 |
|---|---|
| 工作台页 | 整个页面就是一个 `<Workbench>`，组件按 `layout.json` 排 |
| 自由 JSX 页 | 组件里写死，没有 `layout.json`，Workbench 不介入 |
| 混合页 | 自由 JSX 里嵌 `<Workbench id="stats" />` 这样一个区域 |

**`<Workbench>` 的两种身份：**

```tsx
// 作为页面主体
<Workbench pageId="fitness" />

// 作为自由页里的一个区域
<div>我自己写的东西</div>
<Workbench pageId="fitness" region="stats" />
```

**初期不做自由拖拽。** 审查也明确「初期采用简单网格、顺序调整及预设尺寸，也能够验证这一抽象」。

第一版支持四件事：

1. 显隐（勾选）
2. 顺序（上下移动）
3. 尺寸（从组件 `contract.layout` 给的预设里选：窄/中/宽/整行）
4. 属性编辑（根据 `contract.config` 自动生成表单）

### 布局数据结构

```json
{
  "version": 1,
  "regions": {
    "main": {
      "columns": 12,
      "items": [
        { "instance": "summary-1", "type": "metric",  "span": 6, "hidden": false, "config": {"title":"本周"} },
        { "instance": "trend-1",   "type": "chart",   "span": 12, "hidden": false, "config": {} }
      ]
    }
  }
}
```

`instance` 是**稳定 ID**（审查要求）——不随顺序变，保证用户配置在 agent 重排后不失效。

### 新增代码

| 文件 | 行数 | 作用 |
|---|---|---|
| `components/Workbench.tsx` | ~150 | 网格渲染 + 编辑态 |
| `components/ConfigForm.tsx` | ~100 | 根据 `contract.config` 生成表单 |
| `lib/layout.ts` | ~80 | 读写、合并、校验布局 |

**约 330 行**，不含拖拽库。

### 风险

属性编辑器的表达力受 `contract.config` 限制。第一版只支持 `string / number / boolean / color / select` 五种类型，够覆盖大部分场景。

---

## Q5. 如何保护用户布局，又允许 Agent 在授权下继续扩展？

审查驳回了我「接管后 agent 完全不能改布局」的方案，理由正确：用户接管不等于不需要 agent 帮忙。

### 机制：三层布局 + 显式授权

```
default_layout     agent 提供的默认布局
user_layout        用户实际使用的布局
proposed_layout    agent 提议的变更（待确认）
```

**规则：**

1. 用户没改过 → `user_layout` 为空，直接用 `default_layout`，agent 可以随便改
2. 用户改过 → `user_layout` 有值
3. agent 要改 → 写入 `proposed_layout`，页面上出现「有新布局建议」提示
4. 用户点「应用」→ `user_layout` 换成新值，`proposed_layout` 清空
5. 用户明确说「你帮我调」→ agent 直接写 `user_layout`（这算显式授权）

**`user_layout` 只记录差异**，不是全量：

```json
{ "overrides": { "summary-1": { "span": 12 }, "trend-1": { "hidden": true } } }
```

这样 agent 新增了组件，用户之前调过的仍然生效，新组件用默认值。

### 新增

`layout` 表加一个 `proposed_json` 字段，`PageHost` 里加一个提示条。

约 120 行。

### 风险

「差异合并」在删除组件时会歧义：用户调过 A，agent 删了 A——`overrides` 里的 A 变成孤儿。处理方式：加载时忽略找不到的 instance，不报错，也不自动清理（保留用户意图，等组件回来还能用）。

---

## Q6. 如何实现轻量化、可靠的原子写入及版本冲突检查？

审查驳回了我「布局与数据分离后永不冲突」的判断。正确——分离只避免跨类型覆盖，同类型并发照样冲突。

### 代码事实

`db.py` 已经用 `sqlite3` 上下文管理器，`set_kv` 是单条 `INSERT OR REPLACE`。**没有版本检查**。

### 动态环境机制

```sql
ALTER TABLE site_kv ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
```

写入改成条件更新：

```sql
UPDATE site_kv
   SET value_json = ?, revision = revision + 1, updated_at = ?
 WHERE key = ? AND revision = ?     -- 期望版本
```

`rowcount == 0` 表示版本已被别人改过 → 返回冲突，不覆盖：

```json
{ "ok": false, "reason": "conflict", "current_revision": 7, "your_revision": 6 }
```

SQLite 的 `UPDATE ... WHERE` 是原子的，不需要额外锁。**这就是「版本检查与写入之间不产生竞态」的实现方式**——检查条件本身在 UPDATE 语句里。

### 静态环境机制

- 写文件前先 `Path.write_text` 到 `.tmp`，再 `os.replace`（原子替换）
- 同一工作空间的并发用 `fcntl.flock` 文件锁
- 跨 agent 用 Git（各自分支，合并冲突由 git 报）

### 新增

| 项 | 行数 |
|---|---|
| `db.py` 加 `revision` 列 + 迁移 | ~40 |
| `set_kv_versioned` 方法 | ~30 |
| MCP 工具返回值加 `revision` | ~20 |
| 静态文件原子写工具 | ~40 |

**约 130 行**。

### 不引入

Redis、消息队列、分布式锁——审查明确不采纳，且单机 SQLite 事务足够。

---

## Q7. 如何利用现有主题系统建立确定性检查与修复能力？

### 代码事实

主题系统比审计报告里写的完善：

- `web/src/themes/warm.css`、`dark.css`、`cool.css` 三套
- 全部是 CSS 变量：`--c-bg` `--c-panel` `--c-panel2` `--c-line` `--c-ink` `--c-dim` `--c-faint` `--c-accent` `--c-accent2` `--c-ok` `--c-warn` `--c-bad`
- `theme.ts`（46 行）负责切换，写 `data-theme` 属性 + `localStorage`
- 支持 `--bg-image` 自定义背景

**已经有 token 体系，缺的是校验工具。**

### 机制：一个脚本，两类检查

**新增 `loomind_bench/tools/theme_lint.py`（约 180 行）**

**检查项：**

| 检查 | 判定 |
|---|---|
| 引用了不存在的变量 | 扫 `var(--c-xxx)`，与三套主题的变量并集比对 |
| 三套主题变量不一致 | warm 有 `--c-x` 但 dark 没有 → 切主题会漏 |
| 硬编码颜色 | 正则抓 `#hex` / `rgb(...)` 出现在 `.tsx` 里 |
| 使用了非语义 Tailwind 类 | `bg-white` `text-black` `bg-gray-*` 等黑名单 |
| 对比度 | 取 `--c-ink` 与 `--c-bg` 的 RGB，算 WCAG 对比度，< 4.5 报警 |

**自动修复（只修能唯一确定的）：**

- 三套主题缺变量 → 从其他主题补（值相同则直填，不同则报错不猜）
- 非语义 class → 有明确映射的直接换（`bg-white` → `bg-panel`，`text-gray-600` → `text-dim`）

**只报警不修：**

- 硬编码颜色（有设计意图，如状态色）
- 对比度不足（可能要改主题而不是改组件）

### 复用

`tools/build.py` 已有静态检查的雏形（导出 OSS 时会扫），可以复用文件遍历逻辑。

### 风险

审查已指出：「不能宣称仅通过源码扫描即可保证任意 JSX 的视觉质量」。所以这个工具定位是**发现问题**，不是**保证质量**。同理，对比度检查只能算静态色值，算不了运行时叠加效果。

---

## Q8. 如何复用现有构建工具生成完全不依赖后端的静态站点？

### 代码事实

`vite.config.ts` 已经很接近：

```ts
base: "/",
build: { outDir: "../loomind_bench/webdist", assetsDir: "assets" }
```

产物是 `index.html` + `assets/*`，**本来就是纯静态的**。唯一的耦合是运行时去 `/api/*` 拿数据。

### 机制：构建时把数据内联

**新增 `loomind_bench/cli.py` 的 `build` 子命令（约 120 行）：**

```
1. 读 instance/ 下所有 page.json + data
2. 生成 webdata.json
3. 写进 web/src/generated/data.ts（或 public/）
4. vite build（base 从 --base 参数取）
5. 输出到 --out 目录
```

`runtime.ts` 里判断：

```ts
// 有 window.__LOOMIND_DATA__ 就用它，没有才去 fetch
```

同一份前端代码，两种数据来源。

### 子路径部署

`base` 改成命令行参数，`--base /loomind/`。Vite 会自动处理资源路径。

### 新增

| 项 | 行数 |
|---|---|
| `cli.py` 的 `build` 命令 | ~120 |
| `runtime.ts` 的静态分支 | ~30 |
| `vite.config.ts` 改 base 可配 | ~5 |

### 验收

```bash
loomind build --out /tmp/static --base /
cd /tmp/static && python3 -m http.server 9999
# 浏览器打开，所有页面正常，Network 里没有 /api 请求
```

### 风险

静态版没有写能力。用户的布局调整存 `localStorage`，要写回仓库得走 CLI 或 agent——审查也认可这个边界。

---

## Q9. 如何让静态与动态环境共享组件及数据契约？

### 机制：契约写在 TypeScript 类型里，两个适配器各自实现

```ts
// lib/provider.ts
export interface DataProvider {
  listPages(): Promise<PageMeta[]>;
  getPage(id: string): Promise<{ data: unknown; revision: number }>;
  putPage(id: string, data: unknown, revision: number): Promise<{ revision: number }>;
}

// lib/provider-static.ts  —— 读 window.__LOOMIND_DATA__
// lib/provider-http.ts    —— fetch /api/v1/*
```

两套实现，**约 80 + 60 行**。组件只依赖 `DataProvider` 接口。

### 关键：统一的是语义，不是代码

审查明确「需要统一的是数据契约及行为语义，而不是强行统一底层技术」。

所以：

| 语义 | 静态 | 动态 |
|---|---|---|
| `revision` | 构建时的内容哈希 | DB 里的整数 |
| 写入冲突 | 抛错（静态不可写） | 返回 conflict |
| `reload()` | 空操作 | 重新 fetch |

组件不需要知道区别。

---

## Q10. 如何通过 Skills 与 CLI 建立 Agent 开发和维护闭环？

### 代码事实

已有 `skills/loomind-page/SKILL.md`（311 行），但内容是五区块那套，**需要重写**。

已有 CLI 子命令：`init` `seed` `serve` `mcp` `doctor` `export-oss` `page new/build/data/list/remove`。

### 机制：一个入口 + 按任务拆分的文档

```
skills/loomind/
├── SKILL.md              总入口：我现在要做什么？路由到下面
├── references/
│   ├── discover.md       工作空间里有什么
│   ├── maintain-data.md  日常数据维护
│   ├── develop-page.md   新建页面
│   ├── use-components.md 用标准组件拼页面
│   ├── develop-component.md  写自定义组件
│   ├── theme.md          主题规范
│   ├── workbench.md      布局与用户配置
│   └── verify.md         检查与发布
```

`SKILL.md` 只做路由，每个 `references/*.md` 按需加载——审查要求「不应将所有开发知识塞入一个巨大的 Prompt」。

### CLI 补什么

| 命令 | 作用 |
|---|---|
| `loomind page lint <id>` | 检查 page.json、contract、主题 |
| `loomind page preview <id>` | 起临时服务只看这一页 |
| `loomind build` | 静态构建 |
| `loomind check` | 全量检查（页面 + 组件 + 主题） |

### 闭环

```
agent 读 SKILL.md
  → 按任务读 references/xxx.md
  → 调 CLI（lint / build）
  → 调 MCP（page_read / page_write）
  → 失败则读结构化错误，修，重试
```

---

## Q11. 哪些已有功能需要适配，哪些可以原样保留？

### 原样保留（不动）

| 功能 | 理由 |
|---|---|
| `web/src/themes/*.css` 三套主题 | 已经是 token 体系，符合 Theme Contract |
| `theme.ts` | 切换逻辑正确 |
| 8 个基础组件（Card/Chip/Stat/DataTable/BarChart/ListRow/PageHeader/States） | 只需加 `contract` 声明 |
| `api.ts` 181 行类型 | 后端接口不变 |
| `loadPage.ts` | 加载机制通用 |
| 11 个 MCP 工具 | 业务对象不变 |
| `db.py` 的 `site_kv` | 加 `revision` 列即可 |
| `web_dist` 构建流程 | 只改 base 可配 |
| `install.sh` / `INSTALL.md` | 安装流程不变 |

### 需要适配

| 功能 | 改什么 |
|---|---|
| `App.tsx` | 硬编码路由 → 注册表驱动 |
| `useData.ts` | 每页面 hook → 统一 `usePageData` |
| `page_files.py` | 单文件 → 目录结构 |
| `CustomPage.tsx` | 加 contract 读取、错误隔离 |
| `server.py` 的 `/api/v1/pages` | 返回加 revision、schema |
| `CustomBlocks.tsx` | **删除** |
| `AutoRender.tsx` | **删除**（我上轮加的兜底，与「没组件就没有页面」冲突） |
| `skills/loomind-page` | 按 Q10 重写 |

### 不动的原因

审查明确：「不建议为了架构统一而立即重写全部已有页面。应当首先确定统一契约，并通过适配现有页面验证契约是否合理。」

---

## Q12. 如何通过少量真实页面验证上述机制？

### 选三个页面，覆盖三种形式

| 页面 | 形式 | 验证什么 |
|---|---|---|
| `Overview`（总览） | 改成工作台页 | 官方页面能否用注册表 + contract + layout 表达 |
| `fitness`（健身） | 纯自定义 JSX | agent 写的组件能否获得同样的 contract 能力 |
| `ledger`（账本） | 混合页 | 自由 JSX 里嵌 `<Workbench>` 是否可用 |

### 验收清单

**契约层**

- [ ] 三个页面都通过 `export const page` 或 `page.json` 声明自己
- [ ] `App.tsx` 里没有一个硬编码 `<Route>`
- [ ] 删掉 `Overview.tsx` 的 `export const page`，路由消失（证明注册表真的在起作用）

**组件层**

- [ ] `Stat` 加上 `contract` 后，能出现在 Workbench 的可添加列表里
- [ ] 自定义组件的 `contract` 与官方格式一致，能被同一套表单编辑

**布局层**

- [ ] 用户调整 `Overview` 的卡片顺序并保存
- [ ] agent 再改 `Overview` 的数据，用户顺序不变
- [ ] agent 提出新增一张卡片，页面出现建议提示，用户点应用后生效

**数据层**

- [ ] 两个 agent 同时写 `fitness` 数据，第二个收到 conflict
- [ ] 重新读取后写入成功

**主题层**

- [ ] `loomind check` 能扫出 `text-black` 并给出修复建议
- [ ] 三套主题切换后，三个页面都没有白底黑字

**静态层**

- [ ] `loomind build --out /tmp/s` 后，`/tmp/s` 直接用 http server 打开，三个页面都正常
- [ ] Network 面板里没有 `/api` 请求

**Agent 层**

- [ ] 一个 agent（如 codex）按 `skills/loomind/` 的指引，能独立完成「给 fitness 加一个图表」并跑通检查

### 验证通过的标准

六个层面全绿，且**没有为了通过验收而写的特例代码**。

---

## 附：与第一轮相比的判断修正

| 我原来的判断 | 审查结论 | 修正 |
|---|---|---|
| 不给自由 JSX 单独入口 | 驳回 | 承认错误：混淆了「谁写的」和「能否被编辑」。合同制可以覆盖自由 JSX |
| 强制新页面先由标准组件组合 | 驳回 | 同上 |
| 布局与数据分离后永不冲突 | 驳回 | 承认错误：分离只避免跨类型覆盖，同类型并发仍会冲突 |
| 页面未接管/已接管二态 | 修订 | 改成三层（default / user / proposed），agent 可提议 |
| 数据直连 site_kv | 修订 | 加 Provider 抽象，组件不知道数据从哪来 |
