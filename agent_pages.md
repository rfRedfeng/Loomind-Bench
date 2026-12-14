# Agent 页面任务入口

先判断用户要一次结果、持续查看还是可重复操作。一次查询直接回答。持续查看优先复用已有页面。确需新页时，按[页面搭建 Skill](skills/loomind-page/SKILL.md)发现可用能力、对接真实数据并验收。

创建应用时用[高层业务关系](docs/architecture-2026-12-09/README.md#builder)组织需求。先查实例能力，未实现的 Builder 命令不能假定可用。检查实际新增、修改、重新打开和读回。

标准 React 组件和配置为默认路径。只有局部交互无法表达时才使用可信 TSX。当前文件格式、版本字段和命令见[页面接口](docs/page-system.md)。旧整页 JSX 和服务端 HTML 仅用于保留已有访问与迁移。

超出授权的外发、覆盖、执行或发布停在预览。用户只需决定展示用途、数据范围及实际影响。工程扩展参考[开发约束](skills/loomind-dev-spec/SKILL.md)。
