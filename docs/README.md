# Loomind-Bench 文档索引

**R4.3 已完成项目发现改进。** 精简入口支持授权规则读回、回写和认领提示。前后数据见 [R4.3 验收](acceptance/r4/r4.3.md)。双项目与整体设计见 [R4.2 验收](acceptance/r4/r4.2.md)和 [R4 开发计划](r4-development-plan.md)。

| 当前任务 | 阅读入口 |
|---|---|
| 理解产品边界与规则 | [统一架构 R4](architecture-2026-12-09/README.md#r4) · [规则建立与信息同步](r4-development-plan.md#rules) |
| 开始开发 | [交接](HANDOFF.md) · [涉及文件](r4-development-plan.md#units) · [分阶段顺序](r4-development-plan.md#delivery) |
| 检查交付结果 | [R4 验收标准](r4-development-plan.md#acceptance) · [R3 现状与系统框图](panel-review-2026-12-23.md) · [R3 验收结果](r3-e1-acceptance.md) |

## 使用与开发

| 要做的事 | 操作指南 | 进一步核对 |
|---|---|---|
| 安装、连接或恢复 | [安装指南](../install.md) | [Agent 安装入口](../agent_install.md) · [安装 Skill](../skills/loomind-setup/SKILL.md) |
| 管理项目和记录 | [数据操作 Skill](../skills/loomind-content-ops/SKILL.md) | [业务与授权边界](requirements-business-system.md) |
| 创建或调整工作台 | [Agent 页面入口](../agent_pages.md) · [页面 Skill](../skills/loomind-page/SKILL.md) | [页面接口](page-system.md) · [交付标准](requirements-page-system.md) |
| 维护 React 界面 | [运行方式](page-system-current.md) | [开发 Skill](../skills/loomind-dev-spec/SKILL.md) |
| 接入外部数据 | [采集器指南](../plugins/README.md) | [采集协议](../plugins/PROTOCOL.md) |
| 开启可选检索 | [语义检索](semantic-discovery.md) | [检索与关系边界](architecture-2026-12-09/README.md#e) |

## 版本记录与验收证据

以下按阶段倒序排列。计划保留当时的目标和任务拆分，工程进度以对应验收记录与版本为准。

| 阶段 | 实施范围 | 证据 |
|---|---|---|
| R3 | [通用提供方与应用交互](r3-development-plan.md) | [A0 基线](r3-a0-baseline.md) · [C1 Git 接入](r3-c1-integration-diff.md) · [D1 总览实例](r3-d1-overview-instances.md) · [E1 验收](r3-e1-acceptance.md) |
| R2 | [跨来源组合与检索](r2-development-plan.md#closeout) | [R2a 宿主实测与匹配审计](audits/2026-12-16-r2a-matching-and-host-record.md) |
| P1 | [文件数据集与通用组件](p1-core-plan.md) | [引擎验收用例](../tests/test_p1_e2e_acceptance.py) |
| P0 / R1 | [初版设计规格](p0-r1-spec.md) | [三项场景与回放步骤](p0-r1-plan.md) |
