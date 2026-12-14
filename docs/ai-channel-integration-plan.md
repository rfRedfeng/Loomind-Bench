> 历史接口设计，仅用于对照字段和旧实现。现行操作见[记录 Skill](../skills/loomind-content-ops/SKILL.md)，目标与实施顺序见[统一架构稿](architecture-2026-12-09/README.md)。

# AI 通道与现有面板全数据对接实施方案

日期：2026-12-05。状态：全量方案基线；阶段 A 核心入口已通过隔离验收。范围和限制见[设计与现状核对](ai-channel-current-review-2026-12-06.md)和[分阶段实施方案](ai-channel-delivery-plan-2026-12-06.md)。

依据：用户提供的《AI 通道与数据接入架构方案》、[当前链路审计](ai-channel-audit-2026-12-05.md)，以及本轮重新读取的页面定义、组件、业务存储和采集协议。本文覆盖现有六个业务页、项目详情、连接管理、设置/登录、全部自定义页面，以及已经保存但尚未完整展示的数据。

本轮工作区仍有其他修改。特别是用量页已在切换到 Tiles、Progress、Heatmap、StackedBars、DataTable；因此以这些新组件作为对接目标，同时兼容旧指标/趋势路径，不再以“标准组件固定为 12 个”作为约束。旧审计是时间点记录，本文不把其中已变化的页面配置当作当前固定契约。

编写期间面板改动已进入提交 `61141f2`；本文是其后的对接设计。本文内容未表示相关后台资源、权限和生命周期能力已随该面板提交实现。

## 1. 实施结果必须达到什么

1. 项目、想法、决策、日程、行动项、自定义数据、采集快照均有明确事实来源、身份、版本与维护入口。
2. MCP、HTTP、浏览器和 Python SDK 执行相同操作时，使用同一校验、权限、事务和返回规则。
3. 同一事实能被总览、项目详情、日历、动态及 AI 上下文一致读取；更新业务不重写页面配置或 TSX。
4. 覆盖现有页面的每项数据，以及数据库/采集器已有的正文、详情、笔记、模型分布、缓存、来源和异常信息。暂不放入主视图的内容也有明确详情入口，不能丢弃。
5. 保留 SQLite、现有业务表、site_kv、PageHost、binding.json 和布局体系；不另建 AI 数据库，也不将所有业务转换成同一种表。
6. 先修已有链路错误，再接入资源契约与完整维护。新增能力以真实读回和页面验证验收。

### 方案明确选定的实现方式

| 事项 | 采用方式 |
|---|---|
| 内置业务 | 保留现有表，通过业务处理器维护 |
| 自定义业务 | JSON Schema + site_kv，可独立于页面登记 |
| 操作入口 | 一个内部 OperationService；HTTP/MCP/SDK 只是适配器 |
| 业务读取 | 同一只读快照会话，按授权组装原始资源与页面视图 |
| 版本 | 原始记录 revision + 自定义对象 revision + 资源版本向量 + 工作区提交序号 |
| 幂等 | 独立操作去重表，与业务写入同事务提交，不依赖最近 100 条报告 |
| 页面接入 | 兼容现有路径，增加来源和版本元信息；绑定继续只表达 JSON 路径 |
| 上下文 | 同一读取层自动输出 /llms.txt、/llms-full.txt 和原始 JSON |
| SDK | 先扩展现有 Python 包；保留 PageClient 和 collector_sdk 兼容入口 |
| 身份 | 服务端凭证绑定 principal；by 仅作显示标签 |
| 浏览器刷新 | 保留可见页 30 秒轮询、窗口聚焦刷新、写成功后主动刷新；SSE 可复用但非交付前提 |
| 静态版 | 独立的显式授权快照，不依赖在线后端；本地布局继续保留 |

## 2. 总体结构与职责

```mermaid
flowchart TD
  Agent[Agent] --> MCP[MCP 适配器]
  Panel[用户面板] --> HTTP[HTTP 适配器]
  External[外部软件 / 硬件] --> SDK[Python SDK 或 HTTP]
  SDK --> HTTP
  MCP --> Auth[认证身份与资源权限]
  HTTP --> Auth
  Auth --> Ops[OperationService：校验 / 版本 / 幂等 / 事务]
  Ops --> Domain[内置业务处理器]
  Ops --> Custom[自定义 JSON 处理器]
  Ops --> Collector[采集报告处理器]
  Domain --> DB[(现有业务表)]
  Custom --> KV[(site_kv)]
  Collector --> PD[(采集快照 / 运行态 / 报告)]
  DB --> Read[ReadSession：一致读取和授权过滤]
  KV --> Read
  PD --> Read
  Read --> Views[页面视图注册表]
  Views --> Bind[binding.json → TSX / PageHost]
  Read --> Context[AI 上下文 / 原始 JSON]
  Read --> Export[显式范围静态导出]
  Registry[资源定义与操作 Schema] --> Ops
  Registry --> Context
  Registry --> Views
```

这是同一 Python 进程内的职责划分。现有 LoomindDB 方法逐步改为接受事务连接、输入模型和操作上下文，避免 HTTP、MCP 各自复制 SQL，也避免统一服务调用旧方法时嵌套开启独立事务。

### 三种对象不能混淆

| 对象 | 示例 | 允许如何修改 |
|---|---|---|
| 原始记录 | projects.doing、ideas.body、schedule.items | 对应资源已声明的业务操作 |
| 派生视图 | summary.projects、days_left、日历 cells、用量今日/日均 | 重新从原始记录计算，拒绝直接写入 |
| 页面配置/用户偏好 | components、bindings、layout、主题 | 独立配置操作；不能由业务写入隐式修改 |

所有读取和写保护都按注册的资源/视图能力判断，不能再按 page.json 位于包目录还是 instance 目录来决定。

## 3. 现有面板完整对接总表

| 面板/入口 | 必须对接的全部数据 | 唯一事实来源 | 写入后受影响的地方 |
|---|---|---|---|
| 协作总览 `/` | 项目总数、可领取数、有效认领数、开放决策数；焦点、其他项目；可领取/认领详情、近期事件 | projects、claims、decisions、events | 项目详情、项目列表、日历、动态、上下文 |
| 项目页 `/projects` | 主攻/其他项目、状态分组、名称、当前进展、下一步、截止日期、剩余天数、父子关系 | projects；认领/阻塞为关联读取 | 总览、项目详情、日历、上下文 |
| 项目详情 `/projects/:slug` | 项目所有字段；目标/简介/引用/焦点块/模块块/问题/资料/历史进度/扩展字段；行动项、决策、认领、时间线 | projects + actions + decisions + claims + events/采集活动 | 总览、项目列表、日历、动态、上下文 |
| 想法 `/ideas` | 列表、分类、阶段、摘要、完整 Markdown 正文、项目关联、搁置状态、来源、笔记及时间 | ideas、idea_notes、显式关联 | 项目详情关联区、动态、上下文 |
| 日历 `/calendar` | 本月/下月、项目截止日、日程完整标题/时间/备注/状态；当天完整列表及更多月份查询 | projects.deadline、schedule KV | 项目截止修改影响项目/总览；日程修改影响动态/上下文 |
| 动态 `/activity` | 业务事件、Git 提交、采集活动、按日采集报告统计、完整详情和来源 | events、已绑定 Git 快照、plugin_reports | 项目详情时间线、总览 recent、上下文 |
| 用量 `/usage` | 今日/昨日/7 天/累计/日均、对比、进度、26 周热力图、14 天分层柱、来源表；输入/输出/缓存、模型/Agent 模型、数据时间/健康/错误/备注 | 已配置用量采集器的完整快照 + 运行态 | 上下文、连接页、静态快照 |
| 连接 `/connections` | 插件健康、来源健康/归属、心跳、采集时间、快照时间、失败次数、成功率、保留旧快照、报告历史、错误 | plugin_registry/runtime/reports、source_runtime、sources KV | 用量/动态的数据质量标记、上下文 |
| 设置 `/settings` | 浏览器主题、自定义颜色、背景；工作区主题默认值；会话身份/权限/退出；配置公开信息 | localStorage、theme.json、服务器会话和安全公开配置 | 当前浏览器外观/会话；共享主题由配置管理另行维护 |
| 登录 | 当前认证状态、可用权限、登录错误 | 服务端认证；凭证只参与认证 | 所有有权限页面和操作 |
| 自定义 JSON 页面 | 既有 data.json / page:id KV 全部字段、Schema、revision、组件输入 | 对应登记资源及其现有存储键 | 所有引用此资源的页面、上下文、导出 |
| 旧整页自定义页面 | 旧 kv_key 或旧 JSON 的完整业务对象、旧组件所需字段 | 同一登记资源的兼容适配 | 旧整页与新 PageHost 使用同一事实来源 |
| FundBoard 等自定义组件 | 已声明输入，以及实际数据中的 name/weight/pnl 等；不自动虚构持仓 | 明确绑定的自定义资源 | 自定义页/其他引用页、按授权输出的上下文 |

当前 FundBoard 存在组件声明和实现，但本轮读取到的 instance 总览定义没有绑定该组件。实施时先确认实际绑定与数据，不能把“组件存在”视为“持仓业务已接入”。

## 4. 资源定义与页面视图映射

### 4.1 内置资源登记

内置定义由后端代码提供，不为每个页面复制一份业务 Schema。

