# Loomind-Bench 指南索引

开发优先验证[一句话构建与增量修改](architecture-2026-12-09/README.md#builder)，按[三项真实任务](architecture-2026-12-09/README.md#acceptance)验收。产品定位与目标以[统一架构稿](architecture-2026-12-09/README.md)为准。当前实例可调用能力以实际发现结果和权限为准。

| 任务 | 操作入口 | 核验依据 |
|---|---|---|
| P0 规格与工程核验 | [P0 设计规格](p0-r1-spec.md) | [分步计划](p0-r1-plan.md) · [R1 三项黑盒验收](architecture-2026-12-09/README.md#acceptance) |
| 初次使用或接入 MCP | [安装](../install.md) | [安装 Skill](../skills/loomind-setup/SKILL.md) |
| 维护记录 | [数据操作](../skills/loomind-content-ops/SKILL.md) | [业务范围](requirements-business-system.md) |
| 选择页面或组件 | [页面 Skill](../skills/loomind-page/SKILL.md) | [页面协议](page-system.md) |
| 开发扩展 | [开发 Skill](../skills/loomind-dev-spec/SKILL.md) | [采集协议](../plugins/PROTOCOL.md) |
| 页面运行现状 | [React 运行说明](page-system-current.md) | [交付标准](requirements-page-system.md) |
| 可选语义检索 | [启用与验证](semantic-discovery.md) | [检索与关系边界](architecture-2026-12-09/README.md#e) |
| 接手开发 | [交接](HANDOFF.md) | [迁移验收](architecture-2026-12-09/README.md#g) |

带日期的审计、评审、验收、旧实施计划和历史归档只用于追溯。新页面唯一开发路径为 React，低代码配置、Agent 和手写 TSX 共用同一宿主。
