# 工作流渲染器 · MCP 增量实测

2026-12-26 · Loomind-Bench · bench-r7 v1 → v2 · 8130 MCP 与 5173 实屏

在现有工作流追加 E2R 和 E2R → E2，原有 23 项任务、34 条边及架构逐项比对一致。变更后共 24 项任务、35 条依赖。E2R 记录已交付的工作流渲染能力与本次独立复验，未追填历史工时。E2 还负责架构图和双图集成，保留原前置 G1。

[实际交接](http://localhost:5173/collaboration?project=loomind-bench&wf=bench-r7&task=E2#workflow) · [执行与提交](http://localhost:5173/collaboration?project=loomind-bench&wf=bench-r7&task=E2R) · [本地验收包](http://localhost:5173/api/v1/r6/artifacts/art-8f21d26c67/download)

![回读 E2 的逐边门槛](mcp-handoff.png)

## 技术验证与后续依赖

- 构建、30 项相关回归以及双会话测试依据此前的本地记录。全仓 13 个失败可在原提交复现，另有 7 项跳过。此前验证了 48 项 62 边的定位和平移、双指缩放，以及 96 项 284 边、8 条模拟执行记录的交接。
- 本次在 5173 复测 17 项 25 边与 100 项 300 边，检查重叠、路径采样、末项定位、放大与适应。1440、390、320 px 均无横向溢出。另测 101 项及 301 边均被拦截。真实 E2R 报工触发页面刷新，选中项、平移与缩放保持。[报工实屏](mcp-working.png) · [上限实屏](mcp-limit.png)
- E2R 已验证，人工验收 pending。交接 H-008fcd07 已生成，证据下载后逐字节核对一致。E2 只满足 renderer_report，缺少 report_G1。E3 仍需 E1、E2、G4。
- 本轮 submit.unlocked 与 changes.ready 都列出 E2，而 preflight 返回 waiting_dependency。将这两个字段仅当作交接提醒，领取前仍需重查并确认 claim_granted。

## Token 计量方法

对本机 MCP 的 tools/call 记录用 tiktoken 0.14.0、o200k_base 分词。请求计工具名与参数，返回计一份解包后的结构化业务结果。JSON 使用 UTF-8 中文原文、去除多余空格。未叠加文本和结构化两份回包。未计模型推理、聊天上下文、工具定义、宿主包装、浏览器和其他工具，不能等同整轮 AI 账单。

本地脚本将 781,206 字节的 ZIP 转为 Base64 并直接上传。按模型仅接触附件引用计算，统计时用「<本地附件>」作占位；若把长串直接给模型，单次上传的请求就有 712,325 token，比占位多 712,219。

| 阶段 | 调用 | 请求 | 结果 | 合计 |
|---|---:|---:|---:|---:|
| 首次定位与核对前置 | 4 | 125 | 1,077 | 1,202 |
| 变更预演、两项补丁与发布 | 3 | 677 | 377 | 1,054 |
| 接手、预检、领取与首次报工 | 4 | 330 | 1,466 | 1,796 |
| 第二次报工、读单条增量及空轮询 | 3 | 209 | 573 | 782 |
| 关联证据、提交、释放与通知 | 4 | 706 | 855 | 1,561 |
| 下游预检、四条事件、空轮询及交接包 | 5 | 196 | 1,986 | 2,182 |
| 对照与审计用的全局状态、前后整图 | 3 | 69 | 29,262 | 29,331 |
| 把统计写回任务并确认 | 2 | 257 | 205 | 462 |
| 总计 | 28 | 2,569 | 35,801 | 38,370 |

前六组核心操作 8,577 token，连同三次对照审计为 37,908，最后两次写回测量结果和检查增加 462。若同样的请求改为消费 MCP text 字段而非结构化结果，全 28 次约 48,438 token。

## 各次调用

| 调用 | 请求 | 结果 | 合计 |
|---|---:|---:|---:|
| 全局状态 · loomind_status | 11 | 5,919 | 5,930 |
| 项目索引 · loomind_work / plan | 21 | 289 | 310 |
| E2计划 · loomind_work / plan | 34 | 614 | 648 |
| E2预检 · loomind_work / preflight | 35 | 87 | 122 |
| v1整图 · loomind_workflow / get | 29 | 11,531 | 11,560 |
| 增量预演 · loomind_workflow / preview | 280 | 47 | 327 |
| 结构补丁 · loomind_workflow / patch | 311 | 198 | 509 |
| D1占用核对 · loomind_work / preflight | 35 | 87 | 122 |
| 发布定义 · loomind_workflow / approve | 86 | 132 | 218 |
| E2R交接包 · loomind_work / resume_pack | 45 | 429 | 474 |
| E2R预检 · loomind_work / preflight | 45 | 167 | 212 |
| 领取 · loomind_work / claim | 106 | 443 | 549 |
| 首次报工 · loomind_work / progress | 134 | 427 | 561 |
| 第二次报工 · loomind_work / progress | 135 | 430 | 565 |
| 单条增量 · loomind_work / changes | 33 | 117 | 150 |
| 空轮询 · loomind_work / changes | 41 | 26 | 67 |
| 上传引用 · loomind_work / register_artifact | 106 | 216 | 322 |
| 技术提交 · loomind_work / submit | 327 | 112 | 439 |
| 释放 · loomind_work / release | 87 | 470 | 557 |
| E2交接后预检 · loomind_work / preflight | 35 | 110 | 145 |
| E3预检 · loomind_work / preflight | 35 | 153 | 188 |
| 交接说明 · loomind_work / message | 186 | 57 | 243 |
| 四条事件 · loomind_work / changes | 41 | 372 | 413 |
| 空轮询 · loomind_work / changes | 41 | 26 | 67 |
| E2交接包 · loomind_work / resume_pack | 44 | 1,325 | 1,369 |
| v2整图 · loomind_workflow / get | 29 | 11,812 | 11,841 |
| 统计留言 · loomind_work / message | 216 | 56 | 272 |
| 留言增量回读 · loomind_work / changes | 41 | 149 | 190 |

单条增量来自第二次报工回执的 c94，服务返回带权限版本的游标；其后空轮询使用服务返回的游标。本机最近回读到 v1-97d170e1:c100。采用 changes 续读时应按项目和过滤范围保存返回游标，有分页则续读，权限失效后重新发现。
