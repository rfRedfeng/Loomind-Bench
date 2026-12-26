# Loomind-Bench 文档索引

当前候选版为 [R7 · 2.1.0rc1](r7-release.md)，覆盖 MCP 统一登记、增量维护、人与多 Agent 协作及自定义面板双图。

| 要查的内容 | 入口 |
|---|---|
| 当前状态与复验入口 | [开发交接](HANDOFF.md) |
| R8（已上线） | [想法、项目、日程与外部 Agent 封面登记计划](r8-development-plan.md) · [线上复验](acceptance/r8/results.md) · [桌面及手机效果图](assets/r8-studio/README.md) · [离线交互稿](assets/r8-studio/loomind-studio.html) |
| 通用工作流渲染 | [统一输入、MCP 实例与画布验收](workflow-render-plan.md) |
| R7 总体规划 | [分阶段开发与验收计划](r7-development-plan.md) · [交互稿与 9 张效果图](assets/r7-mcp/README.md) · [统一登记与人工代录设计](r6-mcp-registration-design.md) |
| R7 本机登记与实屏 | [任务、并行批次与开工条件](acceptance/r7/registration/README.md) · [分阶段依赖图](acceptance/r7/registration/r7-phases.pdf) |
| ChatGPT 接入（仅评估） | [同一 MCP 服务的 OAuth 2.1 认证适配方案](mcp-oauth-adapter-design.md) |
| R6 实现与验证记录 | [R6 开发计划](r6-development-plan.md) · [组件架构和 Agent 开工](r6-agent-planning.md) · [工作流与 MCP 交换方案](r6-workflow-research.md) · [OPC 界面对照图](assets/r6-opc/README.md) |
| 现行架构与规格 | [统一架构](architecture-2026-12-09/README.md) · [页面接口](page-system.md) · [React 运行方式](page-system-current.md) · [页面交付标准](requirements-page-system.md) · [业务与授权边界](requirements-business-system.md) |
| 可选模块 | [语义检索](semantic-discovery.md) |
| 导出检查保留基线 | [P0/R1 规格](p0-r1-spec.md) · [P0/R1 计划](p0-r1-plan.md) |

## 使用与接入

| 要做的事 | 操作指南 |
|---|---|
| 安装、连接或恢复 | [安装指南](../install.md) · [Agent 安装入口](../agent_install.md) · [安装 Skill](../skills/loomind-setup/SKILL.md) |
| 管理项目和记录 | [数据操作 Skill](../skills/loomind-content-ops/SKILL.md) |
| 创建或调整工作台 | [Agent 页面入口](../agent_pages.md) · [页面 Skill](../skills/loomind-page/SKILL.md) |
| 维护 React 界面 | [开发 Skill](../skills/loomind-dev-spec/SKILL.md) |
| 接入外部数据 | [采集器指南](../plugins/README.md) · [采集协议](../plugins/PROTOCOL.md) |
