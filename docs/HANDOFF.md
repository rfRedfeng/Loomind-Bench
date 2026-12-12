# 交接：当前代码状态与契约

> 写给接手的人（或 agent）。只陈述事实，不写计划。

---

## 一、仓库里现在有什么

### 已提交，能跑

| 模块 | 作用 | commit |
|---|---|---|
| `core/page_files.py` | 扫描 `instance/pages/<id>/page.json`，返回规范化记录 | `9db021a` `f53550a` |
| `core/layout.py` | 网格布局校验 + 自动排布 | `f307ab6` |
| `core/page_store.py` | **唯一写入入口**：Schema 校验 + revision 版本控制 | `f53550a` |
| `agent/mcp.py` | 4 个页面工具（总工具数 10 → 14） | `f53550a` |
| `cli.py` | `page build` / `layout check` / `layout auto` | `9db021a` `f307ab6` |
| `web/src/lib/loadPage.ts` | 用 `<script>` 标签加载 `/custom-pages/<id>.js` | `9db021a` |
| `web/src/main.tsx` | 把 React / ReactDOM 挂到 `window` | `9db021a` |
| `web/src/pages/CustomPage.tsx` | 加载组件，失败显式报错 | `9db021a` |

### 未提交（正在被改动，不要覆盖）

- `core/page_files.py` —— 新增 `formatVersion`/`schemaVersion`/`revision` 到保留字段、id 必须匹配目录名、route 允许 `/`、组件 id 唯一校验
- `loomind_bench/page_system/` —— 新建目录，含 6 个页面的 `page.json` + `layout.json`（overview / projects / ideas / calendar / activity / usage）

---

## 二、契约定死的部分

### page.json

```json
{
  "id": "fitness",
  "route": "/fitness",
  "label": { "zh-CN": "健身", "en-US": "Fitness" },
  "order": 100,
  "purpose": "记录训练次数、趋势和内容",
  "when": "每次训练结束后更新",
  "schema": { "type": "object", "required": ["summary"], "properties": { ... } },
  "components": [
    { "id": "count", "type": "Metric", "bind": "/summary/count", "props": { "label": "本月次数" } }
  ]
}
```

**保留字段**（不会被当成业务数据）：

```
id  route  label  order  hidden
purpose  when                     给 agent 看：干什么、什么时候写
schema  components                数据契约 + 组件实例
formatVersion  schemaVersion  revision   版本（正在加）
```

**其余全部是业务数据。**

### 页面 id 规则

- 目录形式 `pages/fitness/page.json` → id 是**父目录名** `fitness`
- 单文件形式 `pages/fitness.json` → id 是文件 stem（兼容旧版）
- 必须匹配 `^[a-z][a-z0-9_-]{0,39}$`

### layout.json

```json
{
  "revision": "1",
  "desktop": [
    { "id": "count",   "x": 0, "y": 0, "w": 3, "h": 2 },
    { "id": "trend",   "x": 3, "y": 0, "w": 9, "h": 4 },
    { "id": "records", "x": 0, "y": 4, "w": 12, "h": 5 }
  ],
  "mobile": [
    { "id": "count", "x": 0, "y": 0, "w": 12, "h": 2 }
  ]
}
```

**12 列网格**。`x/y/w/h` 都是整数。

---

## 三、校验规则（已实现，不要复制逻辑）

### 布局五类错误

| rule | 触发 |
|---|---|
| `unknown-component` | box 的 id 不在 `page.json` 的 components 里 |
| `duplicate-id` | 同一个 id 出现两次 |
| `out-of-bounds` | `x + w > 12` |
| `negative-position` | `x < 0` 或 `y < 0` |
| `below-min-size` / `above-max-size` | 违反组件声明的尺寸 |
| `overlap` | 两个矩形相交 |

**错误信息带修复建议**，agent 可以照着改：

```
layout rejected (2 problems):
  - [out-of-bounds] desktop[1] spans columns 2..13 but the grid has 12
    fix: set x <= 0 or shrink w; the last valid x for w=12 is 0
  - [overlap] 'count' at (0,0) 3x2 overlaps 'records' at (2,1) 12x5
    fix: move 'records' below: set its y to 2
```