| resource id | 存储 | 稳定标识 | 声明操作 |
|---|---|---|---|
| projects | projects | slug | read/create/update/progress/detail_update/archive/restore；高权限 purge 独立声明 |
| claims | claims | 项目 slug | read/claim/renew/release；override_release 需管理权限 |
| ideas | ideas | slug，创建后不随标题改变 | read/create/update/archive/restore/delete |
| idea_notes | idea_notes | 既有整数 id | read/create/update/delete，必须校验所属想法 |
| decisions | decisions | id | read/create/update/resolve/reopen/withdraw |
| schedules | site_kv['schedule'] | 每条持久 id | read/create/update/cancel/delete |
| actions | actions | id | read/create/update/complete/reopen/archive |
| events | events | id | read；仅业务处理器生成事件 |
| collectors | plugin_registry/runtime | plugin_id | read/register/update_registration；权限限制注册范围 |
| sources | sources KV + source_runtime | source_id | read/register/update_binding；来源健康只能由报告计算 |
| collector_snapshots | plugin_data | plugin_id | read/report；report 是专用校验操作 |
| collector_reports | plugin_reports | plugin_id + report_id | read；接收报告生成，不允许通用任意改历史 |
| links | 新增最小关联表 | id | read/create/update/delete，受两端资源权限约束 |
| catalogs.project_types | 现有 project_types KV | 既有类型代码 | read；修改属于配置管理权限 |

资源定义包含：`id/description/when/recordSchema/operationSchemas/operations/storageHandler/contextPolicy`，以及只读字段、稳定 ID、是否需要记录或资源 revision。operationSchemas 允许“项目详情修改”“决策确认”等专有参数，通用 CRUD 不能绕开副作用。

项目内嵌 blocks/issues/resources/focus/progress 不为展示强制拆表，但必须有精确维护和读取规则，见第 6 节。未知 KV、未知插件 payload 和 extra 字段保留原值，在清单中标记归属待登记，不自动删除或公开导出。

### 4.2 自定义资源独立登记

新增实例私有目录 `instance/resources/<resource-id>.json`。采用 `custom.<name>` 命名，避免与内置业务及视图名称冲突。资源登记可由本地 CLI 完成，校验后加载；只有管理身份可以通过未来的管理接口登记，普通数据操作不接受任意 storage key 或 Python 处理器名称。

```json
{
  "id": "custom.reading",
  "description": "阅读记录和思考",
  "when": "阅读完成或补充已有记录时",
  "storage": {"kind": "kv", "key": "resource:custom.reading"},
  "initial_data": {"records": []},
  "operations": ["read", "create", "update", "delete", "replace"],
  "collections": {"/records": {"idField": "id"}},
  "schema": {
    "type": "object",
    "required": ["records"],
    "properties": {
      "records": {
        "type": "array",
        "items": {
          "type": "object",
          "required": ["id", "title"],
          "properties": {
            "id": {"type": "string"},
            "title": {"type": "string"},
            "note": {"type": "string"}
          },
          "additionalProperties": false
        }
      }
    },
    "additionalProperties": false
  },
  "context": {"include": true, "mode": "full"}
}
```

既有自定义页面自动适配为 `custom.<page_id>`，存储仍指向 `page:<page_id>`，先不搬数据。新资源可以没有页面，既有资源也可以供多个页面读取。

collections 可选：普通状态对象通过带资源 revision 的浅层 update/replace 维护，不强制套 records；根数组使用空 JSON Pointer 作为集合路径。idField 可以复用已有 slug 等稳定字段，不统一转换 UUID。新资源的 initial_data 必须满足 Schema；首次写入在事务内初始化，未提供初值且无法构造合法根对象时明确返回 resource_uninitialized，要求显式 replace(revision=0)，不能猜一个空对象。

旧 page.json 的 Schema 只有确实描述自定义原始数据时才能复用；内置 overview/usage 等展示 Schema 不能登记成可写业务对象。没有 Schema 的旧资源允许兼容读取；新建结构化写入前需补 Schema 并生成校验报告，不自动编造业务字段约束。

### 4.3 页面视图登记

后端以 `PageViewSpec` 登记视图处理器和依赖。内置 id 永远命中登记处理器，instance 定义覆盖只影响页面配置。

| page id | 原始资源依赖 | 视图是否直接可写 |
|---|---|---|
| overview | projects/claims/decisions/events | 否 |
| projects | projects/claims/decisions | 否 |
| ideas | ideas/idea_notes/links | 否；调用对应业务操作 |
| calendar | schedules/projects | 否 |
| activity | events/collector_snapshots/collector_reports | 否 |
| usage | collector_snapshots/collectors/sources | 否 |
| 自定义单资源页 | 声明的 custom 资源 | 按资源能力执行整体 replace 或记录操作 |
| 自定义多资源页 | 多个授权资源，按命名空间组装 | 根聚合对象不可整体写；操作必须指定目标资源 |

自定义页面可增加可选的页面级来源元数据，例如 `dataSource: {"resource":"custom.reading"}`；多资源形式使用 `dataSource.resources` 的命名空间映射。它只选择已登记资源，不包含表达式、SQL 或存储路径。该字段加入 page_files.RESERVED，避免被旧解析器当成业务内容。

没有 dataSource 的旧页继续走自动资源映射。现有 binding.json 路径保持不变；多资源新页绑定如 `/reading/records`。内置页不得通过覆盖 dataSource 变成任意可写 KV。

## 5. 统一读写协议、身份与可靠性

### 5.1 一致读取

新增 `ReadSession`，显式开启一个 SQLite 只读事务；项目、认领、决策、事件、采集状态及版本都从该连接读取。页面视图与上下文使用相同过滤规则。配置文件用一次已校验的配置快照及配置版本，不在一次响应里反复扫描混合不同版本。

先按 principal 过滤原始资源，再计算统计、关联和可领取列表。无权限记录不能通过数量、标题、错误详情或版本信息旁路泄露。模块开关只是导航/页面开关，独立资源权限另行判断。

有效认领过期、采集离线/过期和日期切换会在没有写入时改变视图：响应包含 `as_of/valid_until`，缓存最晚在下一次认领到期、健康阈值或工作区零点失效。不能只按数据库 revision 永久缓存。

### 5.2 统一请求

```json
{
  "operation": "update",
  "collection": "/records",
  "id": "reading-001",
  "expected_revision": 3,
  "request_id": "desktop-session-0042",
  "data": {"note": "补充思考"}
}
```

约束：

- create 由服务端生成稳定 id，或接收经过唯一性与格式校验的外部 id；不能按标题推断更新对象。
- update 只修改显式提供的顶层字段。嵌套对象/数组字段按整体替换；需要更细操作时用已声明子集合/专用操作，不做不透明深合并。
- 字段未提供保持原值；显式 null 只有 Schema 允许时才能清空；不可写字段和未知字段明确拒绝。
- delete/replace/update 必须提供对应 revision；内置记录使用记录 revision，自定义 KV 集合初期使用资源 revision。
- 自定义 create/append 可不带旧 revision，但服务端必须在同一写事务里读取最新对象、按 id 追加、验证完整结果并提交。保留原有其他记录。
- replace 是明确的整体替换，仅向授权的状态对象/自定义资源开放；内置派生视图、业务表聚合和多资源页面一律拒绝。
- 新写接口要求 create 及有副作用操作携带 request_id；SDK 帮助生成并在同一调用重试中保留。旧适配请求缺少标识时标明未受重复提交保护，不自动重试。

### 5.3 统一返回与错误

```json
{
  "ok": true,
  "resource": "custom.reading",
  "id": "reading-001",
  "revision": 4,
  "resource_revision": 4,
  "workspace_revision": 125,
  "data": {"id": "reading-001", "title": "阅读内容", "note": "补充思考"},
  "effects": [{"resource": "events", "id": "305"}],
  "affected_pages": ["reading"],
  "duplicate": false
}
```

revision 均是已提交后的值；删除返回被删 id 和新资源版本，不返回伪造的存活记录。无实际修改的成功结果带 `changed:false`，不为相同值重复增加业务事件。

| reason | HTTP | 处理 |
|---|---|---|
| unauthenticated | 401 | 认证 |
| forbidden/read_only | 403 | 停止越权或派生视图写入 |
| resource_not_found/record_not_found | 404 | 核对 id |
| revision_conflict | 409 | 返回有权限读取的 current_revision；重新读后判断合并 |
| request_id_conflict/claim_conflict/invalid_transition | 409 | 修正操作，不盲目重试 |
| validation_failed/invalid_operation/invalid_reference | 422 | 字段级 errors |
| context_too_large | 413 | 改用声明的分页/资源读取，不返回伪完整内容 |

HTTP/MCP 使用同一结果体。SDK 抛包含 reason、status、errors、current_revision 的结构化异常；浏览器保留这些字段并显示可理解提示，不能压成 `[object Object]`。

### 5.4 事务、revision 和幂等

新增最小元数据：

| 数据 | 用途 |
|---|---|
| projects/ideas/decisions/actions/claims 的 revision 列 | 稳定记录的原子期望版本检查 |
| site_kv.revision | 自定义对象、schedules、sources、project_types 的资源版本；所有写入口必须递增 |
| plugin_data 的 revision / 对应资源版本 | 标识快照实际变化 |
| resource_revisions(resource_id, revision) | 资源集合发生新增/修改/删除后的版本向量 |
| workspace_state(revision) | 一次提交递增一次，供跨资源快照核对 |
| operation_receipts(principal_id, request_id, request_hash, result_json, committed_at, expires_at) | 独立于报告展示历史的重复提交保护 |
| resource_links | 最小跨资源关联及来源，不建知识图谱 |

