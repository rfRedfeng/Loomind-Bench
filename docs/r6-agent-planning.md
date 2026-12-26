# R6 组件架构、功能要求与开工检查

外部 Agent 直接调用本机 MCP 的 `loomind_workflow` 和 `loomind_work`。面板显示已发布的记录。新会话先调用 `loomind_work(action="plan", project_slug=...)` 获取工作流和功能索引，避免把全部协作记录放进上下文。

## 由 Agent 登记开发计划

调用 `loomind_workflow(action="describe")` 获取当前服务支持的格式与完整 JSON 样例。用 `validate` 检查，再用 `propose` 登记新工作流草案。下面的对象可以作为 `loomind_workflow` 参数。

```json
{
  "action": "propose",
  "project_slug": "ink-frame",
  "workflow_id": "transfer",
  "expected_revision": 0,
  "format": "graph",
  "graph": {
    "title": "双屏投送",
    "tasks": [
      {"id":"A","title":"发送服务","writes":["repo:app/ble"],"outputs":["api"],"acceptance":"断连恢复后只提交一次"},
      {"id":"B","title":"预览","writes":["repo:app/ui"],"outputs":["preview"],"acceptance":"两种比例均显示完整画面"},
      {"id":"C","title":"双屏联调","writes":["device:lab/pair"],"acceptance":"保留同一构建的两张实拍"}
    ],
    "edges": [
      {"from":"A","to":"C","requires":"verified","outputs":["api"]},
      {"from":"B","to":"C","requires":"accepted","outputs":["preview"]}
    ],
    "architecture": {
      "components": [
        {"id":"UI","title":"双屏预览","layer":"交互层","description":"确定构图","tasks":["B","C"]},
        {"id":"BLE","title":"发送服务","layer":"传输层","description":"传输帧并去重","tasks":["A","C"]}
      ],
      "links":[{"from":"UI","to":"BLE","label":"发送图像帧"},{"from":"BLE","to":"UI","label":"回报刷新状态"}],
      "features":[{"id":"display","title":"双屏投送","requirements":[
        {"id":"R1","text":"断连后不重复发送","tasks":["A","C"]},
        {"id":"R2","text":"实际显示与预览一致","tasks":["B","C"]},
        {"id":"R3","text":"支持主动取消","tasks":[]}
      ]}]
    }
  }
}
```

同一任务能支撑多条要求。R3 的空数组标明尚未分配。任务关联数只表示覆盖情况，验收结果要查任务提交。组件关系允许回路，开发依赖必须无环。接口冻结、设计确认等需要阻断开工的要求，应登记成有明确输出和验收条件的前置任务，并添加对应的 `edges`。写在自然语言里的约束不会自动执行。

已有工作流使用 `patch`，携带 `expected_revision`。在 `changes` 中用 `add_task`、`add_edge` 等操作登记任务和前置。架构变更用 `{"op":"set_architecture","architecture":{...}}` 传入该工作流的完整架构。没有这项操作时保留原架构。删除任务前要在同一草案中更新引用。使用 Mermaid 建图的旧项目也可用该操作补录。只有人工确认发布后，新的定义才会参与开工检查。修改正在执行任务的要求会触发复核，旧执行不能直接提交。

## 按需读取与开工

| 要解决的问题 | MCP 参数 |
| --- | --- |
| 项目由哪些组件组成 | `loomind_workflow(action="architecture", project_slug=...)`，按工作流版本分组，可加 `workflow_id` |
| 这个功能有哪些已登记的要求 | `loomind_work(action="plan", project_slug=..., workflow_id="transfer", feature_id="display")` |
| 这个任务的组件、要求和前置是什么 | 同一 `plan` 改传 `task_id="C"` |
| 现在谁在做、还有哪些可以并行 | 同一 `plan` 只传项目与工作流，读取 `tasks`、`parallel_candidates`、`alternatives` |
| 从哪里继续 | `resume_pack` 获取反馈、引用、上次执行和交接，之后用 `changes(cursor)` 取增量 |

`parallel_candidates` 是按声明顺序挑出的一组候选，未追求最大数量。逐项核对依赖、人工决策、输入、活跃租约，再排除候选之间的写写、读写、父子路径冲突及已识别的分支合并风险。只读共享允许并行。范围缺失或需要复核的任务不自动推荐。已持有的资源跨项目检查。两个工作流分别读到的候选组不能直接合并，仍要逐个领取。

1. 为每个 Agent 会话生成独立且稳定的 `instance_id`。携带项目、工作流、任务和实例标识读取 `resume_pack`，核对要求、反馈、交接和复核原因。
2. 用 `preflight` 读取每条 `prerequisites` 的要求、输出和是否满足。只有 `ready` 才申请 `claim`，把计划里的 `revision` 作为 `expected_revision` 传回。服务端在事务内复核。版本变化重新读取，冲突或前置未满足时停止写入。
3. 只有 `claim_granted=true` 才开工。保留 `run_id`、`lease_epoch`。用 `progress(text, next_step)` 登记实际动作，按时 `renew`，失去租约立即停写。用 `message` 协调变更。
4. 用 `submit` 返回真实的 `outputs`、验证依据、风险和未测项。解除占用或超时都不能代替交付。`submitted`、`verified`、`accepted` 分别要求已提交、已验证、人工验收。下游核对交接后用 `acknowledge` 签收。

项目架构与 `plan` 仅覆盖已登记的内容。系统不会扫描仓库来推断完整需求，也无法检查未申报的本地文件改动。
