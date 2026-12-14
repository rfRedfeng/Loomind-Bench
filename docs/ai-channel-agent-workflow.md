# Agent 最短操作路径

遵循[数据操作 Skill](../skills/loomind-content-ops/SKILL.md)。已知任务直接访问目标，缺少上下文时再取摘要。不要以读取完整工作空间作为前置条件。

1. MCP 使用 loomind_data，HTTP 使用 GET /api/v1/data。发现可见资源后按需 describe，核对允许操作。
2. 修改记录前 read 当前版本。HTTP 写请求使用 POST /api/v1/data/{resource_id}/operations。参数按资源定义提供，重试复用 request_id。冲突重读，完成后按 ID 验证。
3. 展示需求按[页面 Skill](../skills/loomind-page/SKILL.md)判断。数据写入、布局编辑、权限变更与对外发布分别处理。未获授权的影响停在预览，无法访问时报告缺口。
4. 只有受权的用户能够完成要求人类身份的确认。语义命中和工具建议均不等于批准。
