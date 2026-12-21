# 开发交接

从 [R3 分步开发计划](r3-development-plan.md) 接单。先读[统一架构](architecture-2026-12-09/README.md#r3)和 [R2 收尾记录](r2-development-plan.md#closeout)，核对工作树与部署，遵守认领和释放约定。保留 [P0 基础场景](p0-r1-plan.md)与 [P1 引擎回归](p1-core-plan.md)。

1. 先分派 A0 夹具与成本基线、A1 契约和 B1 字段盘点。A1 先用合成提供方通过授权、读取、撤权与异常隔离，再迁移 Usage。
2. C1 用 Git Tracker 验证第三个来源，不能从最近 12 条提交推算今日总数。D1 负责总览实例，E1 分开记录程序回放、独立客户端与真实外部宿主盲测。
3. 对照[局部变更与成本审计](architecture-2026-12-09/README.md#patch)记录原路径的调用与失败情况。先验证错误批次不改旧页、日常操作零 Agent 调用。
4. 插件商店和 Model 独立化后置。当前工作树已退役旧 HTML，按[React 运行说明](page-system-current.md)维护单一路径，避免重复实现。
5. 按[开发指导](../skills/loomind-dev-spec/SKILL.md)运行专项测试和必要构建。检查干净检出与实际安装包，避免依赖未跟踪资源。

交付说明改动、未测项、失败、数据影响与恢复方式。更新架构稿的实现状态时附代码与测试依据，避免把设计案例写成已可用命令。
