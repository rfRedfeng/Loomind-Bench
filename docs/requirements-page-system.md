# 页面交付标准

读取[实际接口](page-system.md)和[最小工具链](architecture-2026-12-09/README.md#toolchain)。用户表达想看什么、数据来自哪里和想做什么。组件类型、字段路径、存储键与构建命令由工具处理。

首轮验收用[三项应用任务](architecture-2026-12-09/README.md#acceptance)。选用[完整功能组件](architecture-2026-12-09/README.md#functional)，Agent 只提供业务差异。新页只存一份语义结构，布局优先自然流，精确网格只维护兼容。完成标准包含真实持久化、可执行操作、断开 Agent 后继续使用与增量修改。

## 页面选择

一次性工作使用现有功能，重复查看优先增补已有页。新页默认由标准 React 组件、输入绑定、主题与自动布局组成。定制 TSX 仅处理现有组件不足的局部交互。保留一套 React 运行路径，当前工作树已[移除旧 HTML 渲染](page-system-current.md)。

## 自由度边界

参照[四项复现与页面分类](architecture-2026-12-09/README.md#editing)。总览自由组合，自建页允许清空，插件业务页保护核心任务，授权与确认界面只开放外观偏好。现行保存接口仍可能接受失去功能的布局，修改前后应核对主要任务。

## 完成交付的条件

- **数据归属与状态隔离**：明确数据归属和可写范围。动态页面以实际保存的版本为准，文件初值、演示与历史快照不得冒充实时数据。数据变化保留用户布局；按工作空间与主体隔离状态，选中项按视图保存，草稿按集合、记录和编辑上下文保存在布局树之外，重排或切换断点不丢草稿、不串写。
- **自然流与容器自适应**：新页与新功能组件强制基于自然流、CSS Grid/Subgrid 与 `@container` 容器查询自适应，冻结 `react-grid-layout` 仅作旧页兼容。宽屏与窄屏分别核对网格、分列、滚动和输入焦点；新增实例不覆盖既有位置，移除实例不删除来源且级联清理孤儿绑定。
- **原生表单与可控写入**：所有写入表单使用原生 `<form>` 与 Constraint Validation（`required`、`aria-invalid`、`aria-errormessage`、`autocomplete`、`enterkeyhint`），长文/心得输入优先使用 CSS `field-sizing: content`（带高度上下限及渐进降级）。提交中通过 `aria-busy` 防止重复提交且不丢失焦点；同时编辑、实时刷新和重新打开时核对 `revision`，发生冲突保留草稿。
- **原生叠层与无障碍**：非模态菜单、筛选器和提示优先使用 Popover API（`popover`）与 CSS Anchor Positioning，模态与高风险授权确认统一使用原生 `<dialog>` + `showModal()`，避免手写 `z-index` 竞争与 `window.confirm`。R1 三项验收必须支持纯键盘全流程完成；禁止裸 `outline: none` 破坏 `forced-colors` 焦点环；完整实现 Tablist/Dialog ARIA 语义，移动端软键盘弹出时（`dvh`）提交与取消按钮不得被遮挡。
- **Web 安全与隔离**：服务端启用严格 `Content-Security-Policy`（含 `frame-ancestors 'none'`、`object-src 'none'`，SPA 壳禁止 `'unsafe-inline'` 脚本），Markdown 与富文本渲染禁止 `//` 协议相对链接及未转义 HTML；可执行操作经受权入口提交，展示刷新不能触发写操作；第三方交互扩展需经沙箱隔离。
- **性能与时间格式**：长列表与长文分段使用 `content-visibility: auto` + `contain-intrinsic-size`，禁止在组件边界每次渲染序列化整页 `page.data`；关键交互满足 **INP ≤ 200ms**、**CLS ≤ 0.1**。时间与进度时间戳以 ISO-8601 + 显式时区存储，界面统一使用 `<time dateTime>` 与 `Intl.DateTimeFormat`。
- **主题与跨端一致**：预览说明来源、用途、受影响范围和可恢复方式，普通用户无需写 SQL、JSON 或代码。主题适配深色、浅色与跟随系统（优先采用 `color-scheme` 与渐进 `light-dark()` / `color-mix()`，并通过 `check:theme` 对比度与 `forced-colors` 校验），切换主题不改变业务值。静态导出仍使用 React，浏览器本地布局不承诺多端同步。

以上为验收要求。实际实现与测试范围见[页面接口](page-system.md)和 [R3 验收记录](r3-e1-acceptance.md)。后续设计见[分阶段计划](architecture-2026-12-09/README.md#g)。
