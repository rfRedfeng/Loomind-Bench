# 页面系统：当前是怎么做的

> 2026-12-05 ｜ 只描述现状，不含方案对比。

## 一、一个页面由两个文件决定

```
instance/pages/<id>/
  page.json     这页有什么（路由、组件清单、数据契约）
  layout.json   每个组件多大、在哪
```

数据不在这两个文件里，在数据库。


内置页面放在 `loomind_bench/page_system/pages/<id>/`。用户一旦编辑页面，整份复制到 `instance/pages/<id>/`，之后以 instance 为准。

### 复制规则

`definitions()` 扫描两个目录后合并：

- 内置页面全部收进来
- instance 里同 id 的页面替换掉内置那份
- instance 里新 id 的页面追加
- 系统页（`/settings`、`/connections`）不能被覆盖

## 二、page.json 写什么

以总览页为例：

```json
{
  "id": "overview",
  "route": "/",
  "label": "协作总览",
  "order": 0,
  "purpose": "查看当前焦点、项目协作与待决事项",
  "when": "业务数据更新后刷新",
  "schema": {
    "type": "object",
    "required": ["summary", "focus", "blocked", "projects"]
  },
  "components": [
    {
      "id": "projects-count",
      "type": "Metric",
      "bind": "/summary/projects",
      "props": { "label": "项目", "heading": "项目" }
    },
    {
      "id": "focus",
      "type": "Detail",
      "bind": "/focus",
      "props": {
        "heading": "当前焦点",
        "title": "name",
        "tags": ["status", "deadline"],
        "fields": [
          { "key": "doing", "label": "在做" },
          { "key": "next", "label": "下一步" }
        ]
      }
    }
  ]
}
```

### 字段说明

| 字段 | 给谁用 | 作用 |
|---|---|---|
| `id` | 前端 / 文件系统 | 页面标识，等于目录名 |
| `route` | 前端 | URL 路径 |
| `label` | 前端 | 侧栏显示的名字 |
| `order` | 前端 | 侧栏排序，小的在前 |
| `purpose` | agent | 这页干什么用 |
| `when` | agent | 什么时候该动这页 |
| `schema` | agent + 后端 | 这页的数据必须长什么样（JSON Schema） |
| `components` | 前端 | 画哪些组件 |

`purpose` / `when` / `schema` 是写给 AI 的说明书。人看页面本身，不看这三个字段。

### 组件条目

```json
{
  "id": "focus",              // 这页里唯一，layout.json 靠它对应
  "type": "Detail",           // 组件目录里的名字，决定怎么画
  "bind": "/focus",           // 从页面数据里取哪条路径
  "props": { ... },           // 怎么画：标题、字段映射、格式
  "minSize": [3, 2],          // 可选，拖拽时的最小尺寸
  "maxSize": [12, 20]         // 可选，最大尺寸
}
```

`bind` 是一个 JSON Pointer 风格的路径，空字符串表示整份数据。

`props` 里混了两类：

```
heading / suffix / tone / format   显示配置（长什么样）
title / tags / meta / fields       字段映射（从数据里读哪个字段）
```

## 三、layout.json 写什么

```json
{
  "revision": 3,
  "desktop": [
    { "id": "projects-count", "x": 0, "y": 0, "w": 3, "h": 2 },
    { "id": "focus", "x": 0, "y": 2, "w": 6, "h": 5 }
  ],
  "mobile": [
    { "id": "projects-count", "x": 0, "y": 0, "w": 12, "h": 2 }
  ]
}
```

- 12 列网格
- 行高 48px
- 组件间距 16px
- `revision` 每次保存 +1，用于冲突检测

手机断点固定 12 列（但物理宽度更窄），只校验高度不校验宽度。

### 校验

`core/layout.py` 的 `check_layout()` 检查四类问题：

| 规则 | 含义 |
|---|---|
| `overlap` | 两个组件重叠 |
| `out-of-bounds` | 超出 12 列或 y < 0 |
| `below-min-size` | 小于组件的 `minSize` |
| `above-max-size` | 大于组件的 `maxSize` |

失败时返回问题列表，每条带 `rule`、`message`、`fix`：

```
[overlap] 'count' at (0,0) 3x2 overlaps 'trend' at (2,1) 9x4
  fix: move 'trend' below: set its y to 2
```

保存时校验不通过就拒绝写入。

## 四、组件怎么画

只有一份组件目录，`web/src/page-system/standard.tsx`，12 个：

