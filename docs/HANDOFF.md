# 开发交接

## 当前基线

本地 `main` 的 `0a84dff` 已包含 R3 通用提供方、Git 指标、总览实例和 [E1 验收记录](r3-e1-acceptance.md)。发布与部署需分别核对。接手前先查看当前提交、工作树和目标实例的授权能力。

**当前任务为 [R4.1 单项目人机协作](r4-development-plan.md#delivery)。R4.1-A/B/C 已在当前工作树实现并验收；R4.1-D 的公开 Skills、合成示例、确定性公开 HTTP 双会话回放与真实浏览器闭环已通过，但计划要求的两个真实外部会话（V7）尚未执行，因此不进入 R4.2。** 完整证据、命令与未测项见 [R4.1 验收记录](acceptance/r4/acceptance.md)。先读[架构边界](r4-development-plan.md#architecture)和[最小能力清单](r4-development-plan.md#units)。[面板审查](panel-review-2026-12-23.md)中的三项建议保留为历史候选。

## R4.1-D 交付记录（2026-12-23）

- **基线 / 提交**：同下，基于 `0a84dff` 的未提交工作树；更新 `skills/loomind-page/SKILL.md`（只读卡片 `annotations` 开关、项目规则发现与维护参数、验收项）与 `skills/loomind-content-ops/SKILL.md`（项目发现与建规、`dataset.sync`、`annotations` 读取/写入、会话接续）；新增 `examples/r4/product-workspace/`（`README.md`、`organization.json`、`app-spec.json`、`records.json`）、`examples/r4/r4_workspace.py`、`examples/r4/dual_session.py`、`examples/r4/verify_browser.py`、`examples/r4/dual-session-sample.json`；新增 `docs/acceptance/r4/acceptance.md`、`docs/acceptance/r4/dual_session_report.json` 与 4 张浏览器截图。
- **已通过能力**：
  - 公开 Skill 与示例可从项目入口完成：新会话发现最新规则 → 同步候选记录 → 用户独立标记/备注 → 新会话按项目读回原文与反馈 → 只更新用户确认的条目；示例不保存凭据或实例产物。
  - `examples/r4/dual_session.py`：6 个独立客户端（无共享内存历史）、37 步、34 次公开 HTTP 调用、57182 response bytes（约 14296 est. tokens）、6 次人工变更、2 次 Agent 变更、0 模型调用；覆盖 V1–V5 的缺失/冲突/拒权/只读/跨项目/失效恢复证据；报告脱敏（无 token、无请求体、无受限 canary、不跨会话传内部 ID）。
  - `examples/r4/verify_browser.py`（Playwright/Chromium 真实 HTTP 服务）：1280 与 390 视口均通过；4 张只读卡片、桌面双列/移动单列、无横向溢出；owner 在界面完成标记+备注、仅备注、标记+备注后取消（备注保留），刷新后持久化且点击/保存标注控件不跳转；备注编辑验证 Esc 还原、拦截一次保存返回 503 后错误提示且草稿保留、解除拦截后 Ctrl+Enter 保存成功；只读身份无写按钮、只见自己的反馈、看不到 owner 备注。关键修复：前端 `mutateAnnotation` 与后端标注字段契约对齐（flag/unflag 不再发送非法 `flagged` 字段）；`RecordTable` 卡片根节点增加 `record-collection` 容器查询类，修复 390px 下仍为 2 列的问题；`AnnotationControls` 编辑态不再被服务端乐观回显/失败回滚覆盖草稿，修复保存失败清空输入的问题。
- **测试命令与结果**：
  - `PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python -m pytest -q tests/test_r4_project_organization.py tests/test_r4_annotations.py tests/test_r4_collaboration.py tests/test_builder_minimal.py tests/test_builder_patch_and_d2.py tests/test_dataset_operations.py tests/test_panel_editor.py tests/test_page_system.py tests/test_r3_e1_acceptance.py` → **64 passed**（其中 R4 三个测试文件 **13 passed**）。
  - `cd web && npm run build` → **成功**（清单一致性、TypeScript、Vite；170 modules）。
  - 双会话回放与浏览器脚本命令及输出见 [R4.1 验收记录](acceptance/r4/acceptance.md#验证命令与结果)。
- **未测项 / 范围外**：**V7 真实外部双会话未执行**（没有可用外部模型宿主；脚本回放不能替代，需在宿主中仅凭用户原话、正常项目入口与公开 Skills 完成并补记脱敏轨迹）；多人并发写入、生产部署未验证；R4.2/R4.3 未开始。
- **数据影响与恢复**：回归重建 `loomind_bench/webdist/`；示例与测试使用临时/合成工作区，无真实数据写入。恢复可回退本次工作树改动并重新构建前端。

**下一步**：在真实宿主执行 V7 第 1–3 步（会话一建页并调整、用户独立标注、会话二按公开入口继续并只更新同意条目），把脱敏轨迹、失败/重试、人工介入、调用数与可获得的 Token 数据补进 `docs/acceptance/r4/acceptance.md`。V1–V7 全部签收后再进入 R4.2；不要用 `dual_session.py` 回放代替外部会话，也不要在 V7 完成前开始第二项目。

## R4.1-C 交付记录（2026-12-23）

- **基线 / 提交**：基于 `0a84dff` 的未提交工作树；代码改动 `loomind_bench/core/business_ops/annotations.py`（新）、`db.py`（独立 `annotations` 表与索引）、`resources.py`（`annotations` 资源与 `flag`/`unflag`/`note`/`update`/`read` 契约）、`business_ops/__init__.py`、`common.py`、`operations.py`、`web/data_api.py`、`web/server.py`、`agent/mcp.py`；前端新增 `web/src/hooks/useAnnotations.ts`、`web/src/hooks/useSessionActor.ts`、`web/src/page-system/annotations.ts`、`web/src/components/AnnotationControls.tsx`，修改 `web/src/page-system/standard/RecordTable.tsx`、`actions.ts`、`styles/records.css` 与两份组件清单；用例 `tests/test_r4_annotations.py`（新）。
- **已通过能力**：
  - C1：标注按 `(project_slug, source_resource, record_id, author_id)` 独立持久化；`flag`/`unflag`/`note`/`update` 支持请求幂等、expected_revision 冲突、保留备注的取消标记、来源更新版本差、来源删除/重建失效与来源替换状态；写权限、项目可见性、来源读取权限三者同时校验，撤权立即拒绝；读取只返回有界源摘要、版本差异与失效状态，支持按 `sources` 批量查询与去重。
  - C2：`/api/v1/data/annotations/operations` 与 MCP/operations 语义一致，HTTP 会话主体、CSRF 与写令牌限制生效；集合层 `useAnnotations` 按当前可见来源记录 ID 批量查询并维护按记录状态与操作回调，分页/乱序响应不串记录。
  - C3：`AnnotationControls` 支持当前状态、标记/取消、备注编辑与提交、只读状态；连续点击保护、收起保留草稿、Esc 还原、Ctrl/Cmd+Enter 提交、保存失败保留输入并展示错误；由 RecordTable 集合层传值，只读卡片模式默认显示且可用 `annotations: false` 关闭，操作区不影响 RecordCard 跳转。Esc、失败保留草稿、Ctrl+Enter 与不跳转已在 1280/390 真实浏览器用例中断言。
  - 组合：B2 只读卡片 + C2 批量反馈 + C3 控件 + 双会话回放/浏览器闭环通过。
- **夹具与身份范围**：`tests/r3_fixtures.py` 隔离工作区与合成项目/数据集；人类管理员（`*` 或项目级 grant）、受限 Agent（`project:demo-proj` + 指定 dataset）、只读助手（写请求 403）、仅数据权限 Agent（标注读写 403）、撤权后的同一主体。浏览器只读验证用 `legacy:reader`（首版日常受限 Agent 访问 `/api/v1/pages` 受 403 限制），页面写操作由 owner cookie 会话完成。
- **测试命令与结果**：
  - `PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python -m pytest tests/test_r4_annotations.py -q` → **5 passed**（含 C1/C2 边界与权限）。
  - 组合回归集合见本页 R4.1-D 记录 → **64 passed**（含 R4 全部 13 项）。
  - `cd web && npm run build` → **成功**。
- **未测项 / 范围外**：V7 真实外部会话、R4.2 第二项目隔离/复用、多人并发标注冲突未验证。
- **数据影响与恢复**：DB 新增 `annotations` 表与相关事件/幂等记录，不迁移旧表；旧页面/API 行为保持。回退该表与相关代码并重跑既有回归即可恢复；测试均在 `tmp_path`。

**下一步**：在真实宿主执行 V7 并补记验收记录；通过后再评估进入 R4.2。

## R4.1-B 交付记录（2026-12-23）

- **基线 / 提交**：基于 `0a84dff` 的未提交工作树；代码改动 `loomind_bench/core/builder.py`（RecordTable `display: "cards"`、`card` 映射、`readonly` 与 patch 允许字段）、`datasets.py`（`sync` 与 `match_by` 校验、records-only 及默认 `allowed_operations` 修正）、`operations.py`（sync 执行、冲突与重放事件语义）、`schemas.py`、`agent/mcp.py`、两份组件清单 `page_system/component-manifest.json` / `web/src/page-system/standard.manifest.json`；前端 `web/src/page-system/standard/RecordTable.tsx`、`web/src/page-system/styles/records.css`；用例 `tests/test_r4_collaboration.py`（新）。
- **已通过能力**：
  - B1：`dataset.sync` 按业务键匹配记录——零匹配新建、一匹配按原 ID 更新（仅变更字段）、多匹配返回 `ambiguous` 并保留原数据不写；请求 ID 幂等（重放返回原结果不重复写、同键异参冲突拒绝）；预期版本检查；`allowed_operations` 与 records 形态校验；`operations`、HTTP、MCP 均透传 `match_by`；仅非重放且非 `unchanged` 时发布 `dataset_changed` 事件。
  - B2：RecordTable 支持 `display: "cards"` 与 `card: {title, tags, subtitle, meta, footer, metadata, linkTo, columns}`，只读 `readonly: true` 清空操作区；普通表格编辑行为不变；非法映射/字段/显示模式在预览与发布时拒绝；`preview_patch` 可在表格与卡片间切换并清除旧映射；卡片复用 RecordCard、分页、筛选、内联编辑与删除，窄屏样式适配。
  - 组合：提案 → 确认 → Builder 发布（重试同请求不重复建应用）→ 规则读回 → 业务同步创建候选信息 → 人工更新修正 → 重试不回退 → 按成熟程度筛选读回。项目发现与卡片元数据衔接。
- **夹具与身份范围**：`tests/r3_fixtures.py` 隔离 R3 工作区（`build_r3_workspace_alpha(publish_legacy_r2=False)`）与合成项目/数据集；人类管理员 cookie（含 `*` 或 `project:…` grant）发布与确认，受限 Agent（`project:demo-proj` + `dataset.orders_demo`）执行同步/发现，写 Agent 需 claim；无权与跨项目绑定被拒。鉴权开启验证越权拒绝。前端仅构建与静态声明验证，未做真实浏览器交互。
- **测试命令与结果**：
  - `PYTHONPATH=/home/redfeng/.local/loomind-dev-deps pytest -q tests/test_builder_minimal.py tests/test_builder_patch_and_d2.py tests/test_dataset_operations.py tests/test_r4_project_organization.py tests/test_r4_collaboration.py` → **21 passed**。
  - `cd web && npm run build` → **成功**（清单一致性、TypeScript 与 Vite 构建通过）。
  - 全量测试中 R4.1-B 相关回归通过；全量既有失败项与 A 阶段记录一致，未新增。
- **未测项 / 范围外**：R4.1-C（C1–C3 标注与控件）、R4.1-D（公开 Skill、双会话 V7 及 V1–V7 组合验收）、R4.2/R4.3；真实外部宿主浏览器交互与多人并发未验证。
- **数据影响与恢复**：Dataset `schema.json` 新增可选 `match_by` 与操作 `sync`（默认仅 records 数据集可用，旧 documents/append_log 保持原权限）；页面视图新增可选 `display: "cards"`、`card`、`readonly`，旧表格配置不受影响。无数据库表结构迁移。回退上述工作树改动或移除新增可选字段即可恢复旧行为；测试均使用 `tmp_path` 隔离目录。

**下一步（历史记录）**：B 阶段后已依次完成 R4.1-C 与 R4.1-D 实现；当前仅剩 V7 真实外部双会话待宿主执行，见本页顶部。

## R4.1-A 交付记录（2026-12-23）

- **基线 / 提交**：基于 `0a84dff` 的未提交工作树；代码改动 `loomind_bench/core/project_organization.py`（新）、`business_ops/projects.py`、`builder.py`、`datasets.py`、`operations.py`、`resources.py`、`agent/mcp.py`、`web/builder_api.py`、`sdk.py`；用例 `tests/test_r4_project_organization.py`（新）。
- **已通过能力**：A1 组织规则校验/归属检查/预期版本/请求 ID 幂等/普通更新保留规则且禁止直写 `extra.organization`，读回 `Project.extra.organization`；A2 `builder.discover(view="project", project_slug=…)` 的 MCP / HTTP / SDK 一致性，缺失规则返回 `organization_missing` 与建规入口，无权 403、未知项目 404，按主体 read 授权过滤区域与源操作，撤权即重算隐藏，规则版本冲突或授权变化使已知版本/签名缓存失效，普通项目进展不使规则版本及有效缓存失效，未归属旧资源沿用旧发现行为。App/Dataset 持久化可选 `project_slug` 归属，Builder 拒绝跨项目或未归属绑定。
- **夹具与身份范围**：`tests/r3_fixtures.py` 的隔离 R3 工作区（`build_r3_workspace_alpha(publish_legacy_r2=False)`）+ 合成项目 `demo-proj` / `other-proj` 与 3 个 Dataset；普通人类管理员（cookie，含 `*` 或 `project:demo-proj`）、受限 Agent（仅 `project:demo-proj` + `dataset.orders_demo`，以及无授权资源对照）、无项目 grant 的写 Agent。启用鉴权的隔离实例；验证了撤权与无权拒绝。
- **测试命令与结果**：
  - `PYTHONPATH=/home/redfeng/.local/loomind-dev-deps:. python -m pytest tests/test_r4_project_organization.py -q` → **4 passed**（约 8.7s）。
  - 相关回归集合（Builder/Dataset/P1/P2/R3 E1 + R4，见上列 16 个测试文件）→ **78 passed**。
  - 全量 `tests -q` → **204 passed, 10 failed, 7 skipped**；10 个失败为既有环境/旧断言问题（`test_ai_channel_phase_a.py` 1 个：所装 mcp 不支持 `server/discover`；`test_loomind.py` 9 个：旧 `/usage` HTML / 子进程导入断言），与 R4.1-A 改动无关，未掩盖。
- **已修失败**：规则目标 View 必须与区域 `resource` 一致（`mapping_mismatch`，422）；发现签名不得包含 `project_revision`，否则普通进展会错误失效规则缓存。均已补用例覆盖。
- **未测项 / 范围外**：R4.1-B（B1 业务同步、B2 卡片表达）、R4.1-C（C1–C3 标注与控件）、R4.1-D（公开 Skill、双会话 V7）及 V2–V7 组合验收；R4.2/R4.3。真实外部宿主 UI/浏览器与多租户未验证。
- **数据影响与恢复**：`Project.extra` 新增受管 `organization` 对象（仅规则用途/映射，版本从 1 起）；App `app.json` 与 Dataset `schema.json` 新增可选 `project_slug`（旧数据缺省为未归属，仍可读）。无数据库表结构迁移。恢复可回退上述工作树改动或删除对应 `extra.organization` / 可选字段后重跑既有回归；测试全部使用 `tmp_path` 隔离目录。

**下一步（历史记录）**：A 阶段后已依次完成 B/C/D；当前仅剩 V7 真实外部双会话待宿主执行，见本页顶部。

## 第一轮从哪里开始

1. 准备一个启用鉴权的隔离项目、合成数据、受限 Agent、独立用户身份和一个无权访问的资源。先写 A1 规则维护与 A2 项目发现的独立用例。验证规则版本冲突、普通进展保留规则、错误归属与撤权，再接 MCP。
2. （B 已完成）依次独测 B1 业务键匹配、B2 卡片表达。组合用户提案与确认、Builder 发布、保存规则及读回。发布成功但建规失败时验证可恢复，不重复创建。
3. 分开验证 C1 标注存储与权限、C2 可见页批量读取、C3 标记与备注控件。接入只读卡片后，再做[两个独立外部会话验收](r4-development-plan.md#acceptance)。用户在两次会话之间独立巡查，第二次会话应读到原文和反馈。
4. V1–V7 均有通过证据后再进入 R4.2，用另一种业务结构验证复用与隔离。R4.3 只处理实测问题。架构稿中的远期迁移不阻塞首版。

每次交接记录已通过的能力编号、证据、失败与下一步。计划中的新文件和命令不能作为已交付依据。以下为已有回归入口。

## 按改动范围复验

| 改动范围 | 先读 | 验证入口 |
|---|---|---|
| 页面宿主、布局与配置 | [页面接口](page-system.md) | [编辑器测试](../tests/test_panel_editor.py) · [页面系统测试](../tests/test_page_system.py) |
| 提供方、Git 和权限 | [Git 接入差异](r3-c1-integration-diff.md) | [提供方契约](../tests/test_r3_provider_contract.py) · [Git 采集和读回](../tests/test_r3_c1_git_tracker.py) |
| 总览卡片与引用 | [总览实例协议](r3-d1-overview-instances.md) | [实例测试](../tests/test_r3_d1_overview_instances.py) |
| 跨来源应用 | [R3 复验步骤](r3-development-plan.md) | [E1 确定性用例](../tests/test_r3_e1_acceptance.py) · [离线浏览器验收](../examples/r3/e1_offline_check.py) |

遵循[开发约束](../skills/loomind-dev-spec/SKILL.md)。用隔离夹具测试，检查失败后原页面、数据和授权边界是否保持。交付时记录版本、验证范围、未测项、数据影响与恢复方式。发布前另验干净检出与安装包资源。
