# 通用工作流渲染开发与验收

本轮交付范围是协作页的工作流和统一输入。沿用 R6 的项目权限、版本、领取租约、审核发布、交接与 SSE。R7 登记快照只用作回归数据，工作流变更和阶段验收仍由原流程处理。

| 顺序 | 实现 | 通过条件 |
| --- | --- | --- |
| 1 数据契约 | 复用 loomind_workflow 的 graph、patch 和 loomind_work 的执行事件，协作读取返回逐边门槛、缺失产出和任务产出 | 与 preflight 一致，即使任务因其他原因先被拦截也能看清上游。普通释放、缺件和退回均不能解锁 |
| 2 依赖聚焦 | 直接前置、选中任务、直接后续分栏，高扇入扇出分页，冲突单列，任务定位、导航和要求交接明细 | 分支不穿卡，能追踪任何一条边，手机竖排。区分正在执行、仅领取、状态未知、待复核 |
| 3 项目全图 | 拓扑分层，紧凑节点，分支汇线，跨层绕行，选中路径与全部连线切换，缩放、拖动、双指、适应及列表和 Mermaid | 23/34 登记快照、48 项并行图、96/284 高密图使用相同逻辑。尺寸变化不重叠，刷新不打断查看 |
| 4 统一输入预演 | 当前项目与最小示例、完整 JSON 和版本增量、动作回报及交接模拟，共用渲染器 | 拒绝循环、重复、缺失引用、过期版本。错误保留前一图。模拟不创建草案、认领或代签 |
| 5 集成验证 | 隔离数据库跑 MCP 登记、领取、回报与交接，构建并做宽窄屏浏览器回归 | 记录测试命令和结果，核对 5173 上的现有工作流，不给真实项目注入样例 |

阶段 1 后可并行设计 2 和 3，阶段 4 复用两种模式，最后执行 5。工程入口是 web/src/r6/WorkflowGraph.tsx，后端入口是 loomind_bench/core/r6_collab.py。无需新增布局字段或项目专属模板。

## 联调入口

打开[协作页工作流](http://localhost:5173/collaboration?project=loomind-bench&wf=bench-r7#workflow)。点任务切换焦点，点「要求与交接」核对验证或验收门槛、产出和缺失项。聚焦每侧最多显示三项，通过前置或后续页码继续。整图显示所有节点，默认只强调选中任务相邻的边及冲突，可切换全部连线。缩得很小时看状态，放大后看 ID 和标题，定位框可以直接找任务。层级反映依赖深度，不代表同层任务一定可并行。

「统一输入」提供当前定义、最小示例、48 项双屏交付、96 项联合策展。应用到预览后再次打开输入，可以新增后续任务、更新动作或模拟交接。预演数据发送到本机服务校验，不入库。返回实际工作流或刷新页面会丢弃预演内容。项目定义自身不包含实时执行记录，预演不会自动沿用真实成果的验证状态。

## 外部 Agent 如何登记和维护

工具 `loomind_workflow` 的输入仍用 schema v1。给出稳定 ID、任务、依赖、所需产出与验收要求，布局由面板计算。下例的项目和工作流标识需替换为目标值。

```json
{
  "action": "preview",
  "project_slug": "demo",
  "workflow_id": "release",
  "graph": {
    "title": "交付",
    "tasks": [
      {"id":"A","title":"编写接口","outputs":["api"],"writes":["repo:demo/api"],"acceptance":"契约测试通过"},
      {"id":"B","title":"联调","writes":["repo:demo/ui"],"acceptance":"页面显示接口结果"}
    ],
    "edges": [{"from":"A","to":"B","requires":"verified","outputs":["api"]}]
  }
}
```

1. `preview` 只读，返回数量、缺失条件与模拟未满足边数。需要逐字段校验时用 `validate`。正式新建用 `propose`、`expected_revision: 0` 和唯一 `request_id`，沿用项目的审核发布流程。
2. 已发布的定义只需提交 `workflow_id`、`expected_revision` 和 `changes` 即可预演。举例，`[{"op":"update_task","id":"B","set":{"acceptance":"手机端与桌面均能显示结果"}}]`。确认后将结构变更交给 `patch`。版本冲突时先重读，不能覆盖他人的新版本。
3. 实际执行用 `loomind_work` 的 `plan → resume_pack → preflight → claim`。只有 `claim_granted=true` 才算领取成功。随后带 `instance_id`、`run_id` 和 `lease_epoch` 报 `progress`、续租或 `submit`。需要计时应启用心跳并报工。面板读取实际回报的动作、活跃时间、冲突和交接状态。后续按 `changes(cursor)` 查增量，有需要才读取单任务详情。
4. `graph.activity` 与预览补丁 `{"op":"activity","task":"A","state":"running","by":"编辑","kind":"human","action":"检查附件","minutes":5}` 只用于预演。实际验证和验收独立，只有已验收不自动等于已验证。模拟同时满足两者需在 accepted 记录显式给出 `verified: true`。预演无权修改真实执行状态。

## 本轮验证

| 场景 | 实测 |
| --- | --- |
| [登记图聚焦](acceptance/workflow-render/focus.png) 与 [整图](acceptance/workflow-render/map.png) | 5173 读取 23 项任务和 34 条边，926 px 画布整图适应为 91%，G1 的 7 个后续任务可逐页追踪 |
| [联合策展聚焦](acceptance/workflow-render/dense-focus.png) 与 [整图](acceptance/workflow-render/dense.png) | 96 个任务、284 条依赖、8 条模拟执行记录。12 个前置分 4 页，模拟一次验证交接后满足数从 1 变为 2 |
| 浏览器回归 | Chromium 在 1440、1024、390、320 px 检查 96 个节点不重叠、不溢出，桌面逐条采样路径不穿卡。另以 48 项、62 条依赖的已发布隔离项目验证缩放、定位、拖动和双指 |
| 双会话 MCP | 通过临时项目验证并行领取、写冲突、前置、交接和回读。测试中有变更响应 1064 B，无变更响应 66 B，按 UTF-8 字节计，非 token 计数 |

复验入口为 [后端和 MCP 测试](../tests/test_workflow_render.py)、[浏览器脚本](../examples/r6/verify_browser.py) 以及 [双会话脚本](../examples/r6/verify_dual_mcp.py)。不以模拟交接或页面验收替代 R7 真实阶段签收。

### 回归边界

- 生产构建、Chromium 浏览器联调与 R6 加本轮工作流测试 30 项通过。Vite 提示主包超过 500 kB，尚未拆包。
- 完整测试集首轮达到 300 秒时限后分段补跑，按收集顺序去重统计 274 项中 254 项通过、7 项缺少可选 sqlite_vec 而跳过、13 项失败。在同一环境导出原提交 `9f7c619` 单独重跑这 13 项，均复现。失败分布为 AI 通道 A、B 各一项，旧版 test_loomind.py 十项，R2 发现权限断言一项。未更换本机 MCP SDK 或修改这些断言。
- 本轮验证的是既有 MCP 登记与新渲染器的集成，未发布真实项目的新修订，未替代 R7 其他阶段验收。