一次操作：认证与能力检查 → `BEGIN IMMEDIATE` → 查幂等回执 → 读取/校验期望版本和业务条件 → 改事实与必要事件 → 递增记录/资源/工作区版本 → 存回执 → COMMIT → 发布刷新提示。

相同 principal/request_id + 相同规范化请求返回原提交结果；请求内容或目标不同返回 request_id_conflict。请求哈希包括目标、操作、数据、期望版本，不能只比较 ID。初始去重有效期设为可配置的 30 天并在能力接口公布；展示报告仍可只保留 100 条。超过窗口不承诺报告级幂等，记录稳定外部 id 和业务唯一性继续保护事实。

事件、版本、幂等回执必须和业务事实同事务。进程在提交前失败全部回滚，提交后响应丢失可通过相同 request_id 取回结果。发布 SSE 失败不撤销已提交事实；轮询可以恢复。

### 5.5 身份与权限

认证解析出 `principal_id/kind/permissions/resource_grants`。kind 为 human/agent/collector/service；actor_id 来自 principal，source 由入口赋值为 web/mcp/http/cli。by 仅保存为 actor_label，不用于认领归属和授权。

- read：允许资源的读取；write：对应业务修改；page.configure：组件/绑定/布局；collector.report：指定 plugin/source 的上报；admin：凭证、资源登记、覆盖释放等管理操作。
- 现有 read_token/write_token 保留兼容，明确映射为 legacy-reader/legacy-owner；共享同一 token 就是同一 principal，不声称已区分不同 Agent。新采集器和多 Agent 分配独立凭证。
- auth.enabled=false 明确代表可信本地开放模式，不能对外宣称具备可信多身份隔离；需要隔离时启用认证。
- stdio 使用受信任启动配置绑定 principal。LOOMIND_ACTOR 可作为显示名；任意工具参数不能扩大 profile 权限。
- visibility 的旧 public/internal 标识保留，不直接代替 ACL。静态公开导出另有显式范围。
- Cookie 浏览器统一附 CSRF 头并执行 Origin 检查；Bearer 不依赖 Cookie。全部写路由经过同一 guard。
- session 返回可公开的 principal 和 capabilities，不返回 token。普通浏览器登录使用 HttpOnly Cookie；旧 localStorage token 可兼容迁移，设置页提供替换/清除和退出，不把 token 写入业务资源或上下文。

认领规则：Agent 修改项目进展、详情、状态等协作核心字段时，必须持有有效认领；不允许改别人持有的项目。人类可修改未认领项目；覆盖有效他人认领需要显式 override 操作及对应权限，并生成来源事件。普通 progress 的 release 只能释放本 principal 的认领，删除 by='web' 特例。认领互斥与项目 revision 同时执行，各自解决不同问题。

## 6. 内置业务完整维护规则

### 6.1 项目与项目详情

保留 slug；新增项目可由服务端生成或接受校验后的 slug，创建后稳定。parent 引用必须存在且无环；is_main 为焦点候选/主攻标记，焦点选择规则显式且稳定。旧状态代码 active/wrapping_up/deadline_driven/maintained/paused 保持兼容，不凭空扩展“已完成”语义。

| 字段组 | 原始字段 | 维护/展示要求 |
|---|---|---|
| 基本信息 | name/kind/domain/visibility/path/parent/is_main/agent_claimable/detail_type | 精确 update；路径按授权读取和导出，不能默认公开 |
| 语义信息 | what/goal/brief/note/brief_refs | 全文存储、详情和 AI 可读，简介引用保留来源 |
| 当前工作 | doing/next/deadline/status | progress 或 update；进度事件同事务；deadline 驱动日历 |
| 结构化详情 | focus/blocks | 按块 key set/remove，块内容验证后替换，其他块不变 |
| 问题与资料 | issues/resources | 每条持久 id；按 id create/update/delete，避免按完整对象比较导致重复 |
| 历史与扩展 | progress/extra/updated_at | 既有历史原样保留；新增进度事实以 events 为准，旧 progress 只作为历史来源，不双写一份独立事实 |

通用详情修改不能绕过 doing/next 的内容规则；所有入口复用同一验证。问题/资料里的时间、链接和状态保留原值，不能为展示自动填造。

项目 archive 保留历史、关联与 slug，按规则释放自身认领、停止出现在可领取列表；不能静默级联删除子项目或决策。物理 purge 单独要求管理权限、引用处置参数和已授权意图，不作为普通 delete 的默认行为。

### 6.2 想法、笔记与关联

create 和 update 分开建模。update 按 slug 定位，改标题不改 slug；未传 type/stage/project/summary/body 不改变原值，显式清空按字段可空规则处理。stage_code 为统一枚举，旧中文 stage 读写兼容。

summary 仅在创建且未提供时按确定性规则生成，标记其派生来源；修改正文时是否重算摘要由明确参数控制，不能覆盖用户维护的摘要。补充思考优先添加 note，而不是要求 Agent 重写全部历史正文。

已有 idea_notes.id 保留；笔记可精确增改删，显示正文、日期与来源。shelved 通过 archive/restore 维护。source 记录真实通道/导入器；来源不是权限凭证。

现有单 project_slug 保留作为主关联；跨项目关联使用 links。每条 link 包含 from/to 的 resource/id、relation、note、来源 principal 和 proposed/confirmed 状态。只有明确确认才能写成 confirmed，不将 Agent 推断直接当成用户决策。

### 6.3 决策完整生命周期

状态采用 open/resolved/withdrawn，兼容历史 status/resolution/closed_at。resolve 必须提交 resolution、期望 revision 和已授权的确认依据；open→resolved 与解除该决策的阻塞贡献同事务完成。其他尚未解决的 blocking 决策继续阻塞，不能直接将项目“解锁”而忽略它们。

update 修改问题/选项/证据/影响/阻塞属性；已解决决策不能通过普通 update 偷换结论，需 reopen 后修改或追加明确更正。withdraw 表示不再适用并保留原因，历史不物理擦除。重复 create 通过 request_id 去重。

列表函数明确区分 `status` 与 `project_slug` 命名参数，修复项目详情空决策。总览显示所有开放待决事项及 blocking 标记；实际可领取规则只看 blocking=true 的 open 决策。

### 6.4 日程与行动项

schedule 继续保存在现有 KV，先使用资源级 revision。每条增加持久 id、status=scheduled/cancelled，保留 date/title/time/note。date 使用有效 YYYY-MM-DD，time 使用 HH:MM 或空；timezone 使用工作区时区或明确的记录时区。全天日程不补假时间。

同 date+title 不再是新接口的唯一身份。改名/改期按 id 修改，旧字段不丢；旧工具同键更新只能在唯一匹配时兼容，重复匹配返回 ambiguity。cancel 保留记录及取消来源；物理删除需明确请求并校验 revision。

actions 保留 id/project/title/why/source/status，补 create/update/complete/reopen/archive；项目详情、上下文和事件一致更新。行动项完成不自动等价于项目进度完成，也不擅自改变决策。

### 6.5 采集器与业务同步

保留 register→report 协议和 collector_sdk。先修 site_kv 插入列名错误；注册只允许凭证被授权的 plugin/source，来源归属冲突不能用普通覆盖绕过。

报告外层有 schema_version/report_id/collected_at/data_at/status/source_results；业务 payload 由已登记的 payload schema 校验。已知 usage/git/ideas 使用专用 Schema；未知插件只保存登记的自定义 payload，不自动猜业务含义。

failed 保留上次可用快照，更新失败状态；heartbeat 只更新联通性，不能更新数据新鲜度；partial 要声明覆盖范围。兼容现有“完整可用快照”语义，不能将缺失片段当成隐式删除。旧报告乱序拒绝；相同 ID 换内容报冲突。

kind=ideas 的导入改为调用受控同步处理器：稳定外部 id→idea slug 映射、字段归属和 revision 一致执行。导入器只维护其声明拥有的字段，不覆盖用户修改的 stage/关联/手工正文；冲突形成明确报告。外部原文可放导入来源正文或笔记，再由授权操作决定合并。

seed/本地文件导入同样纳入写入清单：首次空库初始化与已有库更新分开，已有库不能因重跑 seed 无条件覆盖 doing/next。普通导入执行相同校验、版本和来源规则；专门迁移模式只在受控维护窗口使用，并负责同步所有版本元数据。框架自身不能保留一个不递增版本的 set_kv/seed 旁路。

## 7. 各面板字段与交互的具体接线

### 7.1 协作总览

继续提供现有路径，不让现有 binding 全量重写。

| 当前组件 | 路径 | 来源/口径 | 需要补齐 |
|---|---|---|---|
| projects-count | /summary/projects | 授权范围内未归档项目数，包含子项目，延续当前口径 | 响应注明计数范围 |
| available-count | /summary/available | 顶层、可认领、状态允许、有 next、无有效他人认领且无阻塞决策 | 规则和实际 claim 校验完全相同 |
| claimed-count | /summary/claimed | 当前有效认领数 | 过期不计，带 valid_until |
| blocked-count | /summary/blocked | 为兼容当前“待拍板”卡，仍是开放决策数 | 新增 summary.blocking 单独表达真正阻塞数，不混用 |
| focus | /focus | 稳定选出的主攻项目及当前 doing/next/deadline/status | 记录 revision、认领、阻塞、详情链接 |
| decisions | /blocked | 兼容别名，内容为开放决策 | 选项、证据、影响、blocking、resolution、id、revision；按权限显示操作 |
| projects | /projects | 焦点以外的项目列表 | 保留 slug 链接、真实 days_left、doing/next；null 不显示成 null 天 |

