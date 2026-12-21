# Loomind-Bench 指南索引

当前按 [R3 分步计划](r3-development-plan.md) 分工，保留 [R1 三项验收](p0-r1-plan.md)和 [P1 引擎回归](p1-core-plan.md)。产品定位与目标以[统一架构稿](architecture-2026-12-09/README.md)为准。当前实例可调用能力以实际发现结果和权限为准。

| 任务 | 操作入口 | 核验依据 |
|---|---|---|
| R3 接单与验收 | [通用能力接入与应用产品化](r3-development-plan.md) | [开发交接](HANDOFF.md) |
| R3 A0 基线度量 | [A0 基线与成本度量记录](r3-a0-baseline.md) | [复跑脚本](../examples/r3/measure_a0.py) · [双端验证](../examples/r3/verify_browser.py) |
| R3 C1 / D1 / E1 | [Git 接入差异](r3-c1-integration-diff.md) · [总览实例说明](r3-d1-overview-instances.md) · [E1 验收报告](r3-e1-acceptance.md) | [Git 验收](../tests/test_r3_c1_git_tracker.py) · [总览验收](../tests/test_r3_d1_overview_instances.py) · [E1 验收](../tests/test_r3_e1_acceptance.py) |
| R2 复验 | [收尾记录与验收范围](r2-development-plan.md#closeout) | [统一架构 R2](architecture-2026-12-09/README.md#r2) |
| P0 规格与工程核验 | [P0 设计规格](p0-r1-spec.md) | [分步计划](p0-r1-plan.md) · [R1 三项黑盒验收](architecture-2026-12-09/README.md#acceptance) |
| 初次使用或接入 MCP | [安装](../install.md) | [安装 Skill](../skills/loomind-setup/SKILL.md) |
| 维护记录 | [数据操作](../skills/loomind-content-ops/SKILL.md) | [业务范围](requirements-business-system.md) |
| 选择页面或组件 | [页面 Skill](../skills/loomind-page/SKILL.md) | [页面协议](page-system.md) |
| 开发扩展 | [开发 Skill](../skills/loomind-dev-spec/SKILL.md) | [采集协议](../plugins/PROTOCOL.md) |
| 页面运行现状 | [React 运行说明](page-system-current.md) | [交付标准](requirements-page-system.md) |
| 可选语义检索 | [启用与验证](semantic-discovery.md) | [检索与关系边界](architecture-2026-12-09/README.md#e) |
| 接手开发 | [交接](HANDOFF.md) | [迁移验收](architecture-2026-12-09/README.md#g) |

早期带日期的审计、旧实施计划与历史归档已从工作树清理（保留于 Git 历史）。新页面唯一开发路径为 React，低代码配置、Agent 和手写 TSX 共用同一宿主。