| 组件 | 期望的数据 |
|---|---|
| `Metric` | 数字或字符串 |
| `Markdown` | 字符串 |
| `DataTable` | 对象数组 |
| `BarChart` | `{label, value}` 数组 |
| `Progress` | 0–100 的数字 |
| `StatusList` | `{label, status}` 数组 |
| `Card` | 任意 |
| `List` | 对象数组 + 字段映射 |
| `Timeline` | 对象数组 + 字段映射 |
| `Calendar` | `{label, weeks, cells}` |
| `Detail` | 对象 + 字段映射 |
| `MasterDetail` | 对象数组 + 字段映射 |

每个组件声明两样东西：

```ts
{
  id: 'List',
  dataSchema: { type: 'array', items: { type: 'object' } },  // 要什么数据
  minSize: [3, 4],                                            // 最小尺寸
  render: List,                                               // 怎么画
}
```

### 组件不认识业务

`List` 显示项目、显示决策、显示动态，用的是同一个组件：

```json
// 显示项目
{ "type": "List", "bind": "/projects",
  "props": { "title": "name", "tags": ["status"], "meta": "days_left" } }

// 显示决策
{ "type": "List", "bind": "/blocked",
  "props": { "title": "question", "tags": "options" } }
```

区别只在 `props` 里填的字段名。组件不知道"项目"是什么。

### 渲染流程

```
PageHost
  ↓ 拿到 page.data 和 definition.components
  ↓ 对每个组件：
      1. 按 bind 从 data 里取路径 → 得到这个组件的数据
      2. 用组件的 dataSchema 校验，不合格显示「组件错误」
      3. 调用组件的 render，传入 data 和 props
  ↓ 按 layout.json 的坐标摆放
```

组件没有 `bind` 时（刚加进画布），按 `dataSchema.type` 给默认值：

| 类型 | 默认值 | 显示 |
|---|---|---|
| array | `[]` | 「暂无记录。」 |
| number | `0` | `0` |
| string | `''` | 空 |
| object | `{}` | 空 |

不报错，也不猜数据。

## 五、数据怎么来

`loomind_bench/core/page_runtime.py`：

```python
def business_data(page_id, db, cfg, locale=None):
    if page_id == 'overview':
        status = db.get_status()
        projects = db.list_projects()
        focus = status.get('focus')
        return dict(
            summary=dict(
                projects=len(projects),
                available=len(status['available']),
                claimed=len(status['claimed']),
                blocked=len(status['blocked']),
            ),
            focus=focus,
            blocked=status['blocked'],
            projects=[p for p in projects if not focus or p['slug'] != focus['slug']],
        )
    if page_id == 'projects':
        projects = db.list_projects()
        return dict(
            main=[p for p in projects if p.get('is_main')],
            others=[p for p in projects if not p.get('is_main')],
        )
    if page_id == 'ideas':     return dict(ideas=db.list_ideas())
    if page_id == 'activity':  return dict(items=db.get_timeline(days=14)['items'])
    if page_id == 'calendar':  return dict(months=build_calendar_viewmodel(...)['months'])
    if page_id == 'usage':     return dict(totals=…, trend=…, sources=…)
    raise KeyError(page_id)
```

**一个页面一段代码**，返回值就是这页的完整数据，前端按 `bind` 取子路径。

### 请求链路

```
GET /api/v1/pages/overview
  ↓
server.py
  ├─ definitions()          拿到页面定义（instance 优先）
  ├─ business_data(…)       有处理器就实时算
  │  或 pages.read_data(…)  没有处理器就读 site_kv
  └─ 拼成 {definition, data, layout, capabilities}
  ↓
前端 PageHost
```

判断依据是**有没有业务处理器**，不是文件在哪。内置页和它的 instance 副本走同一段计算。

### 用户自己的页面

没有业务处理器的页面，数据存 `site_kv`，key 是 `page:<id>`：

```python
# 写入
page_store.write_data(page_id, data, revision)
  ├─ JSON Schema 校验
  ├─ revision 冲突检测
  └─ 写 site_kv
```

`revision` 不匹配时拒绝写入，前端提示"数据已被修改，请刷新"。

### 页面相关的接口