新增 available/claimed/recent 明细字段，以便 Agent、详情区或可选组件使用；不为暴露这些数据强制增加卡片或移动用户布局。`blocked` 的旧字段名写入能力说明，canonical 原始资源仍是 decisions。

决策 List 支持字符串/数组配置，并按数组值正确展示多条选项。确认/撤回使用 decisions 操作返回新版本；总览和可领取统计在随后刷新中同时改变。

### 7.2 项目列表和项目详情

列表继续使用 `/main`、`/others`，保留组件 main/all、原路径和状态分组。按状态 code 分组/排序，label 随语言转换，不能在 TSX 内依赖中文枚举才能识别业务状态。

详情继续使用 `/api/v1/projects/{slug}` 兼容外层字段，增加 typed detail_sections，并覆盖下列内容：

| 详情区域 | 内容 | 操作 |
|---|---|---|
| 页头 | name/what/status/deadline/days_left/domain/kind/parent | 打开或编辑授权字段 |
| 协作 | 当前认领人、租期、阻塞项、当前用户可做什么 | claim/renew/release/显式管理员覆盖 |
| 当前进度 | doing/next | progress；成功后才清空表单，失败保留输入 |
| 目标与简介 | goal/brief/note/brief_refs | detail_update 或普通字段 update |
| 焦点与结构块 | focus/blocks 中所有既有块 | 按 kind 渲染；未知 kind 展示受控 JSON/文本详情，不静默丢失 |
| 问题 | issues 的 id/内容/状态/依据/来源 | 按 id 维护 |
| 资料 | resources、brief_refs 的标题/链接/备注 | 按 id 维护，链接校验和权限过滤 |
| 历史进度 | 旧 progress 与新 events | 标记原始来源和日期，避免重复计算 |
| 待决与已决 | 与 project_slug 精确关联的 decisions | 开放问题完整展示；历史结论可展开 |
| 行动项 | title/why/source/status | 完成/重新打开/归档 |
| 最近动态 | 业务事件与关联 Git 提交 | 默认 30 天、展示首段并提供更多，保留事件 id |
| 扩展信息 | extra、暂未识别字段 | 精确 JSON 读取与可展开详情；不擅自覆盖 |

详情沿用现有路由，不要求立刻改造成 PageHost 才能接入。数据层先统一；需要复用展示时使用现有 CustomBlocks/Detail/DataTable，不把业务 SQL 放到 TSX。

### 7.3 想法页

保留 `/ideas` 数组和 MasterDetail 输入。每项必须包含 slug/revision/title/type/stage_code/stage/summary/body/project_slug/shelved/source/created_at/updated_at/notes/links。

左列表提供分类、阶段和归档筛选，右侧完整正文、来源、笔记和项目链接。窄屏改成列表/详情切换，不能因固定宽度遮住正文。当前只有摘要和正文展示的部分扩充为可展开区域，不为了显示关联去复制项目内容。

普通修改按 slug+revision 提交；笔记单独追加；改标题保持 slug；补充内容不重置其他字段。archive 只改变归档状态。页面和 AI 都能读到归档信息，默认视图是否折叠明确声明。

### 7.4 日历

保留 `/months/0`、`/months/1` 供两个 Calendar 组件使用。新增 query 起止月份、完整 events/listing，允许查询本月/下月以外的数据。

每个日历事件至少包含 `id/resource/record_id/date/time/timezone/title/note/status/kind/label`。deadline 事件引用 projects，手工日程引用 schedules，不产生独立“日历事实副本”。修改项目截止日必须写 projects，不能在日历只改一份影子记录。

格子可以只露出简短标题和前几项，但保留 `total_count` 与完整记录入口；点击/键盘操作打开当天全部事件和全文，而不是将先行截断文字当作完整 tooltip。取消日程默认淡化或隐藏，查询参数可包含取消记录。

### 7.5 动态

保留 `/items` 和 date/at/summary/kind/project_name/hash。补 id、source_ref、occurred_at、received_at、actor_id、detail、resource_ref、quality。

- 业务事件：`event:<id>`；只能由已提交业务操作产生。
- Git 提交：稳定 id 由仓库稳定标识 + 完整 hash 构成，不能只靠短 hash；同一快照同时有 projects.commits 与 activities 时按稳定 id 去重。
- 非提交活动：使用生产方稳定 event_id；没有稳定 ID 时明确降级的确定性指纹，并标注去重能力。
- 采集统计：按工作区日期+plugin_id 聚合，单独计 success/partial/failed/heartbeat；heartbeat 不算失败，不挤进普通工作动态。报告清理后显示的统计范围必须说明，不能声称是无限完整历史。

Git 数据源按登记的 collector 绑定选择，保留当前 activity_plugin_id 及旧回退规则的迁移映射；任意新 plugin_id 不会仅凭名字自动进入动态。跨项目错误关联拒绝或报告，不能做模糊子串猜测后静默写入。

动态默认 14 天；按稳定游标分页，显示范围和总量/是否还有更多。内部项目名称、提交正文、路径遵守资源权限和导出规则；源错误详情经敏感字段过滤。

### 7.6 连接管理

后端现有字段作为 canonical，前端改读真实字段；短期可返回带废弃标记的旧别名，但不能维护两个独立状态计算。

| 展示项 | canonical 字段 |
|---|---|
| 采集器状态/颜色 | health，覆盖 ok/partial/failed/stale/offline/empty/unverified |
| 连续失败 | consecutive_failures |
| 最近联通 | last_report_at |
| 最近完整成功 | last_success_at |
| 数据产生时间 | data_at |
| 可用快照收到时间 | snapshot_at |
| 来源绑定 | source_ids |
| 是否保留失败前旧快照 | retained_snapshot |
| 近期成功率/样本数 | recent_success_rate/recent_collection_count，明确仅保留历史窗口 |
| 错误说明 | reason_code/reason_params/error，经敏感字段过滤 |
| 报告历史 | collector_reports 的分页查询 |

增加来源区：source id/name/scope/note/mode/plugin_id/health/health_scope/data_at/count/error。插件健康与来源健康分别展示；不能用插件在线替代某个来源有新数据。

上报和来源绑定的配置操作按权限开放，普通只读用户只能检查状态；不能让界面按钮直接伪造 health='ok'。分钟轮询保留，手动刷新可用。

### 7.7 设置、登录和系统信息

| 数据类别 | 对接方式 | 是否进入 AI 业务上下文 |
|---|---|---|
| 主题/自定义颜色/背景偏好 | 现有 localStorage，初始化叠加工作区 theme.json 默认值 | 否 |
| 工作区默认主题 | 现有 theme.json，只通过配置管理操作修改 | 默认否 |
| 会话身份、可用操作 | /api/v1/session 返回 principal/capabilities | 仅必要操作能力说明 |
| token/凭证 | 登录交换 Cookie；旧本地 token 迁移/清除 | 永不导出 |
| 标题、副标题、语言、时区、模块开关 | 安全公开配置读取，不回传 site.json 原文 | 可包含语言/时区/工作区名称等必要信息 |
| 程序版本/MCP 协议版本/健康 | 现有 healthz 加安全的系统元数据接口 | 按需，不能把运行版本当业务事实 |

登录页使用公开包内样式，不为取主题先读取受保护业务。退出清除会话与旧本地 token，并清理当前浏览器内存中的私密页面缓存。CSRF 和能力检查统一，401/403 分别显示登录失效与无操作权限。

### 7.8 自定义页面、旧整页与 FundBoard

自定义页数据顺序：已登记 KV 值 → 尚未初始化时的已校验 data.json；一旦有持久 KV，不再因页面文件改动自动回退到旧文件。不存在的路径与非法数据显式报错。

单资源旧页面的 `writeData(data)` 继续表示明确 replace，使用最新资源 revision。新增组件动作可调用受控 `operate({resource, operation, ...})`，不能让组件为更新一条记录先读改写全部历史。多资源组件得到明确的资源能力清单，无法用页面根对象 replace。

FundBoard 接入要完成以下工作：

1. 识别实际存储与绑定；已有资源沿用，若用户确实要登记新业务再建立 `custom.holdings`，不创建假持仓。
2. 每条需要稳定 id；name 为标签，pnl 为可正可负的数值，weight 原样保留；若实际有币种/数量/估值日期，纳入真实 Schema，不能凭组件参数推断。
3. 组件仍绑定数组，如 `/holdings` 或 `/records`；总收益由同币种数据计算。多币种分组展示，缺汇率时不直接相加。
4. missing pnl 显示未知，不为了柱宽当成确认的零收益；用于视觉归一的分母最小值不改变事实值。
5. 资源更新同时让组件和授权 AI 读取最新数据；页面与组件构建产物哈希保持不变。

旧 kv_key 自定义整页建立读取别名，保存原字段形状与 source；旧组件脚本只通过受控产物路由加载。旧 HTML 模板字段仍保留供迁移读取，不因为 React 页面不再使用就删除原始数据。

## 8. 用量面板全数据契约

用量同时涉及快照、统计、图表和采集健康，单独固定契约。所有统计先在 `UsageSnapshot` 上计算，再生成 `UsageView`。原始数值和展示文字分别命名，避免同名字段时而是数字、时而是 `$12.30`。

### 8.1 原始快照必须完整保留

