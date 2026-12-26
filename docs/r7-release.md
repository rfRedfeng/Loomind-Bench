# Loomind-Bench R7 · 2.1.0rc1 二代接手说明

2026-12-26 · 本地候选版。保留原有 Streamable HTTP、静态凭据、项目数据和前端路由。用户要求停止实测，本次只做隔离自动化检查、生产构建与服务存活检查。未代签业务验收。

## 从哪里继续开发

| 功能 | 入口 | 约束 |
| --- | --- | --- |
| 外部 Agent 登记 | `agent/mcp.py` 中的 `loomind_register`、`core/r7_registration.py` | 面板交给 Builder，任务和架构交给 R6，跨存储保存分项回执 |
| 人与 Agent 接续 | `core/r7_work.py`、`core/r6_store.py`、`core/r6_collab.py` | 项目、流程、任务共同定位。区分凭据、会话、执行代次和实际修改人 |
| 增量变更 | `core/r6_workflow.py`、`core/operations.py` | 保留全量定义导入，日常变动只提交局部差异。表格任务引用按绑定解析 |
| 任务操作和架构 | `web/src/r6/TaskActions.tsx`、`ProjectArchitecture.tsx`、`WorkflowGraph.tsx` | 任务详情接手、上报、复核、交接。架构总览按层显示职责，聚焦后查看直接关系 |
| 自定义面板 | `web/src/r6/PanelBindings.tsx`、`web/r6_api.py` | 动态面板在原有内容下方加载绑定。固定版本只读定义，免混实时执行。静态导出不加载动态视图 |

Python 文件相对 `loomind_bench/`。生产包包括编译后的前端。做二代时修改 `web/src`，在 `web` 下执行 `npm ci` 和 `npm run build`。示例工作流默认隐藏，可在独立开发环境设置 `VITE_WORKFLOW_EXAMPLES=true`。

## Agent 的日常路径

1. `loomind_register(action="discover",project_slug=...)` 取得项目目录、已授权绑定与数据版本。可单独使用 `loomind_work(action="directory")`，按 `next_offset` 补读。用 `plan` 指定 workflow_id 加 component_id、feature_id 或 task_id 之一。目录游标对应项目范围，改用任务过滤时需要从该范围重新取游标。
2. `preview` 可传 `app.spec`、`workflow.graph` 或一起登记。已有对象传 id、expected_revision，面板增量传 operations，流程传 changes。绑定示例见下文。图中的模拟动作不能作为真实执行登记。
3. `apply` 传 registration_id 和稳定的 request_id。若预览提供了 request_id，继续沿用。pending 时到协作页处理草案，再以同键 apply。partial 时检查 parts 中失败项，冲突需重新预览。按 registration_id 调 status 可查原回执。成功项不会为了重试而删除重建。
4. 个人项目的管理者可在项目页委托具名写入 Agent 新建工作流或追加独立任务。改动现有要求和依赖仍走草案。授权不授予成果验收权。共享令牌无法区分不同 Agent，需为各 Agent 配置独立凭据。
5. `resume_pack → preflight → claim`。只有 claim_granted 为真才开工。progress 传 compact=true、run_id、lease_epoch、instance_id、request_id，动作不变则 renew。submit 默认归还执行，分批交付可显式指定 release_after=false。handoff_available 表示交接已到，ready 和 unlocked 表示当前可申请，最终以原子领取为准。
6. 已发生的人工修改用 record_change，附带 text、expected_revision、changed_by、impact、request_id。info 只通知，input 或 acceptance 要求复核。Agent 代录标记为转述。复核人读最新 preflight.change_seq，再提交 recheck、text、change_seq、expected_revision，活动任务须带当前执行凭据。未满足前置时先处理输入。
7. changes 只持久化已处理完的整页游标，有 has_more 继续取。传上次 discover 的 panels 可同步绑定面板配置和数据集版本，收到 replace_panels 时整体替换检查点，再按变动来源读取明细。此检查点与工作流事件分开读取。跨来源不保证同一时刻的快照。权限失效时丢弃缓存并重新发现。

### 为已有面板追加双图

替换示例中的项目、面板、版本和工作流标识后传给 loomind_register。已存在同名绑定时不会静默覆盖。

```json
{
  "action":"preview",
  "project_slug":"demo",
  "app":{"id":"logs","expected_revision":"<config_revision>"},
  "workflow":{"id":"delivery","expected_revision":1},
  "bindings":[
    {"id":"system","type":"ProjectArchitecture","workflow_id":"delivery"},
    {"id":"flow","type":"WorkflowGraph","workflow_id":"delivery"},
    {"id":"log-link","view_id":"log-table","task_ref_field":"task_ref","workflow_id":"delivery"}
  ]
}
```

只修改一条要求时，workflow.changes 传入下列数组。无需回传未改动的架构。

```json
[{"op":"update_requirement","feature_id":"display","id":"R2","set":{"text":"断线重试不能重复发送。"}}]
```

## 安装与回退

Python 3.11 以上。新环境可执行以下命令，第三方依赖需另行安装或由 pip 解析。已有实例先停写并完整备份实例目录、数据库及配置，使用原 site.json，勿覆盖现有实例。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ./loomind_bench-2.1.0rc1-py3-none-any.whl
.venv/bin/loomind init --out instance
.venv/bin/loomind serve --config instance/site.json --host 127.0.0.1 --port 8130
```

首次加载新增 r7_registrations、r7_bindings、r7_delegations、r7_reviews 与服务标识。回退时停写，保留新增回执、待复核事项及执行记录，将原程序与升级前同一备份配套恢复。旧程序不了解新复核锁。不要用旧程序对升级后数据库继续写入。

## 本次验证边界

定向隔离回归 60 项通过，另补一项 MCP 精简进展与幂等重放通过。涉及 R5、R6、R7、Builder、数据操作与渲染。前端 manifest、TypeScript 和 Vite 生产构建通过，主 JS 超过 500 kB 提示线。测试环境 MCP SDK 为 1.26.0。本轮未跑全仓、跨版本回退演练、真实外部宿主、多屏人工验收、实际 token 计量或可选向量检索矩阵。OAuth 适配已随 2026-12-26 补丁合入（`oauth.py`，默认 `oauth.enabled=false`；实现与验证见 [OAuth 适配方案](mcp-oauth-adapter-design.md) 与 [HANDOFF](HANDOFF.md)）。参阅 [原验收计划](r7-development-plan.md) 和 [回归用例](../tests/test_r7_release.py) 及[OAuth 回归](../tests/test_oauth_flow.py)。
