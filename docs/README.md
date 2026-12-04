# Loomind-Bench 文档

两份需求，分开的两件事。

| 文件 | 管什么 |
|---|---|
| `requirements-page-system.md` | **页面系统**：数据通道、TSX 组件、固定网格、独立布局、主题、静态部署 |
| `requirements-business-system.md` | **业务信息系统**：Agent 如何一次性获得整体上下文、判断维护时机、执行记录 |

**顺序**：页面系统先做。业务系统的策略不作为页面重构的前置条件。

**边界**：

```
页面系统  →  页面定义、Schema、数据、revision、组件、布局
              ↓ 共享同一份业务数据，不另建 AI 数据库
业务系统  →  读这些信息生成 Agent 上下文、判断该不该写、调受控入口写入
```

页面渲染不依赖 AI 上下文；AI 获取业务信息也不解析 TSX 或读布局坐标。

---

## 已实现

| 能力 | 位置 | commit |
|---|---|---|
| 页面文件扫描（目录 + 单文件两种布局） | `core/page_files.py` | `9db021a` `f53550a` |
| 布局校验：重叠、越界、尺寸、引用 | `core/layout.py` | `f307ab6` |
| 统一数据通道：Schema 校验 + revision | `core/page_store.py` | `f53550a` |
| 4 个页面 MCP 工具 | `agent/mcp.py` | `f53550a` |
| 组件动态加载（IIFE） | `web/src/lib/loadPage.ts` | `9db021a` |
| `loomind page build`（esbuild 编译 JSX） | `cli.py` | `9db021a` |
| `loomind layout check` / `layout auto` | `cli.py` | `f307ab6` |

工具清单（MCP 共 14 个）：

```
loomind_pages()                         列表 + purpose + when + shape
loomind_page(id)                        定义 + schema + 数据 + revision + 布局
loomind_page_write(id, data, revision)  写数据，校验 + 版本
loomind_page_layout(id, layout?, rev?)  读或写布局，重叠/越界直接拒绝
```

## 未实现

- **前端还不知道怎么读 `components` 数组画网格**
- 8 个标准组件（Metric / DataTable / BarChart / Timeline / Progress / StatusList / Markdown / Card）
- 网格拖拽与用户编辑（需先选型网格库）
- `theme.json` 文件化
- `instance/components/*/component.json` 组件声明
- 静态构建 `loomind build --out dist/`
- `llms.txt` 上下文输出（属业务系统）

---

## 三条容易搞错的地方

**1. 布局和数据必须分开存。**
数据进 SQLite（`site_kv`，key=`page:<id>`），布局进 `instance/pages/<id>/layout.json`。
分开才有「agent 改数据不会动用户排好的布局」。

**2. 没有 `components` 就没有页面。**
不存在「没有组件时用通用渲染器兜底」——那会让「页面可以没有组件」变成合法状态。

**3. 自由 TSX 组件也可以是可编辑的。**
只要它声明了尺寸约束，就能进网格。不需要单独一套「自由页面」机制。