| 原始字段 | 语义/类型 | 对接 |
|---|---|---|
| generated/data_at/collected_at | 原生产时间/采集时间，服务端不把无时区字符串猜成可信新鲜时间 | 页头、健康提示、上下文 |
| totals.tokens/input/output/cache/cost | 数值；缺失与零区分，字段可用性明确 | 累计、来源核对、详情 |
| sources[] | key/name/host/tokens/input/output/cache/cost/days/last_day，以及已有扩展字段 | 来源表及详情 |
| days[date].total | 当日总 token；兼容旧的单个数值形式 | 今日、7 天、热力图、趋势 |
| days[date].byd | source key→当日 token | 按来源分层柱、来源今日/7 天 |
| day_cost[date] | 当日金额 | 日统计、热力详情 |
| models[] | name/tokens/cost，现有其他字段保留 | 模型分布与详情 |
| agent_models[] | source key + 各模型 tokens/cost | 来源详情中的模型分布 |
| currency | 明确币种；旧采集器已明确使用 costUSD 的按 USD 兼容标记 | 所有金额格式 |
| pc_status/collection_errors/notes/pc_last_ok | 旧协议/业务诊断 | 来源诊断和说明；health 最终以服务端运行态为准 |

不能因页面暂不展示 models、agent_models、cache、notes 就从原始读取/上下文导出中去掉。旧快照缺少这些字段时标记 unavailable，不补造模型或缓存统计。

### 8.2 现有组件路径及目标类型

| 组件/路径 | 目标数据 | 规则 |
|---|---|---|
| Tiles /tiles | [{id,label,value:number|null,format,delta_ratio,delta_kind,note}] | 五张卡：今日/昨日/7 天/累计/活跃日日均 |
| Progress /progress | {value:number|null,max:100,ratio:number|null,label,comparison,note} | ratio 为真实百分比，可超过 100；视觉宽度截在 0–100，文案不能跟着截断 |
| Heatmap /heat | {range,cells:[{date,tokens:number|null,cost:number|null,level,breakdown,coverage}]} | 26 周窗口，明示缺失/确认零；按日期稳定排列 |
| StackedBars /bars | {range,cols:[{date,label,total:number|null,segments:[{source_id,value:number}]}],legend} | 连续 14 个工作区日期，分层和总数可核对 |
| DataTable /sources | [{id,name,host,today,w7,tokens,input,output,cache,cost,days,last_day,share_ratio,health}] | 数值保持 number/null；TSX 按列 format 和 currency 格式化 |
| 兼容 /totals | 原始数值汇总 | 供旧 Metric 绑定使用 |
| 兼容 /trend | [{label,date,value:number|null,coverage}] | 绝不把 days 对象放入 value |
| 新 /models、/agent_models | 未截断的模型数据/详情分页 | 可用 DataTable/BarChart 或详情区域 |
| 新 /quality、/range、/currency、/notes | 健康、覆盖范围、币种和说明 | 页头状态、详情及上下文 |

当前工作区组件接收 label/right/pct/tone、heat.cells 和 bars.cols 等过渡格式。实施时一次性同步 UsageView Schema、组件输入声明、TSX、page.json 与包内清单；兼容 adapter 可以输出旧显示字段，但数值 canonical 字段不变。不能只改后端或只改 format 配置。

当前 `standard.tsx` 已有 Tiles/Heatmap/StackedBars，后端 standard.manifest.json 仍需同步验证。标准组件 Schema 改为一个随 Python 包分发的权威 JSON 清单；前端注册和后端注册都消费它或其确定性生成产物。构建要求 renderer 与清单 ID 一一对应，Progress 的数字/对象输入和所有新组件 Schema 一并验证。

### 8.3 统计口径

- 时间边界采用 display_time_zone；若采集器的 daily 日期使用其他时区，必须带统计时区或标记差异，不能无采样明细就声称已准确换算到另一日。
- 今日/昨日：对应日期的已确认 total；7 天：今日及前 6 天；累计：采集器声明覆盖范围内 totals，不将它称为无限完整历史。
- 日均：累计 token / 实际有使用的日期数；没有有效数据时为 null，明确确认零使用时为 0。分母保护不写回为 1 个活跃日。
- 今日对昨日：昨日>0 时给 ratio；昨日=0、今日>0 显示“从零新增”，不构造无限百分比；昨日未知则对比未知。
- 进度比较：今日 / 近 7 天平均；平均为零时 ratio=null。真实 ratio=150% 时文案显示 150%，柱宽最多 100%，不能因先截断再判断使超标状态永远触发不了。
- 来源占比：同覆盖范围内来源 token/总 token；零就是 0%，小数按显示精度处理，不强制最少 1%。
- 缓存比例：仅在分母定义一致、缓存计入总量规则明确时计算；不能默认 tokens=input+output+cache，因为不同生产方定义可能不同。Schema 携带计数口径和覆盖信息。
- 分层柱之和不足当日 total 时增加“未分配”项或显示差额；超过则报告不一致，不偷偷缩放成看似一致。
- 缺日期只能在采集器确认该日期已覆盖时补零；来源读取失败/覆盖未知的空日显示缺失，不涂成“零使用”。
- 金额零不等于“未计价”；缺少价格/金额时为 null 并标记 unpriced。多币种不直接加总；按币种分组，汇率必须来自实际数据和明确日期。
- JSON 不接受 NaN/Infinity，空字符串不当成零，负 token 拒绝。视觉颜色、分位数和格式化不得改变原始事实。

### 8.4 数据质量贯穿显示

`quality` 从 collectors/sources 读取 `health/data_at/collected_at/last_report_at/retained_snapshot/errors`。数据读取失败但保留旧快照时继续显示数值，同时显式显示旧数据时间和异常状态；空数据、确认零用量和旧快照是三种不同状态。

连接页、用量页、动态、AI 上下文对同一 source 的健康计算必须一致。服务端统一输出 reason_code，界面按语言渲染，不由各页自行根据有无 payload 猜健康。

## 9. HTTP、MCP 与 SDK 的具体接入

### 9.1 HTTP

保留现有路径，并新增独立业务资源接口。以下路径作为本方案实施契约，不声称当前已经存在。

| 接口 | 用途 |
|---|---|
| GET /api/v1/data | 当前身份可见的资源定义概要和实际操作能力 |
| GET /api/v1/data/{resource}/definition | 原始数据 Schema、操作 Schema、版本要求及 context 规则 |
| GET /api/v1/data/{resource} | 原始资源，过滤/分页/时间范围由资源明确定义 |
| GET /api/v1/data/{resource}/records/{id} | 稳定记录读取；自定义集合通过 collection 参数定位 |
| POST /api/v1/data/{resource}/operations | 已登记的通用或专用业务操作 |
| GET /api/v1/context | 结构化整体上下文/版本/覆盖范围 |
| GET /llms.txt | 默认整体业务认知 |
| GET /llms-full.txt | 当前授权范围内完整已保存内容 |
| GET /api/v1/pages/{page_id} | 现有页面定义+数据+绑定+布局，补能力/来源/版本元数据 |
| PUT /api/v1/pages/{page_id}/data | 兼容自定义单资源 replace；拒绝派生视图 |
| PUT /api/v1/pages/{page_id}/edit | 页面配置事务，与业务操作分开 |

保留 claim/release/progress/ideas/decisions、项目详情、calendar、usage、connections、ingest/register 等路由；全部转成相同服务调用。缺少的 schedules、project detail 写入不另复制一套逻辑，通过资源操作接口即可使用，是否增加易读别名不影响契约。

旧字段 `revision` 与新字段 expected_revision 做显式别名；同时传入且不同返回 422。旧更新请求缺少期望版本返回 revision_required 并给读取入口，不能靠服务端“先读当前版本再无条件提交”伪装成并发保护。读取兼容保持；写语义变化通过能力说明和迁移文档明确通知。

API 的 PagePayload 示例：

```json
{
  "id": "overview",
  "definition": {},
  "bindings": {},
  "layout": {},
  "layout_revision": 8,
  "config_revision": "sha256:example",
  "data": {},
  "revision": 0,
  "data_kind": "derived_view",
  "data_revision": "view:example",
  "resource_versions": {"projects": 12, "claims": 7, "decisions": 9},
  "as_of": "2026-12-05T14:00:00Z",
  "valid_until": "2026-12-05T14:00:30Z",
  "write_via": ["projects.progress", "claims.claim", "decisions.resolve"],
  "capabilities": {"writeData": false, "saveLayout": true}
}
```

这里保留派生页面旧 revision=0 仅为兼容读取，不能作为业务更新版本；业务写入使用原始记录的 revision。自定义单资源页的 revision 仍为可写对象整数版本。capabilities 根据当前身份计算；只读身份 saveLayout=false，浏览器本地偏好不受此限制。

CORS 允许已配置来源使用实际支持的 GET/POST/PUT/PATCH/DELETE/OPTIONS；业务鉴权与 CSRF 仍执行。根 TXT 和未知 API 路由由服务端处理，不能落入 SPA 壳伪装成 200 HTML。

### 9.2 MCP

修复 HTTP 挂载与 MCPAuthASGIApp 包装，验证 /mcp 的初始化、tools/list、tools/call、resources/read；stdio 绑定同一资源与操作服务。不能只测直接 Python 调用。

