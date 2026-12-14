# P1 核心引擎实施计划（File-First + 通用组件）

> 状态：实施中（`dev` 分支，测试通过后再合并回 `main`）  
> 基线：`main` (`5a4323e`) · R1 验收通过

## 范围与设计边界

1. **聚焦新架构**：保持既有 4 个旧内置协作页（`projects`/`ideas`/`calendar`/`activity`）只读兼容不动，全部开发精力投入 File-First `datasets` + `app.json` + 确定性 `Builder` + 通用 React 组件。
2. **人机职责边界**：人类 Web 界面专注日常数据读写与本地临时筛选/排序；结构变更（建应用、Schema 演进、增删改视图、删应用、回退）统一经 Agent 调用 `loomind_app` 的 `preview -> publish` 管线完成，`app.json` 为唯一真源。
3. **存储原则**：零新增 SQLite 表，全部数据集与演进历史均基于本地文件锁 + `.backup/` + `.txn` 原子事务。

---

## 里程碑 1 · File-First 数据层升级（`datasets.py` / `operations.py` / `data_api.py`）

- [x] 新增字段类型：`enum`（必填有序 `options`）、`tags`（字符串数组）、`date`（`YYYY-MM-DD` 严格日期校验）；支持字段 `label` 与 `archived`。
- [x] 安全增量 Schema 演进（`DatasetStore.evolve_schema`）：支持 `add_field`、`update_field`（禁止改 `type`、禁止移除仍在使用的 `enum` 选项）、`archive_field`（禁止归档 `documents` 正文字段与 `parent_ref`），支持 `dry_run` 与 `.txn` 原子提交。
- [x] 查询与聚合扩展：`read` 支持结构化多条件 `filter`（`eq`/`ne`/`in`/`contains`/`gte`/`lte`）与多字段 `sort`；`aggregate` 补齐 `sum`、`avg`、`group_by`（按 `enum`/`boolean`/`tags`/`text`/`date` 分组计数、求和或均值）。
- [x] 新增测试 `tests/test_p1_datasets_evolution.py` 验证全部分支与 HTTP/MCP 一致性。（2026-12-14：`tests/test_p1_datasets_evolution.py` 通过）

## 里程碑 2 · Builder 组件扩展与生命周期闭环（`builder.py` / `builder_api.py` / `mcp.py`）

- [x] 在 `component-manifest.json` 与 `standard.manifest.json` 注册 `RecordTable`、`KanbanBoard`、`ChartCard`，并扩展 `Metric.op` 支持 `sum` / `avg`。
- [x] `BuilderService` 支持编译 `RecordTable`、`KanbanBoard`、`ChartCard`；`preview_patch` 新增 `evolve_dataset` 动作（同批先演进数据集再添加依赖新字段的视图）。
- [x] 总览 `ViewRef` 扩展：支持将 `ChartCard` 与 `Metric` 一并固定到总览，实时查询并逐次鉴权。
- [x] 应用生命周期：`preview_patch` 前自动保留 `.history/` 快照；支持 `mode="rollback"` 回退上一版本且不破坏业务数据；支持 `mode="delete"` 级联摘除总览 `ViewRef` 并默认保留业务数据集。
- [x] 新增测试 `tests/test_p1_builder_lifecycle.py`。（2026-12-14：已通过 `tests/test_p1_builder_lifecycle.py`）

## 里程碑 3 · 前端通用组件三件套与体验升级

- [x] 实现 `RecordTable.tsx`（多字段渲染/编辑、搜索、枚举筛选、排序、分页、CAS 冲突保留草稿、窄屏无横向溢出）。
- [x] 实现 `KanbanBoard.tsx`（按 `enum` 分栏、列统计、快速新建、无障碍状态下拉切换与拖拽、窄屏适配）。
- [x] 实现 `ChartCard.tsx`（基于 `group_by` 实时柱图，无权/失效立即清空）及 `ViewRef.tsx` 对 `ChartCard` 的渲染支持。
- [x] 升级 `Metric`（支持 `sum`/`avg`）与 `TaskList`（展示可选 `enum`/`date`/`tags` 徽标），并通过 `npm run check:theme && npm run build`。（2026-12-14：已通过）

## 里程碑 4 · 端到端验收、无头浏览器与全量回归

- [x] 新增 `tests/test_p1_e2e_acceptance.py` 黑盒闭环验收。（2026-12-14：已通过）
- [x] 新增 `examples/p1/verify_browser.py` 并运行 `examples/r1/verify_browser.py` 与 `examples/p1/verify_browser.py`（1280px 桌面 + 390px 手机真实 Chromium 交互）。（2026-12-14：两套无头 Chromium 1280px/390px 均通过）
- [x] 执行 `npm run check:theme && npm run build` 与完整非遗留 `pytest` 回归集并更新本计划状态。（2026-12-14：`npm run check:theme && npm run build` 通过；`/tmp/loomind-r2-runtime/bin/python -m pytest -q --ignore=tests/test_loomind.py` **138 passed**）
