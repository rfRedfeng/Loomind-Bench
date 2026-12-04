# 页面框架改造：路线与当前状态

> 对应需求：`docs/requirements-page-framework.md`（13 节，完整框架需求）
> 本文件只记录**切分与进度**，不复述需求内容。

---

## 一、需求 vs 已实现

需求文档描述的是完整框架，当前代码只覆盖其中一小部分。

| 需求章节 | 现状 | 差距 |
|---|---|---|
| 二、页面四部分（Definition/Data/Component/**Layout**） | 有定义、数据、组件 | **缺 Layout 层** |
| 三、标准组件 + Component Registry | 无 | 全部缺失 |
| 四、Workbench 用户自主编辑 | 无 | 全部缺失 |
| 五、Design Tokens + 确定性检查 | 只有 4 个主题 | 缺 token 抽象与检查工具 |
| 六、Data Provider 抽象 | 数据直连 `site_kv` / 文件 | **缺抽象层** |
| 七、版本、冲突、多 Agent | 无 | 全部缺失 |
| 八、Skills 与开发协议 | 有 `skills/loomind-page` | 只覆盖页面开发，缺分层 |
| 九、Agent 循环 7 步协议 | 4 个计划中的 MCP 工具 | 缺 Discover/Decide 的引导 |
| 十、静态工作空间（GitHub Pages） | 无，强依赖 FastAPI + SQLite | 全部缺失 |
| 十一、动态后端 + SDK | 部分（MCP、HTTP API） | 缺 SDK |

---

## 二、三处关键认知修正

**1. Layout 是独立层，不是写死在组件里。**
组件负责「怎么画」，布局负责「放在哪、多大、显不显示」。用户调布局不改 JSX，agent 更新组件不覆盖用户调整。因此 `layout` 必须单独存储，且与用户个人配置分离。

**2. 主题不能靠提示词约束。**
「在 skill 里要求 agent 别写死颜色」不可靠。需要确定性检查：扫描源码中不符合 token 的颜色、引用不存在的变量、可验证的对比度问题；明确问题自动修，涉及审美的问人。

**3. 组件不能知道数据来自哪。**
同一份组件代码要能在静态（JSON 文件）、SQLite、HTTP API 三种后端下运行。需要 Data Provider 抽象层，组件只面向统一接口。

---

## 三、实施切分

原则：每步能独立验收、不互相阻塞、做完就能上线。

| 步骤 | 内容 | 验收标准 | 状态 |
|---|---|---|---|
| 1 | 页面四层（Definition/Data/Component/Layout）+ Data Provider 抽象，动态模式先行 | 现有页面能用同一套加载 | 未开始 |
| 2 | Component Registry + 首批标准组件（指标卡、表格、时间轴、进度条、标签、容器） | 不写 JSX 也能拼出完整页面 | 未开始 |
| 3 | Design Tokens + 确定性检查（硬编码颜色、不存在的变量、对比度） | 检查能出报告，明确问题自动修 | 未开始 |
| 4 | Workbench（只改 layout 配置，不碰 JSX） | 用户能拖动、隐藏、改标题并保存 | 未开始 |
| 5 | 版本与冲突（revision + 拒绝覆盖） | 两个 agent 同时写不互相覆盖 | 未开始 |
| 6 | MCP 7 步协议 + Skills 分层 | agent 一遍走完 Discover→Verify | 未开始 |
| 7 | 静态构建（无后端运行） | `loomind build` 出静态目录，直接开 index.html | 未开始 |

建议先做 **1 + 2**：地基立住，同时立刻有可见成果，能检验契约设计是否正确。3–7 按序，每步独立可上线。

---

## 四、已完成的底座（commit `9db021a`）

这些不是设想，已实测：

- `core/page_files.py` —— 扫描 `instance/pages/`，文件名即页面 id
- `GET /api/v1/pages` / `GET /api/v1/pages/{id}`
- `/custom-pages/*` 静态服务
- `web/src/lib/loadPage.ts` —— `<script>` 标签加载组件，错误显式抛出
- `main.tsx` —— React 挂 `window`，组件无需打包 React
- `loomind page build <id>` —— esbuild 编译 `.jsx` → IIFE
- 实测：agent 写的两列布局组件加载成功，自定义 `grid-template-columns` 生效

## 五、待清理

按新需求，以下实现方向已被否定，需要移除或改写：

| 项 | 原因 |
|---|---|
| `web/src/components/AutoRender.tsx` | 通用 JSON 渲染器是「页面可以没有组件」的兜底，与「没有组件 = 没有页面」冲突 |
| `skills/loomind-page/SKILL.md` 中的五区块描述 | `items`/`kpis`/`table`/`body` 是固定 schema，与「布局绝对自由」冲突 |
| `page_files.py` 读 `.json` 单文件 | 需改为 `pages/<id>/page.json` 目录结构 |

---

## 六、待定

需求文档本身留下的开放问题，实施前需要明确：

1. **schema 变更时老数据不合规** —— 拒绝加载 / 自动补默认值 / 标记待迁移？（倾向标记）
2. **内置页面的 `purpose` 谁写** —— 作者写死，还是允许用户在 `site.json` 覆盖？
3. **`loomind page build` 依赖 esbuild** —— 是否要求 `install.sh` 强制装 node？
4. **静态模式与动态模式的数据同步** —— 静态版用户改动如何写回仓库？
5. **自定义 JSX 的信任边界** —— 文档已指出「基础校验不等于安全沙箱」，是否需要在 UI 上明确提示用户？