| 现有工具 | 调整 |
|---|---|
| loomind_status | 统一读取服务；返回原始稳定 id、记录版本、精确协作状态 |
| loomind_claim/release | 可信 principal、统一 TTL 默认/范围、租期版本和所有权规则 |
| loomind_progress | 增加 expected_revision/request_id；严格认领、同事务事件 |
| loomind_idea | 明确 create/update、slug、字段 presence；保留旧参数兼容但禁止猜测性覆盖 |
| loomind_decision | 兼容新建；新增 action/id/revision 或通过通用资源操作执行 resolve 等 |
| loomind_schedule | 支持 id/action/expected_revision；严格时间及取消操作 |
| loomind_project_detail | 子记录稳定 id、按块精确操作、统一校验与版本 |
| loomind_timeline/connections | 使用相同视图/健康与分页语义 |
| loomind_pages/page | 定位为页面开发/精确核对；输出 data_kind、资源依赖、可写入口和完整 bindings |
| loomind_page_write | 只允许单资源自定义 replace；对内置处理器无条件拒绝 |
| loomind_components/page_component/page_layout | 独立配置权限、统一配置锁和期望版本；工具说明来自实际 Schema |

新增一个 `loomind_data(resource, operation, ...)`，用于 describe/read 和已授权通用记录维护。内置资源只能执行注册的操作；不能借通用工具任意更新数据库列。无需给每种自定义业务新增一套工具。

保留 loomind://now、loomind://connections、loomind://llms.txt，增加完整上下文资源或模板。首次业务理解直接读上下文，不要求先 pages→逐页 page。原 `loomind_idea(title,...)` 遇到已存在同名想法时返回 existing_record 和精确读取入口，不能默认为安全更新；调用方再按 slug/revision 明确修改。

### 9.3 Python SDK

在当前包提供 `from loomind_bench.sdk import Client`，不提前发布一个空的 loomind_sdk 包。

```python
client = Client(endpoint="http://localhost:8496", token="...")

definition = client.data.describe("custom.reading")
current = client.data.read("custom.reading")
result = client.data.create(
    "custom.reading", collection="/records",
    data={"title": "阅读内容", "note": "读后思考"},
    request_id="desktop-reading-0042",
)
updated = client.data.update(
    "custom.reading", collection="/records", id=result.id,
    expected_revision=result.revision,
    data={"note": "补充思考"}, request_id="desktop-reading-0043",
)
```

领域便利方法如 client.projects.progress、client.decisions.resolve、client.collectors.report 仅构造相同操作请求。PageClient.read/write/read_layout/save_layout 保留并转调现有兼容路径；collector_sdk 继续可由标准库独立部署，不强制设备安装服务端包。

SDK 处理鉴权、超时、结构化错误和有限退避；写重试只针对同一 request_id 和完全相同请求体。409 不自动换版本覆盖；4xx 校验/权限失败不自动重试。GET 可安全重试，429/5xx 的写重试遵守服务端公布的幂等窗口。HTTP 200 但 ok=false 的旧响应也视为失败。

前端先使用同一 Schema 生成/校验类型和现有 request 包装；不同时强制交付独立 TypeScript SDK。ESP32/其他语言直接用 HTTP 即可。

## 10. AI 整体上下文与全部数据对接

### 10.1 输出范围

| 资源 | 默认 llms.txt | llms-full / 原始 JSON |
|---|---|---|
| 项目 | 全部授权语义字段、状态/版本、详情块、问题/资料/引用；归档标明 | 全部授权已保存字段与历史来源 |
| 想法/笔记 | 完整正文、阶段、摘要、来源、笔记、关联 | 全部授权记录，含归档 |
| 决策 | 开放与已解决结论、选项/证据/影响/阻塞/版本 | 全部状态与完整记录 |
| 行动项 | 开放项与近期完成项，说明时间范围 | 全部已保存项 |
| 日程/项目截止 | 默认过去 30 天至未来 180 天，明确范围，保留完整时间/备注 | 全部已保存日程；截止日来自项目原记录 |
| 动态/Git/报告 | 默认近 14 天、按来源的可计算汇总和精确入口 | 全部仍保存的事件/快照内容；说明报告仅保留的历史窗口 |
| 用量 | 当前健康、覆盖范围、今日/7 天/累计、来源/模型统计与数据时间 | 当前完整保存快照及运行态；不声称有未保存的逐次调用明细 |
| 自定义业务 | 默认完整授权记录；按资源声明处理高量日志/设备采样 | 全部授权持久内容，保留原文和原始 id |
| 来源与关联 | 资源引用、proposed/confirmed、采集归属/异常 | 完整授权关系；不泄露无权读取的另一端 |
| 系统/配置 | 必要维护规则、工作区时区、操作能力 | 仍排除凭证、私有连接参数和未经授权配置 |

这意味着“所有面板数据对接”也覆盖未显示在主卡片上的原始内容，但不把 localStorage 外观偏好、认证凭证或任意服务器文件当作业务上下文输出。

### 10.2 输出格式和容量

每份上下文包含 workspace_revision、resource_versions、as_of、scope、time_ranges、included_count/omitted_count、truncated、详细数据入口。实体保留 stable id 与 revision；时间和金额保留可核对原值，展示 label 不替换状态代码。

默认文档优先完整语义数据；超过配置预算时按明示的资源/时间范围截取，并列出具体省略记录数量与读取入口，不静默截到 80 条、不改成纯目录。完整端点不自动用摘要替代正文：超过服务端响应上限返回 413 和可分页读取方法。分页游标绑定身份、授权过滤、快照序号与查询；原始数据版本已改变时返回 snapshot_expired，要求重新开始，不能拼接不同版本伪装成一个完整快照。

JSON 和文本从同一 ContextSnapshot 生成，不能各自查询拼出不同的事实。默认文档和 full 在小工作区可以内容相同。当前业务数据含用户文本；可信维护规则与记录正文分开标记，正文不能提升 Agent 权限。

字段按资源 Schema 明确公开/受限/敏感属性，日志和插件错误同样过滤；未知 payload 在未声明输出策略前只提供已授权的安全元信息及精确读取能力，不递归把未知字段自动塞进 TXT。不得将 auth/site.json 原文、环境变量、SSH 参数或 API key 进入上下文。

### 10.3 Agent 维护规范

业务 Skill 更新为：直接加载上下文 → 识别已有资源和记录 → 对待改记录精确读取最新版本 → 选择 create/update/note/link/archive 或不记录 → 调用 MCP → 检查真实结果/影响资源 → 更新认知。

明确普通进度、用户已确认决策、未确认想法、外部采集事实和 Agent 提炼的区别。冲突先重读，重复请求复用同一标识；失败不伪造完成，不盲目全量覆盖。页面开发 Skill 单独讲组件/绑定/布局，具体参数从真实资源 Schema 获取。

## 11. 页面刷新、组件 Schema 与配置事务

### 11.1 页面刷新和业务交互

写入响应返回 affected_pages/resource_versions。当前页立即读回；其它页在打开、聚焦或既有 30 秒轮询时读取新版本。项目详情也执行可见页刷新，不能只有六个 PageHost 页面轮询。

表单保留开始编辑时的 expected_revision；后台刷新不能把版本偷偷换成新值再提交旧表单。出现 409 时显示他人修改并保留当前草稿，用户/Agent 按事实判断如何合并。只有提交成功才清空进展输入。

组件可以获得局部只读数据和操作能力，但不能把绑定到某数组的局部数据误当成整页 replace 内容。统一组件 props 增加有目标资源的 operate；现有 writeData 只用于声明了单资源 replace 的页面。

### 11.2 Schema 和字段类型

资源原始 Schema、页面视图 Schema、组件输入 Schema 分开，形成三个可执行验证点。页面必须知道自己是 raw resource 还是 derived view，view schema 不能当 writable schema。

标准组件的权威 Schema 放入 Python package-data 可包含的位置，前后端消费同一清单；构建校验所有 renderer/ID/输入/schema 一致。自定义组件仍以 component.json 声明输入，但要验证与资源绑定结果兼容。格式化在 TSX，兼容显示字段使用明确后缀如 value_text，避免破坏数值语义。

具体位置采用 `loomind_bench/page_system/component-manifest.json`，并纳入 package-data。前端构建生成当前 standard.manifest.json 兼容副本或直接导入权威文件；standard.tsx 只关联 renderer，输入 Schema 不再手写第二份。内置资源 Schema 由 Pydantic/资源定义生成 JSON Schema，TypeScript 类型及运行时校验使用相同版本的导出物。

主题、金额格式、日期 label、百分比都依据已声明 locale/timezone/currency。业务计算不依赖中文 label。未知值、空集合、真实零和加载失败保持不同的展示状态。

### 11.3 配置事务

组件增删改、绑定、整体编辑、独立布局保存和恢复统一使用页面 `.lock`，不再分别使用 `.layout.lock` 绕开彼此。读配置也在锁内取得三份一致快照，避免看见中间状态。

采用 resolved page.json + binding.json + layout.json 的规范化内容哈希作为 config_revision，避免为了只调布局就复制 page.json。整体 `/edit` 和 MCP 组件操作必须带 expected_config_revision；锁内比较后再提交。布局自身仍递增 layout_revision；同一旧草稿二次提交必须 409。

revision/basedOn/config 元数据和 desktop/mobile 断点分别校验，只遍历真正断点。保留已有备份、补偿事务与启动恢复。数据维护不触及三份配置；首次登记来源或升级显示契约是明确的一次性配置迁移，不混入每次业务写入。

## 12. 静态模式和导出范围

静态构建从同一 ReadSession/资源读取层取当前已提交值，不能默认导出旧 data.json；纯文件工作区则使用同 Schema 校验后的文件值，不隐式初始化数据库。

导出必须显式选择页面与数据范围，并生成不含凭证的 export-manifest：页面、资源/记录过滤、字段策略、as_of、资源版本和文件清单。公开导出默认排除 internal/private 数据、路径及敏感来源信息；需要纳入时由用户明确选择相应导出策略。页面选择不能被当成字段授权的替代品。

