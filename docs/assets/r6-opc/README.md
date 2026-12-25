# R6 · OPC 工作台视觉基准

2026-12-25　|　[开发计划](../../r6-development-plan.md) · [任务图方案](../../r6-workflow-research.md) · [开发交接](../../HANDOFF.md)

六张图来自同一轮交互设计预览，保留原始 PNG。按 1024 CSS 像素宽、两倍像素密度导出。日期、任务、人物、时长、文件和版本均为演示数据。此处用于后续界面对照，实际能力按开发计划独立验收。

| 画面 | 优先检查 | 所属阶段 |
|---|---|---|
| [01 协作](../../acceptance/r6/screenshots/collaboration-1440.png) | 同项目并行、另一项目同时执行、计划依据、计时、冲突与交接 | R6.1–R6.3 |
| [02 想法](../../acceptance/r6/screenshots/ideas-1024.png) | 索引与完整正文、插图、关联依据、转验证任务 | R6.4–R6.5 |
| [03 项目](../../acceptance/r6/screenshots/project-1024.png) | 背景与本周叙述、目标与样机、相关任务与项目来源 | R6.3–R6.5 |
| [04 日程](../../acceptance/r6/screenshots/schedule-1024.png) | 交接时间、人工确认、最终交付和前置风险 | R6.5 |
| [06 冲突详情](../../acceptance/r6/screenshots/conflict-1024.png) | 任务双方留言、相同写入范围、转为只读复核 | R6.2–R6.3 |
| [05 交接之后](../../acceptance/r6/screenshots/collaboration-full-1440.png) | 接口移交、下游接收并开工、复核可开始 | R6.3 |

## 协作路径

先看 01，再展开 06。经本人确认调整 F04，F01 通过验证，F02 领取开工后对应 05。此顺序只是一条成功路径。下游尚未领取时必须显示可领取，不能自动进入 05。截图底部模拟和重置控件不进入正式产品。

![01 多 Agent 并行工作的协作页](../../acceptance/r6/screenshots/collaboration-1440.png)

![06 写入冲突和任务间交流](../../acceptance/r6/screenshots/conflict-1024.png)

![05 发生真实交接后应看到的状态示意](../../acceptance/r6/screenshots/collaboration-full-1440.png)

## 想法、项目和日程

![02 想法与跨项目复用线索](../../acceptance/r6/screenshots/ideas-1024.png)

![03 项目概述、进展、证据和协作](../../acceptance/r6/screenshots/project-1024.png)

![04 日程周视图与下一次交付](../../acceptance/r6/screenshots/schedule-1024.png)
