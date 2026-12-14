# AI 通道设计与现状核对

日期 2026-12-06。对照下载的《Loomind-Bench AI 通道与数据接入架构方案》`loomind-bench-ai-channel-design (1).md`、当前工作区源码，以及此前的[隔离审计](ai-channel-audit-2026-12-05.md)。本次以源码核对为主。历史复现、此前验收和本次源码判断分别标记，未对 8496 施加写入或重复执行历史复现。

实施入口见 [AI 通道分阶段实施方案](ai-channel-delivery-plan-2026-12-06.md)。已有[全数据对接设计](ai-channel-integration-plan.md)继续提供字段、兼容和迁移细节。

## 1. 结论

**浏览器身份拆分已经落地；阶段 A 核心入口、事实来源和权限隔离已通过本机隔离验收。** 用户用独立 `user_token` 建立具有工作空间完整操作权限的浏览器会话。同一会话沿用签名 HttpOnly Cookie，设置页已取消另填写令牌。AI 使用现有 `read_token` 或 `write_token`。多个 Agent 共用一个令牌时，服务端仍无法可信区分它们。

现有实现已能存储内置业务、按页面组装派生视图、按 Schema 和 revision 替换自定义页面数据。源码登记了 16 个 MCP 工具、3 个 MCP resource、6 个内置业务页和 15 个标准组件。工具登记数量只描述源码，HTTP MCP 是否可用需要单独判断。 [工具登记](../loomind_bench/agent/mcp.py) · [标准组件清单](../web/src/page-system/standard.manifest.json)

本轮已收敛实例文件发布边界，接入带鉴权的 HTTP MCP 路由，并按稳定页面 ID 统一派生视图的读取和拒写判定。隔离验收发现 MCP 页面工具缺少 Agent locale 透传，现已修复并复验。阶段 A 当前实现范围通过；尚未扩大到新资源操作，也不代表真实部署、浏览器逐页验收或 stdio 宿主验收完成。

## 2. 设计目标与现状

