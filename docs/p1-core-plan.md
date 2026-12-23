# P1 核心引擎实施计划（File-First + 通用组件）

> 2026-12-15 在 `dev` 工作树完成 P1 修复复验。下文记录当时的设计和测试范围。
> 基线：`main` (`5a4323e`) · R1 验收通过

## 范围与设计边界

1. **聚焦新架构**：保持既有 4 个旧内置协作页（`projects`/`ideas`/`calendar`/`activity`）只读兼容不动，全部开发精力投入 File-First `datasets` + `app.json` + 确定性 `Builder` + 通用 React 组件。
2. **人机职责边界**：人类 Web 界面专注日常数据读写与本地临时筛选/排序；结构变更（建应用、Schema 演进、增删改视图、删应用、回退）统一经 Agent 调用 `loomind_app` 的 `preview -> publish` 管线完成。`app.json` 保存应用声明，数据集的 `schema.json` 定义当前字段契约。回退应用视图时沿用现行数据契约。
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
- [x] 应用生命周期：预览只生成计划。发布修改或回退时，在覆盖页面配置前写入 `.history/`，按版本保留最近 10 份应用声明；支持 `mode="rollback"` 回退上一版本且不破坏业务数据；支持 `mode="delete"` 级联摘除总览 `ViewRef` 并默认保留业务数据集。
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

---

## 收尾核查与加固（P1.1–P1.5）

- **P1.1 删除安全与事务恢复**：`delete_datasets` 严格校验布尔类型（HTTP/Builder `type(delete_datasets) is not bool` 拒绝、MCP `StrictBool` 拒绝 `"false"` 等非布尔值）；`delete_datasets=True` 时增加 `dataset_in_use` 共享引用保护与 `confirm_delete_datasets` 独立列表确认；删除前先将目标目录原子重命名至同文件系统 `.delete-<plan_id>-<name>` 暂存区，写 `.builder_receipts.json` 提交点前失败可完整回滚恢复，提交点后重放可完成清理。
- **P1.2 Schema 保护与声明同步**：`_validate_schema_definition` 统一校验最终状态中受保护字段（`documents` 正文与 `parent_ref`）不可归档（覆盖 `archive_field` 与 `update_field` 入口）；`preview_patch` / `preview_rollback` 通过 `_sync_schemas` 同步 `app.json` 中的数据集 Schema 并驱动 `page_editor.revision` 更新。
- **P1.3 回退与总览引用一致性**：`preview_rollback` 收紧 `page:<app_id>` 写权限校验，并复用 `_prune_overview` 级联摘除回退后失效的总览 `ViewRef`，同步在 `permissions_required` 中声明 `page:overview:write`。
- **P1.4 看板历史数据与表格冲突处理**：`KanbanBoard` 保留枚举演进前无状态字段的历史记录于「未设置」列并支持流转迁出；`RecordTable` 在 409 CAS 冲突时保留草稿、展示本地与远端字段差异，提供「载入最新值」与「仅覆盖我修改的字段」（使用 `conflict.revision` 提交）闭环。
- **P1.5 回归与浏览器验收**：
  - 新增 `tests/test_p1_recovery.py`（11 passed，覆盖删除布尔校验与确认、3 阶段故障注入恢复与幂等重试、共享数据集保护、Schema 仅演进版本号与受保护字段、回退细粒度权限与总览声明）。
  - 扩展 `examples/p1/verify_browser.py`（1280px 桌面与 390px 窄屏独立实例验收通过，覆盖分页、搜索、筛选、排序、看板拖拽/下拉切换、历史记录迁出「未设置」、双标签页 CAS 冲突两分支、ChartCard 与 Overview ViewRef 实时聚合数值）。
  - 2026-12-15 复验结果：`npm run check:theme && npm run build` 通过，独立构建与 `loomind_bench/webdist` 逐文件一致。非遗留测试集 **149 passed**。R1 与 P1 的 Chromium 脚本在 1280px 和 390px 下均通过。

## 本地复验

在仓库根目录运行，Python 环境需包含项目开发依赖与 Playwright Chromium，前端需已安装锁文件指定的依赖。

```bash
(cd web && npm run check:theme && npm run build)
python -m pytest -q --ignore=tests/test_loomind.py
PYTHONPATH=. python examples/r1/verify_browser.py
PYTHONPATH=. python examples/p1/verify_browser.py
```

浏览器脚本自动创建并清理独立实例。若 Playwright 与后端分属两个环境，用安装了 Playwright 的 Python 启动脚本，并通过 `BENCH_PYTHON` 指定后端解释器。桌面验收使用拖拽，窄屏验收使用状态下拉框。

单独复核删除、回退与字段演进可运行 `python -m pytest -q tests/test_p1_recovery.py tests/test_p1_builder_lifecycle.py`。故障注入覆盖暂存中断、回执写入失败和回执提交后中断，未模拟物理断电。
