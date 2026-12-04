# Loomind-Bench 文档索引

## 当前有效的需求

| 文件 | 管什么 | 状态 |
|---|---|---|
| `requirements-page-system.md` | **页面系统**：页面定义、TSX 组件、固定网格、独立布局、数据通道 | 当前 |
| `requirements-business-system.md` | **业务信息系统**：Agent 如何一次性获得整体上下文、如何维护记录 | 当前 |

这两份是分开的两套需求。页面系统先做；业务信息系统是后续方向，不要求同时实现。

两份的交界：页面系统负责「数据怎么存、怎么校验、怎么展示」，业务信息系统负责「Agent 怎么读到、读到之后判断该不该写」。

---

## 历史文档（保留备查，不代表当前方案）

| 文件 | 是什么 | 为什么保留 |
|---|---|---|
| `requirements-page-framework.md` | 第一版框架需求（13 节） | 业务信息那份从它演化出来，查来源用 |
| `review-round1.md` | 对第一版方案的审查意见（19 节） | 驳回了我三个判断，记录在案 |
| `audit-round2.md` | 我按审查要求回答的 12 个问题 | 里面的技术判断大部分仍然有效 |
| `gap-analysis.md` | 缺哪四层、为什么缺、参考 HA 与 Grafana | 背景理解 |
| `page-system-design.md` | 我写的第一版方案 | 已被 `requirements-page-system.md` 取代 |
| `plan-current.md` | 我写的简化版方案 | 部分被取代（`<Page>` 包装器、四档宽度都是错的） |
| `roadmap-page-framework.md` | 七步切分 | 基于旧需求，需要按新需求重排 |
| `architecture-review-and-datasource-design.md` | 更早的架构评审 | 数据源部分仍可参考 |
| `custom-pages.md` | 早期自定义页面说明 | 已被取代 |

---

## 已实现（代码事实）

| 能力 | 位置 | commit |
|---|---|---|
| 页面文件扫描（目录 + 单文件两种布局） | `core/page_files.py` | `9db021a` 起，`f53550a` 改 id 规则 |
| 布局校验（重叠/越界/尺寸/引用） | `core/layout.py` | `f307ab6` |
| 统一数据通道（校验 + 版本） | `core/page_store.py` | `f53550a` |
| 4 个页面 MCP 工具 | `agent/mcp.py` | `f53550a` |
| 组件动态加载 | `web/src/lib/loadPage.ts` | `9db021a` |
| esbuild 编译 `.jsx` | `cli.py` 的 `page build` | `9db021a` |
| `layout check` / `layout auto` | `cli.py` | `f307ab6` |

## 未实现

- 前端还不知道怎么读 `page.json` 的 `components` 数组画网格
- 标准组件库（Metric / DataTable / BarChart / Timeline / Progress / StatusList / Markdown / Card）
- 网格拖拽与用户编辑
- `theme.json` 文件化
- `llms.txt` 上下文输出（业务信息系统）
- 静态构建 `loomind build`

---

## 一个提醒

`requirements-business-system.md` 的核心判断值得单独记一笔：

> **对于 AI，首先建立广泛的整体认知通常比逐级探索目录更合适。**

所以 `loomind_pages()` 这种「列出所有页面」的工具，定位应该是**可选的核对手段**，不是默认入口。默认入口是直接给整份业务上下文。

当前实现的 `loomind_pages()` 提供了 `purpose`、`when`、`shape`，符合「让 agent 知道有什么」的要求，但还没有「一次给出全部业务内容」的能力。
