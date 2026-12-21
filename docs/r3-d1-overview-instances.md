# R3 D1 · 总览实例与用户控制

2026-12-21。实现总览卡片实例模型、语义操作、迁移与原子提交，复用现有 React 页面宿主与布局校验，不新增坐标画布。

## 模型与存储

- 总览仍由 `instance/pages/overview/` 的 page.json / binding.json / layout.json 和 page_txn 管理。
- page.json 顶层新增 `instances` 列表（`overview_instances.py` 规范化），每个实例含稳定 `id`（同时是组件 ID）、`target_app`、`target_view`、`heading`、`params`（覆盖源视图默认参数）、`width`（`third`=4 列 / `half`=6 列 / `full`=12 列）、`hidden` 与派生 `card_type`/`card_def`。
- 实例物化为受管的 `ViewRef` 组件（props 增加 `managedInstance`、`instanceId`、`width`、`params`），由标准组件清单允许并经宿主 React 渲染。
- 布局不开放坐标输入：桌面端在独立区域 `overview-instances` 内按语义顺序和宽度偏好确定性贪心排布（Metric 高 2、ChartCard 高 4），移动端单列自然高度；旧固定组件与未迁移卡片保留原有区域、顺序和隐藏偏好不动。
- 旧版未托管 `ViewRef` 卡片继续作为兼容引用存在，可逐个或整体经显式 `migrate_legacy` 转为实例，不静默覆盖。

## 操作与接口

- 查询：`GET /api/v1/builder/overview`、`loomind_app(action="discover", view="overview")`、SDK `client.builder.overview()` 返回 `revision`、`instances`、`legacy_cards`、`legacy_components` 与当前主体可见的 `available_cards`。
- 预览：`POST /api/v1/builder/preview`（`mode="overview"`）、`loomind_app(action="preview", mode="overview")`、SDK `builder.preview_overview()`，参数 `expected_revision`、`operations`、可选 `source_patch`（`{app_id, expected_revision, operations}`）。
- 发布：沿用 `POST /api/v1/builder/publish` / `loomind_app(action="publish")`，凭 `plan_id` 与 `request_id` 幂等提交。
- 操作：
  - `add`：`target_app`/`target_view`（或 `target="app.view"`），可选 `instance_id`、`heading`、`params`、`width`、`hidden`、`position`；自动生成 `inst-N`。
  - `update`：改 `heading`/`params`/`width`/`hidden`。
  - `remove`：只移除总览实例及引用，不删源视图或数据。
  - `move` / `reorder`：语义位置 `first`/`last`/`{before|after}` 或完整 `order`。
  - `migrate_legacy`：`component_id` 单块或 `all=true` 全量，保留原 `hidden` 与由布局宽度推导的宽度偏好，预览列出差异，发布后切换。
- 视图参数：`GET /api/v1/builder/view-ref?app_id=...&view_id=...&params=<json>` 与前端 ViewRef 透传实例 `params`；服务端与源视图默认参数合并后按提供方声明校验，不修改源视图。

## 一致性与生命周期

- 预览只计算不落盘；列出 `overview_diff`、复用能力（单位/时间口径/作用范围）、权限与写入摘要。
- 实例变更经 `page_editor.validate_config` 与保护校验后写入计划；发布使用 page_txn 备份与事务标记、配置 revision CAS 和幂等回执。
- `source_patch` 同时修改源应用视图与总览实例时，两处差异同页预览，发布在应用与总览两页锁内原子提交；任一方版本冲突、撤权、契约变化或写入中断整体不生效，可按备份恢复。
- 权限：预览/发布需 `page:overview:write`；每张卡片读取按源视图授权与 `params` 重新校验。来源停用、提供方卸载/注销时保留实例配置与引用，读取显示不可用；恢复授权或重新注册后按原 ID 恢复。撤权立即拒绝读取。
- 并发：另一计划先发布导致 overview revision 变化时，旧计划发布返回 409，不部分提交。
- 模拟卸载测试单列：`test_d1_simulated_uninstall_keeps_placeholder_and_recovers` 验证注销提供方后实例配置保留、读取保留原引用错误、重新注册后恢复。

## 验证

- 后端：`tests/test_r3_d1_overview_instances.py` 5 项通过（添加/更新/排序/宽度/移除、同定义多实例参数隔离、旧组件逐块迁移与隐藏/固定布局保留、源+总览原子提交与冲突、并发 CAS、停用/恢复/撤权、重启持久化、模拟卸载、HTTP/MCP/SDK 接口）。
- 浏览器：`examples/r3/verify_browser.py` 在 1280/390 覆盖托管总览实例的实时参数读取与页面/总览同步。
- 旧页面：既有 R1/P1/R2 浏览器脚本与总览固定组件回归通过。