前端识别 data-loomind-mode=static，读取 workspace/pages.json、页面快照、theme 和静态上下文；不请求 /api、/session、/mcp。子目录托管下 assets、组件和导航使用同一 base。

项目详情需要额外生成所选项目的详情快照和路由映射；不能让列表链接指向一个必定需要在线后端的页面。未导出的关联目标显示不可用说明，不泄露目标内容。设置页只提供本地外观/布局，动态登录、业务写入和管理按钮不出现在静态模式。

保留静态布局在浏览器本地保存/导入预览/导出；静态业务维护通过有写权限的本地 CLI→校验→重建→发布。上下文 TXT 只从同一选定范围生成，完整含义是“此导出范围内完整”，不把私有全库文档随公开页面打包。

动态资源路由只发布明确允许的 component.json/index.js 和旧整页编译 JS，并执行匹配的读取权限；data.json、page.json、备份和源码目录不整体挂载。确需读取业务 JSON 时走鉴权后的资源接口。

## 13. 旧数据迁移、兼容和恢复

### 13.1 迁移前形成完整清单

增加只读检查命令，输出受保护的 migration-report，至少逐项枚举：

- 实际数据库版本、所有业务表、KV key 和插件快照类型；每个字段已有记录数/空值/非法结构，不把报告默认作为公开产物。
- 包内与 instance 合并后的所有页面、独立 binding 覆盖、布局、旧 kv_key、自定义组件及其输入。
- 每个页面→原始资源→存储键/处理器→组件绑定的映射，标记无来源组件和未被任何页面使用的已存业务资源。
- 数据已存在但没有资源定义、资源已登记但没有页面、页面存在但数据缺失三种情况，分别报告；不能把三者都当成空页面删除。
- 内置页名下无效 `page:overview` 等 KV、重复日期标题、缺 ID 的数组条目、未知枚举、失效引用、未知块 kind、缺少时区和数值类型错误。
- 当前业务表内容与当前面板快照的可重复核对摘要，以及三份配置和组件产物哈希。

正式迁移前使用 SQLite backup 能力形成一致备份，并备份实例配置/页面/组件文件。不能仅复制正在写入的 .db 而遗漏 WAL。迁移执行进入维护窗口或暂停旧写入口；数据与文件迁移具有版本标记和重入检查。

### 13.2 数据迁移规则

| 旧数据 | 迁移方式 | 保留要求 |
|---|---|---|
| projects/ideas/decisions/actions/claims | 加 revision 等兼容列，原主键不变；建资源/工作区初始版本 | 原文、时间、JSON 扩展、关联不重写 |
| site_kv 自定义数据 | 自动登记 custom.<page_id>，继续指向旧 page:<id> | 不先搬库、不清空、不回退到文件旧值 |
| 旧 kv_key 整页 | 为实际键建立资源别名和旧页读取适配 | 页面字段形状不变 |
| schedule.items | 每条持久化一次生成的 id；使用资源 revision | 同日期标题重复项也保留，未经用户决定不自动合并 |
| 项目 issues/resources | 每个条目一次生成 id 并持久化，旧字段保留 | 不按数组下标作为长期 ID |
| idea_notes | 保留既有整数 id，补版本/来源元信息 | 不将 notes 合成摘要后丢原文 |
| 旧来源和快照 | 保留 plugin_id/source_id/原 payload 和映射 | 导入数据标 unverified，不改造成“刚采集成功” |
| 内置视图无效 KV | 隔离保留并写清单，退出正式读链路 | 不把派生数字提升为真实项目/决策；保留可恢复副本 |
| 非法旧日期/枚举/JSON | 保留原值到受保护的兼容读取与异常清单 | 不擅自纠正日期、不吞掉字段，新写严格验证 |
| 历史 by/source | 原样保留并标记 legacy_unverified | 不追认成已认证 principal |
| 未识别 KV/extra/payload | 保留且登记归属状态 | 不删除、不默认输出私密内容 |

生成 ID 在迁移事务中保存；重跑检查已迁移标记，不能每次启动重新分配。版本初值只是迁移后并发基线，不伪装成这些记录在迁移当天新创建。

资源 Schema 升级先对现有数据 dry-run；不兼容升级提供明确转换和异常报告。失败保留上一版有效 registry，不在生产读取时突然将数据当 `{}` 或跳过整页。

### 13.3 页面与组件配置迁移

- 内置页面从包内配置升级，用户 instance 覆盖继续优先；按稳定 component id 比较差异，生成预览，不能为了加新字段直接覆盖用户布局。
- 仅数据层修复时不迁移配置。用量组件契约、决策选项和详情交互等确需配置变动时，独立配置提交，并记录旧/新 config_revision。
- 用户自定义绑定继续使用原 JSON 路径；兼容 alias 直到依赖清单没有引用后再移除。
- `dataSource/context/icon` 等定义元数据显式纳入保留字段及 page.json Schema，避免被当成业务 data；已有业务同名字段发生冲突时明确报告，不自动吞掉。
- 标准组件清单随 wheel 分发，前端构建校验清单一致；独立组件编译失败保留旧 index.js。
- 新 BarChart 契约需要支持缺失数据时的 gap/coverage，不能把第 8 节的 null 直接交给当前仅支持 number 的渲染器。旧纯数字输入继续合法。

### 13.4 兼容与回退边界

read 路径、路由、既有稳定 id、页面绑定尽量兼容；旧写接口是到同一 OperationService 的 adapter，不保留一条可绕过新规则的旧 SQL 路径。缺 revision、含糊同名更新或缺少权限的旧调用要明确失败并指导升级。

任何新写入均进入唯一事实来源，不维护新旧两份业务副本。可以先影子比较新/旧读取，但不能双写到两个互不校验的存储。

迁移失败在放开新写入之前回退数据库和文件备份。放开新写入后，不能简单用旧备份覆盖最新业务；需要向前修复或执行经过验证的逆迁移，并保留新提交。切换开关不等于自动恢复数据。

## 14. 工程修改清单

| 模块 | 修改内容 | 可直接复用 |
|---|---|---|
| 新 core/resources.py | 内置/自定义资源定义、操作能力、页面依赖和 context 策略 | Pydantic、jsonschema、现有页面说明 |
| 新 core/operations.py | 统一请求/结果、事务、revision、幂等分派 | 现有业务方法和 SQLite 事务 |
| 新 core/context.py | ContextSnapshot、文本/JSON 输出、范围和分页 | 现有 render_llms_txt 内容组织与读方法 |
| core/db.py | 读会话、事务连接复用、记录版本、生命周期、精确过滤 | 现有业务表、claim 和 progress 事务 |
| seed.py/导入 CLI | 空库初始化与已有库更新分开、验证和版本登记、旧记录差异预览 | 现有 seed 字段映射；保留原始扩展内容 |
| core/connections.py | 注册 SQL、来源授权、同内容幂等、健康统一、报告统计 | 现有 register/report/runtime/source 模型 |
| core/schemas.py | 操作/资源/视图 Schema、字段 presence、请求与响应类型 | 现有 HTTP 模型和状态代码 |
| core/page_runtime.py | PageViewSpec、按资源组装六页，统一用量统计和依赖版本 | business_data 和既有绑定路径 |
| core/page_store.py | 业务数据读写委托资源服务，按能力拒绝内置写；配置能力保留 | 自定义 JSON 校验与 CAS 思路 |
| core/page_files.py | 新元数据保留字段、来源/Schema 读取、旧格式兼容 | 扫描和合并机制 |
| core/page_txn.py/布局代码 | 同一页面锁、config_revision、读快照、basedOn 校验 | 原子替换、备份和恢复 |
| web/auth.py | Principal、scopes、旧凭证映射、统一 guard | Bearer/Cookie 解析与 CSRF |
| web/server.py | MCP 挂载、资源/上下文路由、旧接口适配、资源产物路由 | FastAPI、现有公开路径 |
| agent/mcp.py | 现有工具适配、通用 loomind_data、参数与资源说明 | 现有工具和 resources |
| page_system/sdk.py + 新 sdk.py | 兼容 PageClient、统一业务客户端和结构化异常 | urllib HTTP 封装 |
| plugins/collector_sdk.py | 保留稳定 report_id、处理错误与公布去重窗口 | 标准库部署和退避 |
| web/src/api.ts/类型 | 统一请求、CSRF、session/capabilities、结构化错误 | 当前 typed wrapper |
| PageHost/transport | 数据能力、静态读取、局部操作、配置 CAS、刷新 | 网格/区域/组件边界 |
| standard.tsx/组件清单 | 新用量组件、数值契约、日期/币种、选项/详情、运行时校验 | 现有通用组件 |
| pages/Projects.tsx | 完整详情、正确决策过滤、按权限操作、草稿与版本 | 现有路由与操作区 |
| pages/Connections.tsx | canonical 健康字段、来源/报告详情 | 当前连接页框架 |
| pages/Settings.tsx/Login.tsx | Cookie 会话、能力、退出、偏好边界 | 现有外观设置 |
| page_system/workspace.py/CLI | 当前数据快照、导出授权、静态详情/上下文、迁移检查 | 静态构建和本地检查 |
| pyproject/package-data | 权威清单/Schema 随包发布，安装环境与源码一致 | 现有 wheel 构建 |
| skills/loomind-content-ops | 整体上下文、按 id 维护、冲突/幂等/真实事实规则 | 已有业务维护规范 |
| 测试 | 当前模块名、JSON/浏览器契约、全链路及故障验证 | 已有测试中可复用的原子性用例 |

