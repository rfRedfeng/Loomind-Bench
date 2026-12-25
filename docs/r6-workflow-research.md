# R6 方案调研 · 外部 Agent 怎样一次交付整张任务图

2026-12-25　|　[返回分期计划](r6-development-plan.md)　|　[界面基准](assets/r6-opc/README.md)

**建议支持 Mermaid Flowchart 和结构化 JSON 两个入口，共用一个有版本的任务图。** 你可以把 Markdown 计划里的 Mermaid 图交给 Agent 导入。外部 Agent 已经知道计划依据、修改范围、验收证据时，直接发一份 JSON 即可，面板自动画图。无需让 AI 重复写图和表，也不用先为每个节点调用一次 MCP。

本文是待评审的接口设计。`loomind_workflow`、`loomind_work`、示例 ID、数据和回执都是拟议内容。当前服务尚不能调用这些操作。

## 1. 各种标准能解决哪一层问题

| 方案及官方依据 | 能力 | 对 Loomind 的取舍 |
|---|---|---|
| [Mermaid Flowchart](https://mermaid.js.org/syntax/flowchart.html) 与 [Gantt](https://mermaid.js.org/syntax/gantt.html) | 文本描述节点、有向连线、分组，甘特图可按前置任务安排起点和里程碑 | 优先支持 Flowchart 导入、导出和 Markdown 阅读。日程从任务日期生成。箭头本身没有规定“接口回归通过才放行” |
| [JSON Schema 2020-12](https://json-schema.org/draft/2020-12) 与 [MCP Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) | 工具声明输入及可选输出结构，可返回结构化结果和业务错误 | 首选机器交换格式。字段、枚举、长度由 Schema 校验，跨节点、权限和运行状态由服务端校验。任务字段是 Loomind 自身约定，不能宣传为行业通用工作流标准 |
| [Argo DAG](https://argo-workflows.readthedocs.io/en/latest/walk-through/dag/) 与 [Enhanced Depends](https://argo-workflows.readthedocs.io/en/latest/enhanced-depends-logic/) | DAG 描述并行与依赖，依赖条件能区分成功、失败、略过等结果 | 借鉴明确的完成条件。首期只做全部前置都满足，不引入 Kubernetes、容器执行或表达式语言 |
| [OMG BPMN 2.0.2](https://www.omg.org/spec/BPMN/2.0.2/) 与 [Open Workflow DSL](https://github.com/open-workflow-specification/specification/blob/main/dsl-reference.md#fork) | BPMN 有规范化模型与 XML 交换文件，后者有并行分支与运行控制 | 若今后需要与流程引擎交换网关、循环、补偿，再做适配。当前由外部 Agent 主动执行，首期无需完整编排引擎 |
| [MCP Tasks 扩展](https://modelcontextprotocol.io/extensions/tasks/overview) 与 [Resources](https://modelcontextprotocol.io/specification/2026-07-28/server/resources) | 前者跟踪一次长请求，后者支持客户端按协商能力读取及订阅资源 | 项目任务必须跨会话、跨客户端长期存在。常规工具调用和增量读覆盖主流程。宿主支持时才为耗时导入或变更提示加扩展，调用结束不会自动完成业务任务 |

调研以文档日期可见的官方资料为准，落地前用实际 MCP 宿主做协议协商和回放。规范支持某能力，不代表本机 SDK、部署端或每一个 Agent 宿主已启用。

## 2. 一条指令如何成为工作流

> 我想明天 18 点前拿到双屏演示包。先把蓝牙发送改可靠，再让 Android 接入。裁切预览可以并行，先看看能不能用 CanvasKit 的组件。有人也在修重复发送，别让他们改到一起。

1. 外部 Agent 获取时区、项目规则和已有计划摘要，找到对应指令及版本。发现已有 S07 交付后，核对权限、版本与适用范围。没有证据时只记为候选。
2. Agent 用一次 `tools/call` 提交整图草案。服务端返回可读预览、缺项、预计阻塞、重叠范围、影响中的任务及草案版本。一次调用可提交完整结构，不需要按节点往返。
3. 你看到“F01 与 F03 可并行，F02 依赖 F01，F04 与 F01 有重叠”。已有授权复用时可直接引用 S07，否则停在待核实。你确认的是这一版具体内容，授权外的操作不能随计划发布。
4. 发布后，执行者按任务领取。图上填的推荐执行者不会取得锁。F01 交接口和回归记录，F02 收到可领取提示。只有 Codex 02 真的领取并回报开工后，才显示正在工作。

### 入口 A · 将 Markdown 中的 Mermaid 整图传给 MCP

下图是**计划依赖**。箭头从前置指向下游。F04 与 F01 同写一处由资源声明推导，图中没有伪造依赖。F04 的复测结果是最终交付条件。

```mermaid
flowchart LR
  F01["重构蓝牙发送服务"]
  F02["接入新版发送接口"]
  F03["实现双屏裁切预览"]
  F04["修复重复发送"]
  V01["真机双屏验证"]
  D01["交付演示包"]
  F01 --> F02
  F02 --> V01
  F03 --> V01
  V01 --> D01
  F04 --> D01
```

拟议 MCP 调用示例。这里的 `arguments` 是工具参数，换行在 JSON 字符串里转义。

```json
{
  "name": "loomind_workflow",
  "arguments": {
    "action": "propose",
    "project_slug": "ink-frame",
    "workflow_id": "dual-display",
    "expected_revision": 0,
    "request_id": "draft-mermaid-01",
    "format": "mermaid",
    "source_ref": {"document_id": "plan-030", "version": 3},
    "diagram": "flowchart LR\n  F01[\"重构蓝牙发送服务\"]\n  F02[\"接入新版发送接口\"]\n  F03[\"实现双屏裁切预览\"]\n  F04[\"修复重复发送\"]\n  V01[\"真机双屏验证\"]\n  D01[\"交付演示包\"]\n  F01 --> F02\n  F02 --> V01\n  F03 --> V01\n  V01 --> D01\n  F04 --> D01",
    "task_fields": {
      "F01": {"writes": ["repo:ink-frame/BLE/send.ts"]},
      "F04": {"writes": ["repo:ink-frame/BLE/send.ts"]}
    }
  }
}
```

此例能完整导入图形结构。附加字段很少，故返回 `draft_incomplete` 和逐节点缺项。**不能从标题猜测哪些文件可写、谁能审批、测试是否通过。** 若要一次形成可发布草案，为各 ID 提供入口 B 的完整任务属性，依赖条件用 `edge_fields` 按 `F01>F02` 等已有边补齐。也可只补缺项，无需重发原图。两个入口是替代路径，不先后重复创建同一工作流。

### 入口 B · 机器完整提交，推荐默认使用

以下是同一业务图的完整参数样例。假定引用的项目、计划、指令、组织规则、已核实的 S07 成果都存在，时间为例图所在周，具体期限由明确的指令或已确认计划提供。P08 属于另一项目，协作页汇总时出现，不混入此图。

```json
{
  "name": "loomind_workflow",
  "arguments": {
    "action": "propose",
    "format": "graph",
    "project_slug": "ink-frame",
    "workflow_id": "dual-display",
    "expected_revision": 0,
    "request_id": "draft-graph-01",
    "source_ref": {"document_id": "plan-030", "version": 3},
    "graph": {
      "schema_version": 1,
      "title": "双屏适配与真机交付",
      "timezone": "Asia/Shanghai",
      "tasks": [
        {"id":"F01","title":"重构蓝牙发送服务","writes":["repo:ink-frame/BLE/send.ts"],"due":"2026-12-23T15:00:00+08:00","outputs":["api","retry_report"],"acceptance":"断连重试不重复发送，附接口说明与回归证据"},
        {"id":"F02","title":"接入新版发送接口","writes":["repo:ink-frame/Android/sender/"],"due":"2026-12-23T16:30:00+08:00","outputs":["android_build"],"acceptance":"新版回执验证通过，提交构建和日志"},
        {"id":"F03","title":"实现双屏裁切预览","writes":["repo:ink-frame/editor/preview/"],"inputs":[{"project":"canvas-kit","artifact_id":"S07-crop","version":"1.2","relation_id":"reuse-03"}],"due":"2026-12-23T17:00:00+08:00","outputs":["preview"],"acceptance":"附八张样图的边界对照并由本人确认"},
        {"id":"F04","title":"修复重复发送","source_ref":{"instruction_id":"fix-04","revision":1},"writes":["repo:ink-frame/BLE/send.ts"],"due":"2026-12-23T16:00:00+08:00","outputs":["repro_report"],"acceptance":"用原始样本复现并记录结果，未解决则阻塞交付"},
        {"id":"V01","title":"真机双屏验证","writes":["device:lab/display-pair"],"due":"2026-12-24T15:00:00+08:00","outputs":["photos","device_report"],"acceptance":"两块实屏照片对应同一构建，本人验收"},
        {"id":"D01","title":"交付演示包","writes":["release:ink-frame/demo"],"due":"2026-12-24T18:00:00+08:00","outputs":["demo_bundle"],"acceptance":"交付包、版本和真机证据可打开，由本人签收"}
      ],
      "edges": [
        {"from":"F01","to":"F02","requires":"verified","outputs":["api","retry_report"]},
        {"from":"F02","to":"V01","requires":"verified","outputs":["android_build"]},
        {"from":"F03","to":"V01","requires":"accepted","outputs":["preview"]},
        {"from":"V01","to":"D01","requires":"accepted","outputs":["photos","device_report"]},
        {"from":"F04","to":"D01","requires":"verified","outputs":["repro_report"]}
      ]
    }
  }
}
```

草案校验应报告 6 个任务、5 条硬依赖、1 个外部成果输入和 1 组潜在写冲突。F01、F04 在计划上都没有前置，一旦 F01 先领取，F04 的写入申请必须被拦住。F03 在 S07 已核实且可读时可并行领取。所有下游条件都在边上。

## 3. 数据和运行状态的边界

- `source_ref` 绑定一个可重读的版本。节点默认继承图的依据，可覆盖成临时指令。图绑定项目，任务用 `project_slug / workflow_id / task_id` 定位。标题、执行者、布局可变，ID 保持稳定。
- `writes` 使用登记过的资源命名空间。空数组须显式声明只读及读取范围。缺省范围标为未知，待补或经授权改为项目级独占。期限未知可显式留空，日程显示未排期。
- `requires` 作用于指定版本的产物。`submitted` 只代表已交，`verified` 要求满足已发布的检查规则并附可核对结果，`accepted` 要求有权人验收。发布时明确检查规则和判定主体。人工验收可要求先通过验证。前置全部满足才能领取。跳过、失败、释放、超时、仅有一句“完成”均不默认放行。
- 整图只提交计划。领取、心跳、当前动作、实际成果、验收、收件回执都是单独的事实记录。不能在导入时伪造时间、执行人、签字或状态。
- `inputs` 引用授权可读、已确认的特定版本成果。跨项目联想先以候选展示，进入计划前核实。首期不允许一张图直接给另一个项目派任务。

## 4. 解析、预览和往返一致性

| 输入 | 首版处理 |
|---|---|
| UTF-8 的 `flowchart LR` 或 `flowchart TD`，每行一个 `ID["纯文本标题"]` 或 `ID --> ID`，允许空行、独立节点和多入边 | 解析为节点与有向边，保留原始文本、行号、来源和版本。ID 用字母开头的短标识，限制长度，禁止保留词及路径字符 |
| 串联简写、子图、条件分支、回路、虚线、样式、链接、HTML、指令块、前置配置、重复定义、未声明端点 | 完整列出不支持的行和修复建议。可作为原始文字资料保存，不能悄悄丢边或发布。复杂流程由外部 Agent 转为明确的任务与条件后再审 |
| 缺失范围、前置证据规则、无效日期、冲突源版本、跨项目不可用的输入 | 结构可读时仅保存草案。不可引用对象返回统一错误，避免暴露隐藏对象。反向期限给出预警，禁止自动改期 |
| JSON 与 Mermaid 一起提交 | 仅可选择一个结构来源。附加属性必须对应既有节点或边。拒绝两个拓扑或重复 JSON 键，避免覆盖 |
| 导出与再次导入 | 纯 Mermaid 保证节点 ID、标题和边集合一致。无损交换用版本化 JSON，保留条件、范围、依据和期限。原文与规范化导出分开，运行日志另查 |

[Mermaid 官方解析与安全说明](https://mermaid.js.org/config/usage.html)提供 `parse`、渲染和诊断能力。图语法合法仍可能出现环、同名任务、过期证据或权限缺失。建议后端按小语法白名单逐行解析，独立校验 DAG，前端验收时用固定版本的 Mermaid 做兼容性比对。只渲染从已验证模型重新生成的受限文本。禁止脚本、外链、远程资源与自定义配置，不把用户项目送到在线绘图站。

首屏沿用已定稿的节点和连线。完整图提供缩放、按任务定位、只看上下游、列表替代和 Markdown 导出。若需要拖线编辑，再评估 [React Flow 的防环交互](https://reactflow.dev/examples/interaction/prevent-cycles)。浏览器连线校验只改善体验，服务端仍须重验。当前前端没有声明这两项依赖，本轮未安装。

## 5. 同一份图怎样低成本维护

建议在 `loomind_workflow` 下用 `describe / validate / propose / get / patch / export`，已有项目发现入口给出工具可用性、方言、版本和上限。`validate` 不写数据，`propose` 内部重验且一次保存整张草案。人通过面板查看差异、确认发布或退回。`patch` 用稳定节点 ID 形成新草案。无审批权的执行者不能直接改变生效计划。

下面演示对生效版本 1 只修改 F04。用户从冲突详情选择“改为 F01 完成后复核”，先看差异，再在同一确认动作里生效。外部 Agent 提出相同变更时只生成待审稿。

```json
{
  "name": "loomind_workflow",
  "arguments": {
    "action":"patch",
    "project_slug":"ink-frame",
    "workflow_id":"dual-display",
    "expected_revision":1,
    "request_id":"sequence-04",
    "changes":[
      {"op":"update_task","id":"F04","set":{"title":"复核重复发送","writes":[],"reads":["repo:ink-frame/BLE/send.ts"],"read_only":true,"acceptance":"仅用原样本验证，未通过则报告阻塞"}},
      {"op":"add_edge","from":"F01","to":"F04","requires":"verified","outputs":["retry_report"]}
    ]
  }
}
```

- 返回 `draft_id`、基于的版本、变动 ID、可读差异、阻塞原因和下次读取游标。业务错误用 MCP `isError` 携带短错误码、字段位置和恢复提示。版本冲突返回允许查看的变化，整批不生效。
- 同一主体、操作、请求 ID、相同负载返回同一回执，换内容报冲突。确认时校验草稿版本、计划版本、来源、资源与当前权限。旧确认无法批准已变化的内容。
- 结构版本与进展序号分离。心跳不会使整张图失效。只改布局不算依赖变化。被改动的运行中任务需要暂停或交接，未受影响的领取保留。新增依赖不能追溯性地伪造先前合规。
- 建议先以 100 个节点、300 条边、256 KiB 输入为验证档位。设解析深度、单行和执行时间上限，超出时明确拒绝并返回实测大小，不截断执行。小宿主可分段存草案，最终一次原子校验。上述是待测产品预算。
- 退回与返工挂在同一任务的新尝试上，保留历史，不加回指边。确需条件分支、竞速或循环时另立版本，不把自然语言字符串当作可执行条件。

## 6. 接收方实际读到什么

以下为拟议的精简结果体，省略 MCP 外层。假设 F01 正在工作，工作流仍是版本 1，调用者对所列对象均有读取权。项目规则须指明验证人或可信检查来源。没有规则时，`verified` 需要补充判定方法或改为人工确认。F01 的接口和回归证据应指向同一提交，且断连重复发送用例通过。

| 操作 | 返回结果示意 | 调用者下一步 |
|---|---|---|
| Codex 02 预检 F02 | `{"state":"waiting_dependency","from":"F01","missing":["api","retry_report"],"cursor":"c17"}` | 只关注这两个输入，不领取写锁，不轮询整张图 |
| Codex 03 尝试领取 F04 | `{"state":"conflict","held_by_task":"F01","scope":"repo:ink-frame/BLE/send.ts","claim_granted":false}` | 停止写入，附复现样本，提议改成只读复核 |
| 用户确认 F04 差异 | `{"revision":2,"changed":["F04"],"added_edges":["F01>F04"],"preserved_runs":["F01","F03"]}` | F01 和 F03 原有执行继续，F04 不得拿旧计划领取 |
| F01 提交接口，回归尚未到达 | `{"task":"F01","submitted":["api@3"],"missing":["retry_report"],"unlocked":[]}` | F02 继续等，页面明确显示缺哪一项 |
| Codex 02 从 c17 读取本任务增量 | `{"cursor":"c23","revision":2,"ready":["F02"],"handoff":"H01","inputs":["api@3","retry_report@1"]}` | 回归已验证。读取 H01、核对版本、领取并确认接收。尚未开工时不累计执行时长 |

交接摘要示例为“F01 已把发送结果拆为提交回执和刷新结果。调用层读取 api@3，重试样本见 retry_report@1。尚未验证真机色差。”附原计划版本、产物和对方可见的验证依据。接收方需要变更或澄清时，在 H01 下回应，原始资料不随消息复制。

**验收时刻意打断一次。** 在 F01 提交接口后关闭原 Agent，换会话读取仍缺的回归记录。补交并验证后让下游客户端重放相同游标和签收请求，确认只产生一次签收，旧执行者不能覆盖新结果。