| 设计项 | 当前状态 | 实施差距与源码依据 |
|---|---|---|
| 用户、Agent、采集器分身份（§9） | **部分实现** | 用户独立登录已完成。API 仍以 `read/write` 粗分权限。没有凭证到 Agent 实例和资源授权的映射。采集注册同样使用全局写权限。 [用户会话](../loomind_bench/web/user_session.py) · [现有鉴权](../loomind_bench/web/auth.py) · [HTTP guard 和采集入口](../loomind_bench/web/server.py#L180) |
| 统一事实来源，区分原始业务与派生页面（§3、§4、§10） | **隔离验收通过** | 内置视图按稳定页面 ID 派生并拒写。实例覆盖 overview 定义后，临时 Uvicorn 中 HTTP 与 MCP 读到相同业务数据，HTTP/MCP 写入均拒绝，未生成 `page:overview` KV。验收中修复了 MCP `PageStore.read_data` 未接收 Agent locale 的差异。 [视图登记](../loomind_bench/core/page_runtime.py#L12) · [PageStore 读写](../loomind_bench/core/page_store.py#L133) · [HTTP 页面读取](../loomind_bench/web/server.py#L501) |
| 业务资源独立登记、能力发现（§4） | **待建** | 已有页面目录、组件 Schema 和业务函数。自定义数据的发现及 `page:<id>` 键仍依赖页面定义。没有资源目录、操作白名单或按调用者计算的业务能力。 [定义发现](../loomind_bench/core/page_runtime.py#L14) · [页面能力响应](../loomind_bench/web/server.py#L515) |
| 一次读取整体上下文，再精确查询（§5） | **部分实现** | `/llms.txt` 已鉴权并自动组装项目、开放决定、想法摘要、行动和连接。想法原文、笔记、项目详情块、完整日程、自定义资源和版本缺失。部分集合固定取前 80 条。没有完整或结构化上下文接口。 [文本入口](../loomind_bench/web/server.py#L250) · [文本生成](../loomind_bench/core/db.py#L1428) |
| 通用记录增删改及并发保护（§6） | **部分实现** | 自定义页面可校验整个 JSON 并在 SQLite 写事务内做 revision 检查。还缺无页面资源、按稳定 ID 局部修改、操作回执和幂等。内置业务没有统一记录版本。 [整体替换](../loomind_bench/core/page_store.py#L167) |
| MCP 受控读取和维护（§7） | **现代 Streamable HTTP 隔离验收通过** | 临时 Uvicorn 验证 Bearer 鉴权、工具列表、resource 读取、页面读取、内置视图拒写，以及只读身份拒绝 claim/写身份成功 claim。当前 MCP 2026-07-28 协议用 `server/discover` 做能力发现；旧协议 `initialize` 不属于该版本握手。stdio 宿主和真实部署尚未验收。 [MCP 生命周期](../loomind_bench/web/server.py#L68) · [HTTP 路由](../loomind_bench/web/server.py#L653) · [鉴权包装](../loomind_bench/web/auth.py#L93) · [MCP 工具与 stdio](../loomind_bench/agent/mcp.py#L568) |
| 业务 HTTP 与 SDK（§8） | **现有入口定向验收通过；统一协议待建** | 采集 SDK `deliver()` 在合成数据和隔离服务中完成注册、来源及报告上报与读回；HTTP 仍是项目、认领、进度、想法、决定、采集等专用入口。统一业务资源协议及结构化冲突客户端待后续阶段。 [页面 SDK](../loomind_bench/page_system/sdk.py) · [采集 SDK](../plugins/collector_sdk.py) |
| 面板依赖派生视图并无感刷新（§10） | **基础已实现** | 定义、绑定和布局分离，PageHost 已用 SSE 和兜底刷新，后台失败保留当前页面和编辑草稿。配置事务和业务事务分别管理。业务变更通知尚未按未来资源授权过滤。 [PageHost](../web/src/page-system/PageHost.tsx) · [刷新逻辑](../web/src/hooks/useLiveRefresh.ts) · [SSE 服务](../loomind_bench/web/server.py#L265) |
| Agent 维护与跨资源整理（§11、§12） | **部分实现** | 业务维护和页面开发已有各自的 Skill。业务 Skill 仍以状态和认领为主要入口。现有关系主要是项目父子和想法/决定关联项目。完整上下文、记录版本及提议/已确认关联仍需业务层支持。 [维护 Skill](../skills/loomind-content-ops/SKILL.md) · [页面 Skill](../skills/loomind-page/SKILL.md) |
| 静态导出及隐私（§5、§10） | **部分实现** | 静态 transport 和本地布局已恢复，上一轮验证过总览、用量、日程。CLI 的数据库快照只组装内置页面，其他页面通常从文件取值。导出缺显式资源/字段授权和来源版本清单，实例与内置定义重合时也需统一优先级。 [快照命令](../loomind_bench/cli.py#L326) · [导出实现](../loomind_bench/page_system/workspace.py#L66) · [静态 transport](../web/src/page-system/transport.ts) |

## 3. 内置业务的原始数据与维护缺口

| 业务 | 事实来源和标识 | 实际写入及待补能力 |
|---|---|---|
| 项目和认领 | `projects.slug`，认领按项目 slug | 认领互斥、进度与事件同事务。缺稳定认证归属、记录 revision、项目状态和详情子记录的完整维护。当前进度写入未检查认领归属，释放逻辑含兼容特例。 [认领/释放/进度](../loomind_bench/core/db.py#L489) · [详情维护](../loomind_bench/core/db.py#L1362) |
| 想法与笔记 | `ideas.slug`，`idea_notes.id` | 读接口取到笔记。写入口按标题推导 slug 做 upsert，默认值可能重置旧类型、阶段和关联。需分开 create 与按 slug 更新，并明确省略、清空、归档。 [想法写入](../loomind_bench/core/db.py#L942) · [笔记读取](../loomind_bench/core/db.py#L1230) |
| 决定 | `decisions.id` | 可新建并记事件，已有状态和结论字段。缺公开确认、关闭、撤销等操作。项目详情过滤现改为明确的 `project_slug` 参数；业务操作仍待后续阶段接入。 [决定写入](../loomind_bench/core/db.py#L1021) · [详情调用](../loomind_bench/web/server.py#L409) · [决定查询](../loomind_bench/core/db.py#L1213) |
| 日程 | `site_kv.schedule.items`，当前以日期和标题匹配 | 当前仅检查日期和标题非空，更新可覆盖时间和备注。需要稳定 ID、时区/时间检查及改期和取消。日历新增时间点列表，仍受后端事件数量和标签长度限制。 [日程写入](../loomind_bench/core/db.py#L1317) · [日历数据](../loomind_bench/web/viewmodels.py#L34) |
| 动态、行动项 | `events.id`，Git 原始 hash，`actions.id` | 动态是业务事件与采集摘要的组合。行动项有读取；持续维护入口待补。动态应随业务事务生成。 [动态读取](../loomind_bench/core/db.py#L738) · [行动项](../loomind_bench/core/db.py#L1244) |
| 采集、用量和连接 | `plugin_data` 快照，注册/运行/来源/报告表，`plugin_id + report_id` | 有健康计算、失败保留快照和来源校验。注册 SQL 已改为显式列名并在更新来源配置时递增 revision，仍待采集 SDK 隔离读回。重复报告不比对内容，去重范围随最近 100 条历史删除。用量页面已有五个展示块，连接和用量仍缺统一健康/时效字段。 [注册、去重与健康](../loomind_bench/core/connections.py) · [用量视图](../loomind_bench/core/page_runtime.py#L60) · [连接界面](../web/src/pages/Connections.tsx) |

## 4. 旧审计结论的更新

| 旧问题 | 本次判断 |
|---|---|
| F01 原始文件公开范围 | **隔离验收通过。** 合成页面、组件及静态目录验证匿名 401、读取令牌只获取允许的 JS/JSON/CSS，并拒绝页面业务 JSON、组件源码 TSX、非视觉静态脚本与 JSON。 [私有资源路由](../loomind_bench/web/private_assets.py) · [路由装配](../loomind_bench/web/server.py#L668) |
| F02 HTTP MCP 未挂载 | **现代协议隔离验收通过。** 临时 Uvicorn 验证工具/resource、内置页面读取、读写角色和鉴权；`server/discover` 的 Bearer 鉴权及支持版本另由定向用例覆盖。stdio 和线上部署未测。 [HTTP 路由](../loomind_bench/web/server.py#L653) · [鉴权包装](../loomind_bench/web/auth.py#L93) |
| F03 派生来源分裂与误写 | **隔离验收通过。** 覆盖定义后 HTTP/MCP 仍读相同业务事实；写入被拒，未产生派生 KV。验收中对齐 MCP 与 REST 的 Agent locale。 [页面视图登记](../loomind_bench/core/page_runtime.py#L12) · [PageStore](../loomind_bench/core/page_store.py#L133) · [HTTP 页面读取](../loomind_bench/web/server.py#L507) |
| F04、F06、F07、F09–F12、F15 | **主要缺口仍在。** 现状见 §2、§3。阶段 A 修正了采集注册 SQL 和项目详情决定过滤；其余业务写入、身份归属、上下文和完整字段契约待后续阶段补齐。 |
| F05 Cookie 写入及 CSRF | **此前回归通过。** 登录已改为用户令牌，普通前端写请求发 CSRF 头，组件新增和删除也进入写权限 guard。资源级授权属于下一阶段。 [前端请求](../web/src/api.ts#L127) · [组件入口](../loomind_bench/web/server.py#L584) |
| F08 静态模式 | **基本运行已恢复。** 动态自定义数据最新版本导出、字段脱敏和安装包验证还需补齐。 [静态产物](../loomind_bench/page_system/workspace.py#L66) |
| F13、F14 页面配置版本和 basedOn | **主要问题已处理。** 整体编辑使用配置 fingerprint 和文件事务，独立布局共用页面锁、跳过 basedOn 元数据。组件独立变更在未来需统一接收调用方的期望配置版本。 [编辑 CAS](../loomind_bench/core/page_editor.py#L140) · [独立布局](../loomind_bench/core/page_store.py#L298) |
| F16 总览决定选项不渲染 | **配置类型问题已处理。** `keys()` 接受字符串，数组内容目前仍按字符串展示。逐项列表或决策跳转可在业务接线时验收。 [字段解析](../web/src/page-system/standard/shared.ts) · [列表渲染](../web/src/page-system/standard/List.tsx) |
| 安装包标准组件清单 | **待构建验证。** 后端仍默认读仓库外层 `web/src`，package-data 当前未包含这份文件。干净 wheel 环境需补发布路径并实测。 [组件注册表](../loomind_bench/core/component_registry.py#L37) · [打包配置](../pyproject.toml) |

## 5. 证据边界

- 本次先复核当前工作区源码和声明文件，随后落实了阶段 A 的首批代码改动。源码登记数不代表已部署通道数，也不把展示数据当作原始记录清单。
- 前次用户令牌改造的结果为 37 项定向测试通过，隔离浏览器能保存面板和主题，8496 已验证登录、刷新、新标签页和退出。该结果只覆盖对应改造，不证明本报告的待办项已经修复。
- 本轮在合成数据和临时目录执行 44 项定向/回归测试，全部通过；另用临时 SQLite 和随机 `127.0.0.1` 端口运行 Uvicorn，完成 9 项 HTTP MCP/REST 断言。覆盖主题包、面板事务/布局、用户与 AI 令牌隔离、页面版本、私有资源路由及采集 SDK。Web 生产构建和主题检查通过；Vite 提示主 JS chunk 为 505.52 kB（gzip 165.65 kB），略高于默认 chunk 告警线。
- 没有连接或写入 `8496`，没有使用真实采集源、外部 Agent 宿主、浏览器视觉逐页验收或干净 wheel。历史实测结果仍引用[旧审计证据](audits/2026-12-05-ai-channel-evidence.json)，这些未测范围不包含在阶段 A 本轮通过结论内。