### 一个必须知道的分支

**`mobile` 断点不校验宽度。**

`maxSize: [6,4]` 是桌面约束。手机整行是 12 列，但实际物理宽度比桌面 6 列还窄，如果也校验就永远过不了。

实现：`check_layout(..., enforce_width=(bp == "desktop"))`。

---

## 四、数据存储

### 数据 → SQLite

```sql
site_kv(key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT, revision INTEGER DEFAULT 1)
```

- key = `page:<id>`
- revision 已加迁移（老库 `PRAGMA table_info` 检查后 `ALTER TABLE`）

### 布局 → 文件

`instance/pages/<id>/layout.json`，写入走「临时文件 + `os.replace`」保证原子。

### 为什么分开放的

数据变得频繁、需要事务和版本；布局变得少、需要 git diff 能看到。
分开之后 **agent 写数据永远不会碰到用户排好的布局**。

---

## 五、MCP 工具

```
loomind_pages()                         列表 + purpose + when + shape
loomind_page(page_id)                   定义 + schema + 数据 + revision + 布局
loomind_page_write(page_id, data, revision)     写数据
loomind_page_layout(page_id, layout?, revision?) 读或写布局
```

`shape` 是自动算的紧凑描述：

```
{sessions[12] {date, name, sets}}     ← 数组 12 条，每条三个字段
{summary:{count:int}, sessions:[]}    ← 对象
```

**写入失败返回结构化原因**：

```json
{ "ok": false, "reason": "schema_violation", "message": "...", "errors": [...] }
{ "ok": false, "reason": "conflict", "message": "你基于 revision 1，当前是 2" }
{ "ok": false, "reason": "invalid_layout", "message": "...", "errors": [...] }
```

---

## 六、断点

**前端还不读 `components` 数组画网格。**

`GET /api/v1/pages/{id}` 现在返回的还是旧结构（`data` 直接是 JSON 内容），需要改成：

```json
{
  "id": "fitness",
  "label": "健身",
  "route": "/fitness",
  "purpose": "...",
  "when": "...",
  "schema": { ... },
  "components": [ ... ],
  "data": { ... },
  "revision": 3,
  "layout": { "desktop": [...], "mobile": [...] },
  "layout_revision": 1
}
```

然后前端要做：
1. 按 `components[].bind` 用 JSON Pointer 从 `data` 取值
2. 按 `layout` 把组件放进网格
3. 组件不存在的 `type` 要显式报错，不能静默跳过

---

## 七、坑

**1. `page_files.py` 的 RESERVED 少一个字段，那个字段就会被当成业务数据。**
已有教训：`components` 曾被当成 data，导致 `layout auto` 读不到组件声明。

**2. esbuild 转译 ≠ TypeScript 类型检查。**
`page build` 只做语法转换。类型错误要单独跑 `tsc -b`。

**3. `<script>` 加载的组件不能 `import React`。**
用全局 `React`。主应用已经把 React 挂在 `window` 上，两份 React 实例会导致 hooks 崩溃。

**4. 组件必须自己注册到全局：**
```jsx
window.__LOOMIND_PAGES__ = window.__LOOMIND_PAGES__ || {};
window.__LOOMIND_PAGES__.fitness = Fitness;
```
漏了这两行，页面会静默回退到「无组件」状态。

**5. 静态构建和动态部署共用同一个 `.js` 产物**，不要为两条路径分别编译。

---

## 八、验证命令

```bash
# 布局校验（失败退出码 1）
loomind layout check fitness --config instance/site.json

# 从 components 自动生成无重叠布局
loomind layout auto fitness --config instance/site.json --force

# 编译组件
loomind page build fitness --config instance/site.json

# 起服务
loomind serve --config instance/site.json --port 8100
```

MCP 工具测试（stdio）：

```bash
python -m loomind_bench mcp --config instance/site.json
```

---

## 九、文档

- `docs/requirements-page-system.md` —— 页面系统需求（当前有效）
- `docs/requirements-business-system.md` —— 业务信息系统需求（后续方向，不阻塞页面系统）
- `docs/README.md` —— 索引与实现状态