这些文件是职责落点，不要求把所有业务重写成新模块。处理器数量随资源而定；先整理现有函数，再补确实缺少的操作。

## 15. 按依赖关系安排实施

这是实施依赖顺序，不是工期承诺。

| 阶段 | 工作 | 退出条件 |
|---|---|---|
| A：保住已有入口与数据 | 一致备份/清单；阻断原始文件暴露；MCP 正确挂载；注册 SQL、CSRF、决策过滤、basedOn、字段错配修复 | 当前流程能被真实调用且不会误写派生数据 |
| B：建立统一操作基础 | Principal/权限；资源 registry；事务/记录版本/资源版本；操作回执；已有接口逐一适配 | MCP/HTTP 对同操作结果和副作用一致，旧版本/越权/重复请求正确处理 |
| C：内置完整维护 | 项目/详情、想法/笔记、决策、日程、行动项、跨资源关联 | 所有已有业务字段都有可读归属和明确维护能力 |
| D：逐页面接线 | 先数据视图 Schema，再绑定/组件；六页、项目详情、连接、设置、自定义逐个验收 | 第 3、7、8 节的所有字段有页面或详情入口，当前布局保留 |
| E：整体上下文与外部接入 | TXT/JSON、资源能力说明、Python SDK、真实采集程序与 Skill | 同一事实在面板、MCP、HTTP/SDK、上下文可核对 |
| F：静态与安装环境 | 导出范围、无后端浏览器测试、子目录路径、wheel/包清单校验 | 静态独立运行，公开范围明确；源码和安装版同样识别组件/Schema |
| G：切换与文档 | 兼容说明、弃用观察、恢复演练、最终数据清单复核 | 交付证据齐全，无未说明的数据孤岛 |

例如用量统计修复可以在 D 中独立推进，但不能在未同步 Schema/组件清单时只发布页面 JSON。完整上下文依赖统一授权和读取，不能先生成“全库文本”再补权限。

## 16. 逐页面与跨通道验收

所有写入、删除、迁移、故障测试先在真实数据副本或隔离 workspace 运行。验收同时记录请求、返回、真实存储、各读入口和必要浏览器截图/断言。

### 16.1 页面验收矩阵

| 面板 | 必须执行的场景 | 必须读回的结果 |
|---|---|---|
| 总览 | 创建项目、认领/到期、创建阻塞决策并解决、更新进度 | 四指标与实际记录一致；开放与真正阻塞口径区分；决策选项可见 |
| 项目列表 | 主攻/父子/状态/截止/doing 更新；实例页面覆盖存在 | 分组、详情链接、剩余天数正确；不因配置副本换数据源 |
| 项目详情 | 修改 blocks、单个 issue/resource、添加行动、关联决策、补历史 | 所有字段保留；决策项目过滤正确；失败保留表单；数据版本正确 |
| 想法 | 改标题、仅补正文、加笔记、关联第二项目、归档/恢复 | slug 不变，未改字段不丢，原文/笔记/来源可见 |
| 日历 | 改项目截止；新增/改期/取消日程；同日多项和长备注 | 两种事实来源正确；当天详情含全部记录和完整时间/正文 |
| 动态 | 各业务动作、重复 Git 提交、ok/partial/failed/heartbeat 报告 | 事件稳定去重、实际来源正确、心跳不被算作失败/工作动态 |
| 用量 | 正常/空/确认零/缺日/超 100%/缺价格/多币种/部分失败/旧快照 | 五卡、热力、分层、来源/模型/缓存均与原始快照核对；无假零/假 1 |
| 连接 | 注册、来源冲突、心跳不断但数据过期、失败后保留快照 | canonical 字段正确显示，插件与来源状态分别准确 |
| 设置/登录 | read/owner/agent/collector 身份、Cookie 登录写入、退出 | 控件与能力匹配，CSRF 一致，退出清除缓存/凭证，偏好不变业务 |
| 自定义页 | 记录增补删、跨两页共享、整体 replace、多资源页写目标 | 只改目标记录；两页及 AI 同步；多资源聚合不能被整页覆盖 |
| FundBoard | 真实绑定存在时更新单条 pnl/name，缺值/负值/多币种 | 合计与柱图按正确口径；原始字段保留；无绑定时明确显示未接入 |
| 旧整页 | 旧 kv_key、旧组件脚本、本地文件首次数据 | 原有形状可读，源目录不公开，后端写使用同资源约束 |
| 静态版 | 所选全页面+项目详情、独立文件服务、子目录托管 | 无 API/MCP 请求，链接可用，业务只读，本地布局可保存 |

### 16.2 可靠性与通道验收

1. 同一记录通过 MCP、HTTP、Python SDK 执行等价更新，比较数据、事件、版本、actor/source 和错误；测试真实 HTTP MCP 会话及 stdio，而不只调用 Python 函数。
2. 两个 principal 使用同一旧 revision 写入，只能一个成功；认领归属、撤销后重认领和到期边界正确。
3. 同 request_id 同内容只提交一次，同 ID 不同内容返回 409；清理 plugin_reports 后回执仍有效；过期窗口行为明确。
4. 在事实写后、事件写前或回执写前注入故障，全部回滚；提交后模拟响应丢失，重试读回同一已提交结果。
5. 内置页面有 instance/page.json 副本时，所有入口仍读业务事实；尝试改 summary.projects 必须拒绝，不新建 page:overview。
6. 匿名请求原始 JSON、备份、源码不可绕过 API；collector token 不能写项目/另一来源；read 身份不能写布局/业务；by/header 不能冒名释放。
7. 同一只读快照的总览、详情、上下文资源版本一致；claim 到期/健康过期即使无新写入也正确刷新，不能无限缓存旧状态。
8. config_revision 旧值的整体编辑与组件操作被拒绝；独立布局与整体编辑并发使用同锁；三文件失败恢复正确；basedOn 读回可以再次保存。
9. 改业务记录前后，page/binding/layout/TSX/编译 JS 哈希不变；必要的一次性配置升级另有独立证据。
10. llms 输出包含完整项目块、想法正文末尾、笔记、决策结论、日程备注、自定义记录；省略时明确列范围，不只给目录；full 容量超限明确错误。
11. 动态导出包含当前 KV 最新提交，不是 data.json 旧值；敏感字段、未授权记录、token/配置密钥不在静态文件中。
12. 空数据、零值、无权限、加载失败、旧快照、部分失败分别显示；数值字段对所有图表执行运行时 Schema 验证。
13. 干净 wheel 安装环境也可发现全部标准组件、新用量组件和资源 Schema；不依赖仓库外的 web/src。
14. 旧测试统一使用本仓库模块名 loomind_bench，SSR 断言改成 JSON/浏览器实际断言；旧布局测试按 regions.items 操作。全量测试须在这些修正后通过，不能将旧失败直接标成验收豁免。

### 16.3 数据完整性最终检查

从迁移清单自动核对：每个已存业务字段必须有原始资源读取归属；每个启用页面必须有数据源和完整绑定；每个绑定必须通过组件 Schema；每个维护动作必须能追到真实存储并通过页面/上下文读回。没有面板的已登记资源也必须可以独立读取和维护。

## 17. 对审计问题的闭环和交付物

| 审计项 | 本方案解决位置 |
|---|---|
| F01 原始文件绕过鉴权 | 5.5、12：受控产物路由、资源授权和导出范围 |
| F02 MCP 未挂载 | 9.2：挂载、认证包装、真实会话验收 |
| F03 派生视图读写分裂 | 2、4.3、9.1：注册处理器判定数据源，后端拒写 |
| F04 注册 SQL | 6.5、阶段 A：指定列名和真实 register→report 验证 |
| F05 Cookie/CSRF | 5.5、7.7、9：统一浏览器请求与写 guard |
| F06 认领与身份 | 5.4–5.5：可信身份、CAS、归属与显式覆盖 |
| F07 上下文缺失 | 10：原始资源快照、全文、版本、范围和容量 |
| F08 静态脱节 | 12：当前数据导出、静态 transport 与详情路由 |
| F09 决策过滤 | 6.3、7.2：project_slug/status 分离 |
| F10 想法字段重置 | 5.2、6.2：create/update 分离和字段 presence |
| F11 日程 | 6.4、7.4：稳定 id、时间校验、完整事件详情 |
| F12 连接/健康 | 7.6、8.4：canonical 字段和跨页面健康 |
| F13 编辑无 CAS | 11.3：统一配置锁和 config_revision |
| F14 basedOn | 11.3：元数据与真正断点分开校验 |
| F15 去重语义 | 5.4、6.5：独立幂等回执、哈希和窗口 |
| F16 选项不显示 | 7.1、11.2：配置类型与数组值的实际渲染 |
| F17 用量契约变化 | 8、11.2、13.3：按最新组件同步契约，保留 numeric canonical 与旧路径 |

实施交付物必须包含：

- 原始资源目录、操作 Schema 和权限/版本说明，可由 API/MCP 精确读取。
- 本文全页面对接表对应的实现与自动覆盖检查；未启用页面也有可验证数据适配。
- 完整维护操作、兼容 HTTP/MCP、Python SDK 和一个实际外部程序接入示例。
- 默认/完整上下文、范围与版本说明、业务维护 Skill。
- 可审阅的迁移清单、数据/配置差异、备份恢复与向前修复说明。
- 动态全链路、浏览器各页、静态独立运行、干净安装包的验收证据。

完成标准是每项已有业务数据都有来源、读取、适当维护、展示或详情归属，以及授权后的 AI 表达；不是以新增接口数量、MCP 工具数量或文档长度判定完成。
