---
name: loomind-dev-spec
description: 为 Bench 选择最小扩展方式，维护 React、FastAPI、MCP 与采集器共用的能力边界。
---

# Bench 开发约束

先读[当前架构](../../docs/architecture-2026-12-09/README.md)的 B 和 G。B 描述现状，G 是迁移计划。独立工程保留自己的运行方式。Runtime 管加载、授权、展示和调用，公共信息、模型和业务分别由插件提供。现有静态业务登记与语义导入仍在迁移。

## 首轮交付

[Builder](../../docs/architecture-2026-12-09/README.md#builder)将业务声明展开为现有页面、授权操作与自然布局。先实现最小 Core 集合、标准输入与绑定、预览发布及增量修改。只用[三项产品任务](../../docs/architecture-2026-12-09/README.md#acceptance)验证通用性与 Agent 成本。避免为每个业务场景手写 TSX、CRUD 或坐标。插件目录和模型能力后置。

遵守[五条工程原则](../../docs/architecture-2026-12-09/README.md#determinism)。用一份语义布局、功能组件、按契约推导的绑定与局部变更替代重复生成。测试第二条指令失败时第一条也未提交。记录配置字段、调用、token 和任务成功率，禁止用省略真实写入换取低消耗。

## 为缺口选实现

1. 先按[页面指导](../loomind-page/SKILL.md)判断适用性。字段、组件、默认布局足够时只改配置。一次交付验证一个用户任务、一条真实数据链和必要交互。
2. 有来源但缺展示字段时优先增加有界的只读投影。新采集来源按[Collector v1](../../plugins/PROTOCOL.md)接入，先 dry-run，再验证注册、上报、健康及页面读回。注册采集器不会自动生成页面或授予业务权限。
3. 需要专用交互才补可信 React 组件，复用 web/src/page-system/PageHost.tsx、组件清单和主题。所有新页面走 React。现有 dashboard/ 的 Python HTML 仅用于迁移对照。禁止为同一页面维护两个渲染器。
4. 需要确定性业务写入时，检查 loomind_bench/core/resources.py、operations.py 和 business_ops/。沿用 Principal、Schema、授权、CAS、回执与提交后事件。HTTP data_api、agent/mcp.py 和 sdk.py 只适配同一操作。页面配置继续走 PageStore 与页面事务。不要为 Agent 开旁路。
5. 缺少可用插件注册机制时写明最小适配缺口，禁止假设清单能直接安装。不要将模型依赖、供应商凭据或定时 Agent 写入 Runtime。

## 检查与交付

- 旧客户端与新入口对同一身份、同一对象应返回一致授权结果。测拒绝、重试、并发、失效引用与停用。受权展示与真实执行分别判定，Skill 不能充当鉴权。
- 只改声明时运行页面与布局检查。改 TSX 时构建组件并测空值、键盘、窄屏、主题和组件错误隔离。改宿主时在 web 目录执行 npm run check:theme 和 npm run build，核对构建产物。
- 运行相关 tests/ 用例。验证默认配置无需模型。提交前核对差异，排除凭据、真实实例、日志和未经授权的导出。交付注明验证范围、恢复方法和仍在兼容的入口。