| 方法 | 路径 | 作用 |
|---|---|---|
| `GET` | `/api/v1/pages` | 页面清单 |
| `GET` | `/api/v1/pages/{id}` | 单页：定义 + 数据 + 布局 |
| `POST` | `/api/v1/pages/{id}/components` | 新建组件实例 |
| `DELETE` | `/api/v1/pages/{id}/components/{cid}` | 删除组件实例 |
| `GET` | `/api/v1/pages/{id}/layout` | 读布局 |
| `PUT` | `/api/v1/pages/{id}/layout` | 写布局（带 revision） |

## 六、编辑怎么做

### 进编辑模式

点页面右上角的编辑图标，进入编辑状态。

### 侧栏

左侧列出 12 个组件，点一下就在画布最下方新建一个实例。

新建的实例：

- `type` 是选的组件
- `id` 是 `<type>-<n>`，保证唯一
- 没有 `bind`，显示空状态
- `layout.json` 的 desktop 和 mobile 各加一个 4×3 的格子（mobile 整行 12）

### 拖拽

拖动位置、拖右下角改大小。松手后：

1. `check_layout()` 校验
2. 通过则 `PUT /api/v1/pages/<id>/layout`，带 `revision`
3. 服务端比对 `revision`，一致才写
4. 写成功 `revision` + 1

### 删除

点组件右上角的 ×，调 `DELETE /api/v1/pages/<id>/components/<cid>`：

- 从 `page.json` 的 `components` 移除
- 从 `layout.json` 的 desktop 和 mobile 移除对应格子

### 首次编辑会复制文件

`load_writable()` 在内置页第一次被编辑时：

1. 复制 `page.json` 到 `instance/pages/<id>/`
2. 复制 `layout.json` 到同一位置

**两份必须一起复制**。只复制定义会让原有布局丢失——新组件成为 layout 里唯一一条，其余 6 个组件没有坐标，直接不显示。

## 七、MCP 工具

agent 通过 4 个工具操作页面：

| 工具 | 作用 |
|---|---|
| `loomind_pages()` | 列出所有页面：`id`、`label`、`purpose`、`when`、`components`、`shape`、`updated` |
| `loomind_page(id)` | 读单页：完整定义 + 数据 + 布局 |
| `loomind_page_write(id, data, revision)` | 写数据（只对有 `site_kv` 存储的页面有效） |
| `loomind_page_layout(id, breakpoint, boxes)` | 改布局 |

`loomind_pages()` 返回的 `shape` 是从实际数据算出来的，比如：

```
shape: { sessions: "2 条 {date,name,sets}" }
```

agent 不需要人告诉它该动哪页，看 `purpose` + `when` 就能判断。

### 错误格式

```json
{
  "ok": false,
  "reason": "schema_violation",
  "message": "数据不符合 Schema",
  "detail": "data must have required property 'summary'"
}
```

布局冲突：

```json
{
  "ok": false,
  "reason": "invalid_layout",
  "problems": [
    { "rule": "overlap", "message": "'a' 与 'b' 重叠", "fix": "把 'b' 的 y 设为 3" }
  ]
}
```

## 八、命令行

```bash
loomind page new <id>              新建页面目录
loomind page build                 构建静态快照
loomind layout check <id>          检查布局，退出码 1 表示有问题
loomind layout auto <id> --force   自动排版（把重叠的往下推）
```

## 九、文件位置

| 内容 | 路径 |
|---|---|
| 页面定义 | `instance/pages/<id>/page.json` |
| 布局 | `instance/pages/<id>/layout.json` |
| 内置页面 | `loomind_bench/page_system/pages/<id>/` |
| 数据组装 | `loomind_bench/core/page_runtime.py` → `business_data` |
| 页面读写 | `loomind_bench/core/page_store.py` |
| 布局校验 | `loomind_bench/core/layout.py` |
| 组件增删 | `loomind_bench/core/page_components.py` |
| 组件目录 | `web/src/page-system/standard.tsx` |
| 网格宿主 | `web/src/page-system/PageHost.tsx` |
| 组件侧栏 | `web/src/page-system/ComponentPanel.tsx` |
| 前端构建产物 | `loomind_bench/webdist/` |

## 十、当前六个页面

| 页面 | 路由 | 组件 |
|---|---|---|
| 协作总览 | `/` | Metric×4、Detail、List、List |
| 项目 | `/projects` | List、List（分组） |
| 想法 | `/ideas` | MasterDetail |
| 日程 | `/calendar` | Calendar、Calendar |
| 动态 | `/activity` | Timeline |
| 用量 | `/usage` | Metric×4、BarChart、DataTable |

另有三个不在 `page.json` 体系里、前端写死的页面：`/connections`、`/settings`、登录页。
