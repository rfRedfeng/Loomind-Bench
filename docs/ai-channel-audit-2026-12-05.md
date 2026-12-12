# AI 通道、数据接口到展示链路审计

日期：2026-12-05。对照文件：用户提供的《Loomind-Bench AI 通道与数据接入架构方案》（设计草案，2026-12-05）。主扫描所对应的提交：`87b55f3`；收尾期间还有外部工作区修改，增量复核见第 9 节。

本次完成源码扫描、演示数据隔离复现、现有 Python 回归、前端类型检查、主题检查及决策列表服务端渲染验证。本次审计只新增报告、证据和文档索引；未修改业务实现，未向真实数据库写入，未重建或替换现有 webdist。开始时存在的工作区改动在扫描期间被外部提交，后续又有外部未提交修改。

## 1. 结论

当前系统已经具有业务数据库、复用的业务函数、页面数据适配、JSON 绑定及统一组件宿主。项目进度写入后，HTTP 页面数据与现有上下文能够读回同一结果；自定义页面整体写入的 Schema 校验、原子 revision 检查和页面配置隔离也已经成立。

但当前不能视为设计文档所述的可靠统一数据通道。实际存在入口不可用、读源分裂、鉴权绕过、局部更新丢字段及展示契约错配。新增资源定义、完整上下文和记录 CRUD 之前，应先处理这些已有链路故障。

| 级别 | 发现 | 证据 |
|---|---|---|
| P0 | 自定义页面原始文件可绕过鉴权匿名读取 | API 返回 401，`/custom-pages/reading/data.json` 返回 200 和模拟私密正文 |
| P1 | HTTP MCP 子应用未挂载 | `POST /mcp` 返回 404 |
| P1 | 内置页面产生实例副本后，MCP 与 HTTP 数据源分裂，派生视图写保护失效 | MCP 项目数 999、HTTP 项目数 4，同时存在无效 `page:overview` KV |
| P1 | 采集器注册 SQL 与表结构不匹配 | 注册返回 500，SQLite 报 4 列提供了 3 个值 |
| P1 | Cookie 登录后普通前端写入缺少 CSRF 请求头，部分组件写接口又跳过检查 | 普通写 403，组件新增无头仍 200 |
| P1 | 认领不约束进度写入，actor 可自报，存在释放他人认领路径 | B 能改 A 认领的项目；空 by 或默认 web 可释放 A 的认领 |
| P1 | `/llms.txt` 无法提供设计要求的整体业务认知 | 想法正文、项目详情、自定义记录及日程原始内容不完整，存在静默截断 |
| P1 | 静态导出与前端运行模式脱节 | 导出标记为 static，前端 `isStatic=false` |
| P1 | 项目详情把 slug 当成决策 status 过滤 | 有关联决策，详情仍返回空数组 |
| P1 | 想法“更新”会重置未传入的类型、阶段和项目关联 | 只补正文后 type/project 变空、阶段回到 idea |
| P2 | 日程格式、身份和局部维护不足；展示丢时间和备注 | 接受非法日期时间；只传标题会清空旧 time/note |
| P2 | 连接页读取字段与后端不一致，用量页缺少采集健康信息 | health 等字段没有映射到界面所读的 status 等字段 |
| P2 | 实际页面编辑入口缺少期望版本校验，与布局写使用不同锁 | 相同旧版本连续提交两次均 200 |
| P2 | 布局读回的 basedOn 被当作断点校验，阻断第二次保存 | 第一次保存成功，读回后保存失败 |
| P2 | 采集去重不检查请求内容，且仅在最近 100 条报告内有效 | 同 report_id 换 payload 仍返回成功 duplicate |
| P2 | 总览决策选项配置与 List 实现不匹配 | 实际渲染有问题标题，无选项 |
| P1（增量） | 新增 usage_data 返回的趋势和来源字段破坏现有组件输入 | trend.value 变对象，来源 tokens/cost 变格式化字符串；用量回归由通过变失败 |

P0 表示已复现的鉴权绕过；P1 表示阻断主要通道或导致事实/维护结果错误；P2 表示契约、展示或可靠性缺口。严重程度不代表实施排期。以下另列设计目标中尚未实现的能力，不将候选接口名称直接当成代码错误。

机器可读复现结果见 [审计证据](audits/2026-12-05-ai-channel-evidence.json)。结果全部来自模拟数据。

## 2. 当前完整数据链路

```mermaid
flowchart TD
  M[MCP 工具：stdio / 直接 SDK 调用] --> B[LoomindDB 业务方法]
  H[HTTP 专用业务接口] --> B
  C[采集器 collector_sdk] --> R[注册接口：当前 SQL 失败]
  C --> I[ingest 接口]
  I --> P[plugin_data / runtime / reports]
  I --> A[特定 kind=ideas 时写 ideas]
  B --> D[projects / claims / ideas / decisions / events / schedule KV]
  D --> V[business_data 按页面组装派生视图]
  P --> V
  V --> J[HTTP pages 接口]
  J --> PH[PageHost → binding.json → TSX]
  D --> L[render_llms_txt：当前部分内容]
  Q[自定义页 HTTP / MCP / PageClient] --> S[PageStore Schema + CAS]
  S --> K[site_kv page:id]
  K --> J
  F[data.json：未有 KV 时回退] --> S
  X[HTTP /mcp：当前未挂载]
```

注意：MCP 页面读取也使用 PageStore；其内置数据源判定与 HTTP 的 `business_data` 判定并不一致，详见 F03。图中不存在已经实现的独立业务资源注册层。

### 实际规模与边界

- 源码登记 16 个 MCP 工具，6 个页面/配置工具与 10 个业务/状态工具；另有 `now`、`connections`、`llms.txt` 三个 MCP resource。
- 有 6 个内置业务页：overview、projects、ideas、calendar、activity、usage；另有 connections、settings 管理页。文档中的“实测 7 页”不能直接当作当前固定数量。
- 当前 `instance` 存在 overview 定义副本，存在 FundBoard 自定义组件。标准组件清单有 12 种，加上 FundBoard 为 13 种。
- 当前 `instance/site.json` 中 usage 关闭，auth.enabled 为 false；审计的鉴权复现使用另建、明确开启 auth 的临时配置。
- HTTP 页面清单尊重模块开关；PageStore.summary / MCP 页面清单不应用同样过滤。关闭页面也不是资源权限控制，专用业务读取和上下文仍可读取业务数据。

## 3. 真实存储、稳定标识和维护能力

| 资源 | 事实来源和主要字段 | 稳定标识 | 实际操作和副作用 | 缺口 |
|---|---|---|---|---|
| 项目 | projects：name/status/visibility/parent/doing/next/deadline；blocks/issues/resources/progress/focus 等 JSON 字段 | slug | claim/release、record_progress、upsert_project_detail；进度与事件同事务，详情块按 key 覆盖，问题/资料前插并按完整对象去重 | 无公开创建、删除、通用字段及状态维护；无资源 revision；认领不限制进度写入 |
| 认领 | claims：claimed_by/note/claimed_at/expires_at | 项目 slug | 原子认领、同 actor 续租、过期回收、释放；claim 检查子项目/暂停/阻塞等条件 | actor 不可信，force 无独立管理权限；HTTP 与 MCP 默认和校验不同 |
| 想法 | ideas：title/type/stage/project_slug/summary/body/shelved/source；idea_notes 单独表 | slug，但默认由标题推导 | upsert_idea；自动摘要、追加事件；插件 kind=ideas 另有合并路径 | 没有按 slug 独立更新、删除、归档接口；改标题会生成新记录；部分更新会重置其他字段 |
| 决策 | decisions：question/options/evidence/impact/blocking/status/resolution/closed_at | id | create_decision 总是新建并写事件；阻塞决策限制后续 claim | 没有公开确认、关闭、撤销、更新、删除接口；重试生成新 id，阻塞无法由现有工具解除 |
| 日程 | site_kv['schedule'].items：date/title/time/note | 仅 date+title，自身无 id | append_schedule 按 date+title 替换，同事务追加事件 | 无取消、删除、稳定 id、revision 或严格日期校验；默认值会清空旧字段 |
| 动态 | events，加 Git/活动采集快照及报告统计 | events.id；Git hash（原始数据中） | get_timeline 合并；days 限定 1–365 | 展示输出未一致暴露事件稳定 id；没有必要开放任意事件写入 |
| 自定义数据 | site_kv['page:<id>']；首次无 KV 时读 data.json | 页面 id；记录 id 不强制 | PageStore 整体替换；Schema 校验；资源级 revision 原子检查 | 资源必须依附页面定义；无记录 create/update/delete、request_id、独立资源定义 |
| 采集数据 | plugin_data、plugin_registry/runtime/reports、source_runtime | plugin_id/source_id/report_id | 注册、心跳、快照、保留最近报告、来源绑定、健康计算 | 注册当前失败；非统一业务资源；重复 id 换内容不报冲突；历史去重范围有限 |
| 行动项 | actions：title/why/source/status/project_slug | id | 可读取与导出，主要依靠 seed/既有数据 | 没有公开持续维护入口 |

Schema 细节以 `core/db.py:124` 的建表定义、`core/schemas.py` 的 HTTP 请求模型及各业务方法为准。页面 Schema 描述的是展示视图，不能作为以上原始业务的通用写入契约。

### MCP 与 HTTP/SDK 的复用现状

| 能力 | MCP | HTTP | SDK |
|---|---|---|---|
| 状态、动态、连接 | 有 | 有 | 无统一业务客户端 |
| 认领、释放、进度、想法、决策新建 | 有，调用 LoomindDB | 有，调用同一 LoomindDB | 可直接 HTTP；无统一结构化封装 |
| 日程维护、项目详情维护 | 有 | 无对应写路由，已有相关读接口 | PageClient 不能调用这两类业务维护 |
| 自定义页整体读写 | 有 | 有 | `page_system/sdk.py:PageClient` 已存在 |
| 页面布局及组件配置 | 有 | 有 | PageClient 有布局读写，没有组件管理 |
| 采集注册和上报 | 无专用写工具 | 有 | `plugins/collector_sdk.py` 已存在 |
| 业务资源 describe、记录 CRUD | 无 | 无 | 无 |

因此，不能说“SDK 完全不存在”，也不能说“已有统一业务 SDK”。现有两个客户端各自覆盖页面整体写入和采集报告协议。

## 4. 已复现问题和修复边界

### F01 / P0：原始页面文件绕过鉴权

位置：`loomind_bench/web/server.py:702`。`StaticFiles` 直接挂载整个 pages 目录，没有 `_api_guard` 或鉴权包装。

在 auth.enabled=true 时，匿名读取 `/api/v1/pages/reading` 返回 401；匿名读取 `/custom-pages/reading/data.json` 返回 200，正文包含模拟私密标记。page.json 中兼容格式携带的业务字段及其他可访问文件同样应纳入检查；不能把任意页面源目录当成静态脚本发布目录。

建议只发布明确允许的编译产物，并为私有工作空间的相关读取应用一致的身份检查。`/custom-components` 也直接发布整个组件目录，应限制到明确允许的文件，避免将源码和无关文件一起暴露。

### F02 / P1：HTTP MCP 没有接入应用

位置：`web/server.py:63`、`agent/mcp.py:567`。代码创建了 `mcp_sub_app` 和 session manager，生命周期也运行了 manager，但 create_app 中没有挂载 sub_app，也没有使用已导入的 `MCPAuthASGIApp`。

实测 `POST /mcp` 为 404。源码直接调用 MCP 工具有效，不代表 HTTP MCP 可用。接回时需要同时连接认证包装，不能只补裸挂载。

### F03 / P1：页面定义副本改变数据事实来源

位置：`core/page_store.py:133`、`:178`；HTTP 对照 `web/server.py:496`。

PageStore 仅在定义文件位于包内 BUILTIN_DIR 时才调用业务处理器并拒绝写入。修改内置组件会在 instance/pages 生成定义副本；这时 PageStore 将其当成自定义数据，HTTP 却继续按 page_id 调用业务处理器。

复现过程：初始 HTTP/MCP 项目数均为 4；修改总览一个组件标题后，PageStore 读到 `{}`，HTTP 仍为 4；再提交满足展示 Schema 的项目数 999，写入返回成功并产生 `page:overview`；MCP 读到 999，HTTP 仍为 4。

应以业务处理器/资源能力判定事实来源，统一 PageStore、HTTP 和静态构建，不依赖定义文件位置。后端必须拒绝派生视图写入；`capabilities.writeData=false` 仅是前端提示，当前未能形成后端保证。

### F04 / P1：采集注册链路被数据库列数错误阻断

位置：`core/connections.py:51`；表结构 `core/db.py:281`；客户端 `plugins/collector_sdk.py:76` 附近。

site_kv 现有四列，注册使用无列名的 `INSERT INTO site_kv VALUES ('sources', ?, ?)`，SQLite 抛出 `table site_kv has 4 columns but 3 values were supplied`；HTTP 为 500。collector_sdk 先 register 再 ingest，因此标准采集客户端无法完成接入。

应显式指定插入列，并加入新库/迁移库的注册到上报读回验证。直接调用无 source_results 的旧版 ingest 可以成功，不能据此认定标准采集流程正常。

### F05 / P1：Cookie 写入链路与 CSRF 保护不一致

位置：`web/src/pages/Login.tsx:24`、`web/src/api.ts:129`、`web/auth.py:54`、`web/server.py:627` 附近。

登录页只交换 HttpOnly Cookie，request() 不发送 `X-Loomind-CSRF: 1`。Cookie 登录后，普通 claim/progress/data/edit/layout 写入会被后端拒绝。Bearer 模式不走 Cookie CSRF 检查，因此通过设置页保存 token 的用户可能暂时没有遇到这个问题。

另一方面，单独新增/删除组件接口仅检查 `_current_role`，没有调用 `_api_guard`；同一个 Cookie 在缺少 CSRF 头时新增组件仍成功。

应统一浏览器写请求头与所有写路由的 guard。当前前端也未按只读身份隐藏项目操作和编辑能力；页面 capabilities.saveLayout 恒为 true，不反映调用身份。

### F06 / P1：认领、实际 actor 与并发保护没有形成统一约束

位置：`core/db.py:618`、`:667`；`agent/mcp.py:40`；`core/schemas.py:34`；`web/auth.py:72`。

- A 认领项目后，B 仍可通过 progress 成功改写 doing；record_progress 未检查认领，也未检查 expected revision。
- HTTP release 的默认 by 为空，DB 只在 actor 非空时检查归属，因此空 by 可释放 A 的认领。
- HTTP progress 默认 by='web'，`release=True` 时 DB 特许 actor=='web' 释放其他 actor 的认领。
- MCP 的 by 优先于认证上下文；`X-Loomind-Actor` 也是调用方自报；共享 read/write token 未绑定独立 principal。
- force=True 只要求普通 write 权限；当前没有独立管理权限。

claim 的原子互斥和进度+事件事务值得保留，但它们没有解决业务更新的旧版本覆盖，也没有解决可信身份。需先明确人类覆盖与 Agent 协作规则，再在操作层实际执行。

### F07 / P1：AI 上下文信息不完整且缺少可核对版本

位置：`core/db.py:1428`；`agent/mcp.py:560`。

已存在 `/llms.txt` 和 MCP 同名 resource，HTTP 端点有 read guard；不是纯链接目录。但当前输出主要是项目四个摘要字段、开放决策问题/选项、想法摘要及连接健康。

隔离验证中，正文末尾标记、项目详情块、自定义页面记录及日程备注均不在上下文里。日程标题可能出现在近期事件，不能代替日程原始记录。想法与行动各截取 80 条，没有省略说明；没有资源 revision，生成时间也不能替代数据版本。

没有 `/llms-full.txt` 实现；访问该 URL 实际拿到 200 text/html 的 SPA 壳。MCP resource 的“Full plain-text export”说明与实际覆盖范围不符。

应从统一原始资源读取生成上下文，明确正文、关联、时间范围、截断与详细读取入口；在授权范围内覆盖自定义资源。无需另建 AI 数据库，也无需现在实现可选增量端点。

### F08 / P1：静态快照生成成功不等于静态页面可使用

位置：`web/src/page-system/transport.ts:11`、`page_system/workspace.py:105`、`web/src/App.tsx:18`。

构建器会写 `data-loomind-mode="static"`、workspace/pages.json、页面快照和相对 assets；前端却固定 isStatic=false，清单、主题及数据仍请求 `/api/v1/*`，也保留动态模式的页面行为。

需要恢复基于导出标记的只读快照读取。另需核对：动态自定义页的 KV 最新值目前未作为通用 snapshot 导出，普通 build 会读 data.json；`--snapshot` 只组装内置处理器数据。静态业务快照会序列化完整视图对象，当前只有显式页面选择，没有字段级导出范围或私密字段过滤；不能将它等同于已完成隐私验收。

### F09 / P1：项目关联决策在详情中消失

位置：`web/server.py:421` 对照 `core/db.py:1213`。

详情调用 `list_decisions(slug)`，但该函数唯一参数是 status，因此查询变成 `WHERE status='atlas-core'`。隔离库有 atlas-core 关联决策，详情仍返回 `decisions: []`。

应明确增加 project_slug 过滤，与 status='open' 分别传入。不能只在前端补字段解决服务端过滤错误。

### F10 / P1：想法补充操作破坏原有字段

位置：`core/db.py:942`、`:980`；HTTP 模型 `core/schemas.py:49`。

已有研究类型、proposal 阶段且关联项目的想法，只提交同标题和新正文，type 和 project 被写空，stage 回到 idea。正文是整体替换，不是追加；空正文/摘要又无法清空旧值。HTTP 写入的新想法来源仍固定为 mcp。

应按稳定 slug 接受明确的 update，区分字段未提供、显式清空和实际新值。保留 create 需要的默认值，避免在 update 套用同一套默认值。标题不能同时承担可变展示字段和唯一定位字段。

### F11 / P2：日程维护、原始时间和展示信息断开

位置：`core/db.py:1317`、`web/viewmodels.py:40`、`web/src/page-system/standard.tsx:187`。

当前只检查 date/title 非空，`not-a-date` 与 `88:99` 可进入存储；重复 date+title 会覆盖整条，省略 time/note 会清空旧值，并再次追加事件。没有稳定记录 id，改标题或日期会成为新记录。

日历视图只拿 date/title，忽略 time/note；标签先截到 12 字、每天只组装前三项，组件的 title 提示也只有截断文本，没有完整详情读取交互。月份只覆盖本月和下月。设计需要区分合理展示范围与原始数据丢失。

### F12 / P2：采集健康没有正确传到展示

位置：`core/connections.py:165`；`web/src/api.ts:92`；`web/src/pages/Connections.tsx:22`；`core/page_runtime.py:76`。

| 后端实际返回 | 前端读取 |
|---|---|
| health | status |
| consecutive_failures | failure_streak |
| last_report_at | heartbeat_at |
| source_ids | sources |

结果是状态标签、颜色、连续失败、心跳和来源绑定不能正确显示；reason/data_at 仍可显示。主扫描时用量适配只保留 totals/trend/sources，没有 data_at、采集健康或 retained_snapshot 标记，保留的旧数据可能继续表现成普通当前数值。趋势取最后 14 个有数据日期，不保证是连续近 14 天；组件提示仍写“近 14 天”。金额显示固定 USD，未遵循采集数据的 currency。收尾新增的 usage_data 提供更多视图字段，但仍未携带采集健康信息，详见第 9 节。

### F13 / P2：界面真正使用的编辑入口没有 CAS

位置：`web/src/page-system/PageHost.tsx:434`；`web/server.py:538`；`core/page_txn.py:222`；`core/page_store.py:295`。

独立 `/layout` 有 revision 检查，但 PageHost 保存的是 `/edit`。后者在文件锁内提交三份配置，却没有校验调用方读取的定义/布局版本，也不递增统一配置版本。相同旧 revision 的两次提交均返回 200，后提交覆盖前提交。

此外，`/edit` 使用 `.lock`，独立布局保存使用 `.layout.lock`，两者不是同一把锁，不能保证两类写入互斥。需统一页面配置锁和版本校验；已有补偿事务与数据/布局分离可继续复用。

### F14 / P2：basedOn 导致布局第二次保存失败

位置：`core/page_store.py:322`、`:326`、`:374`。

首次保存内置布局自动加入 basedOn。read_layout 又将它放在返回的 layout 内；写入验证虽允许该字段，但遍历时只跳过 revision/version，仍把 basedOn 当作必须为数组的断点。

实测第一次保存成功，读回 basedOn='0'，再次原样保存报 `[bad-breakpoint] 'basedOn' 必须是数组`。这会影响 MCP、PageClient 和独立 layout HTTP 入口。应只遍历 desktop/mobile 校验，元数据另行检查。

### F15 / P2：重复报告语义不足

位置：`core/connections.py:68`、`:124`。

同 plugin_id/report_id 的请求直接返回旧报告 duplicate=true，没有比较 payload 或状态。复现先提交 tokens=123，再用同 id 提交 999，第二次仍 200 成功，实际存储保持 123；不满足“重复请求内容冲突应明确失败”的目标。

报告只保留最近 100 条，去重也只查该表；被清理的 id 不能继续防重复。现有 collector_sdk 对同一份报告重试会保留 report_id，这部分可以复用。是否需要更长的幂等窗口，应按真实采集频率确定。

### F16 / P2：总览决策选项没有显示

位置：`page_system/pages/overview/page.json` 的 decisions.props.tags；`web/src/page-system/standard.tsx:56`。

配置是字符串 `tags: "options"`，类型声明也允许字符串，但 keys() 只接受数组，所以所有 options 被忽略。使用实际 List 组件进行 React 服务端渲染，问题标题存在，两个选项标记均不存在。应支持已声明的配置类型，并明确数组值应怎样展示，而不只是把数组强转成逗号字符串。

## 5. 已有保证与需要保留的实现

- 自定义整体写入必须提供非负整数 revision；SQLite `BEGIN IMMEDIATE` 内校验版本并提交。两个并发首次写入的实测结果为一个 revision=1、另一个 conflict。
- 自定义整体写入前执行完整 JSON Schema 校验；db.set_kv 禁止直接写 page: 前缀。
- 数据写入前后 page.json、binding.json、layout.json 的哈希未改变。
- claim 原子互斥、同 actor 续租、过期认领回收已有实现；progress 与事件在同一事务。
- 页面定义、绑定、布局、TSX 已分离；布局有原子文件替换，组件配置有补偿事务与中断恢复机制。
- PageHost 每 30 秒在页面可见时刷新，并在窗口获得焦点时刷新；组件可以请求 refresh。SSE 存在，但此宿主没有使用它，不必为符合文档额外承诺实时推送。
- 非法绑定路径、未知组件类型及组件渲染错误有显式处理。此次渲染问题是具体配置类型不匹配，不能据此否定通用绑定架构。
- 日历实际 `mobile[0].items[0].h=5` 会被后端拒绝，最小高度检查仍有效。

## 6. 与目标架构的差距

| 文档目标 | 当前状态 | 可复用基础 |
|---|---|---|
| 独立业务资源及 describe/schema/operations | 未实现；当前是页面登记和业务方法各自定义 | 业务字段、Pydantic、页面 purpose/when/schema、现有处理器 |
| data_kind / writable / write_via | HTTP 只有页面能力布尔值；MCP 缺少完整能力说明，后端存在 F03 绕过 | 现有 capabilities，业务处理器清单 |
| 自定义记录 create/update/delete/replace | 只有页面整体替换，没有 collection/id 级维护 | PageStore Schema 和资源 revision 事务 |
| 内置完整生命周期 | 项目字段/状态维护、想法按 id 更新/归档、决策关闭、日程取消等不全 | 现有业务专用函数与事务 |
| 上下文完整性、版本和范围说明 | 已有部分自动上下文；完整读取及省略说明不足 | render_llms_txt、已有业务读方法 |
| 统一 HTTP 数据契约 | 无 `/api/v1/data/...` 或等效独立资源操作协议 | 现有专用 API 和 PageClient，不必强制更换所有路径 |
| 通用业务 SDK | 未实现；已有 PageClient 与 collector_sdk | 鉴权/超时/序列化；采集端同 report_id 重试 |
| actor/source 与资源权限 | 共享 read/write token、自报 by/header；无资源级授权 | 现有 auth_role、事件 actor 和来源注册 |
| 幂等、版本与结构化错误 | 自定义整体 CAS 已有；内置无 revision；采集去重有限；错误格式混合 | PageError、operation_response、HTTP 状态处理 |
| 跨资源关联 | 想法单 project_slug、决策单 project_slug、项目 parent 及自由结构详情 | 现有稳定 id；无须现在引入知识图谱 |
| 维护 Skill | 已有 content-ops 与页面 Skill 分离；仍以 status/claim 开始，没完整上下文与版本冲突维护规则 | 现有 Skill 的维护判断与客观事实规范 |
| 增量上下文 | 未实现 | 文档明确为可选，不构成本次必须新增项 |

补充核对：

- `ttl_min`：DB 对正整数使用请求值，否则回退配置；HTTP 使用配置默认且限制 1–240，MCP 默认硬编码 30，无同样上限。两通道在自定义默认 TTL 或超大 TTL 时不等价。
- `by`：当前是实际认领归属和事件 actor，不只是展示信息；不能按文档目标继续信任任意自报值。
- `force`：当前绕过认领归属，仅 write 权限；`release`：progress 的 release 会尝试额外释放认领，且存在 web 特例。
- `stage_code`：支持 idea/developing/proposal/drafted/untriaged；与旧中文 stage 冲突会报错。未提供时默认 idea，这正是 F10 的部分原因。
- 想法 `type`：自由字符串，无已强制的类型枚举；不要将 stage 枚举误用为 type 枚举。
- 日程 `time`：仅字符串保存，实际没有 HH:MM 校验。
- `update`/`delete`/`replace`：当前并无统一操作契约，因此统一返回 resource/id/revision/data 也尚未成立；页面整体成功返回 shape/revision，不包含提交 data。
- `core/component_registry.py:38` 依赖仓库外层 `web/src/page-system/standard.manifest.json`，但 pyproject package-data 不包含该源码路径；源码目录运行与干净 wheel 安装可能不同。此项为打包静态审查发现，未进行 wheel 安装实测。
- HTTP CORS 的 allow_methods 不含 PUT/PATCH，跨源浏览器调用页面写接口会受限；普通 Python/设备 HTTP 客户端不受 CORS 影响。
- `web/src/api.ts` 对错误主要取 detail/error，不保留结构化 reason/current_revision；API 返回 detail 对象时可能显示为 `[object Object]`。SDK 与浏览器需要消费明确错误，不能仅依赖状态文本。

## 7. 验证结果与限制

| 检查 | 结果 | 如何解释 |
|---|---|---|
| Python 全量现有测试 | 19 passed、13 failed，69.85 秒 | 既包含真实问题，也包含旧契约测试，不能把 13 当成 13 个新故障 |
| 页面系统测试子集 | 16 passed、3 failed | 三项主要依赖旧的平数组布局假设；其中日历测试修改了 region.h，未修改 items 内组件高度 |
| 前端 TypeScript | `tsc --noEmit -p tsconfig.json` 通过 | 不能发现接口运行时 JSON 字段名错配 |
| 主题检查 | `npm run check:theme` 通过 | 不代表数据语义、交互和权限正确 |
| 隔离业务/API/MCP 直接调用探针 | 26 组观察结果写入证据文件 | 不依赖真实工作区业务数据 |
| List 真实组件渲染 | 标题存在、决策选项不存在 | 使用 esbuild 临时产物与 ReactDOMServer，不改主程序产物 |
| 独立布局读写 | 实际移动端小高度被拒绝；basedOn 第二次保存失败 | 避免把旧测试失败误判为高度保护失效 |

全量测试中的 HTTP MCP 404 与本次独立复现一致。多个页面测试仍断言 SSR 返回正文或旧 /login 跳转，当前 SPA 返回 HTML 壳，因此需重写为 JSON 契约与浏览器渲染测试。stdio 子进程和 export 测试仍使用 `python -m loomind`，本仓库模块名是 loomind_bench；本环境恰好存在旧 loomind，可能测试到其他安装。隐私词扫描也报告 README 词条命中，需与实际敏感数据检查分开。安全头测试暴露 SPA 壳直接返回、未经过内部 security_headers 中间件的问题（`web/server.py:717`）。

测试使用现有 Dashboard 虚拟环境；系统 Python 的 Babel 版本过旧，无法收集测试。沙箱内 AnyIO 线程唤醒持续挂起，HTTP 完整探针及全量回归经执行权限流程在沙箱外完成，数据库和模拟页面仍放在 /tmp。

未进行真实设备上报、真实 Agent 宿主初始化、浏览器逐页视觉验收、干净 wheel 安装或线上部署验证。动态页面数据读回与 TSX 显示字段已扫描，但不能将本次结果表述成所有浏览器交互均已端到端通过。

## 8. 设计文档实施前八项核对的直接答案

1. **字段、稳定 ID、业务副作用**：见第 3 节；现有业务表应继续作为事实来源，自定义 KV 保留。
2. **完整维护过程**：不足。想法同标题 upsert 已有，但不是安全局部更新；决策确认/关闭、日程取消等没有公开工具。
3. **派生视图及拒写**：六个内置页面由 business_data 计算；包内定义时拒写有效，产生实例副本后失效，必须修 F03。
4. **site_kv 的记录级维护基础**：已有事务和资源级 revision，技术上可在同一写事务内做读改验写；现有代码尚未实现记录操作及幂等契约。
5. **采集插件协议与可复用接口**：已有 register→ingest、report_id、心跳、来源绑定、快照协议和 collector_sdk；先修 F04，再验证真实程序全链路。
6. **身份认证与来源是否足够**：足以做整个工作区粗粒度读写；不足以可信地区分多个 Agent、外部采集器或限制资源授权。source='mcp' 还存在硬编码失真。
7. **哪些数据可生成上下文**：项目/想法/决策/行动的读方法、schedule KV、连接与采集快照均已可读；需纳入完整正文/详情、自定义资源、合理时间窗口、版本和省略说明。
8. **如何避免重构页面架构**：保留 PageHost、binding 和 TSX，统一底层业务资源/操作能力、修复各读入口的数据源判定；在隔离 workspace 比较原始存储、HTTP 页面数据、MCP 和上下文，并校验配置文件哈希不变。

建议以已复现的读写一致性、鉴权和接入故障作为修复依据，再确定最小资源定义、记录操作、完整上下文和 SDK 契约。无需为完成这些验证引入新数据库、队列、向量库或新的 Agent 调度服务。

## 9. 收尾期间工作区增量复核

主扫描和全量回归之后，外部继续修改 `core/page_runtime.py`、`web/src/page-system/standard.tsx` 及 webdist。本次审计保留这些改动，不将它们列为审计实施的修复。关键 F01–F16 的判断条件仍存在；List 的 keys() 未改变，新增用量适配仍未输出健康信息。

### F17 / P1：新增用量适配破坏现有图表和来源表输入

位置：当前工作区 `loomind_bench/core/page_runtime.py:60` 的 usage_data，尤其 `:189` 附近来源行和 `:207` 的 trend；对应 `page_system/pages/usage/page.json` 与 `web/src/page-system/standard.tsx:10`。

原实现将 days 中的对象转换成数字 `value=v.get('total',0)`；新增实现直接 `value=v`。当采集器返回 `days[date]={total:400}` 时，BarChart 接到的是对象，违反组件的 value:number 契约。针对现有 `test_usage_adapter_handles_collector_day_objects` 补跑得到 1 failed，明确显示 value 从 400 变为 `{total:400}`。

同一适配把来源行 tokens 改成人类可读字符串、cost 改成 `$0.00` 形式字符串；现有来源表仍对两列使用 compact/currency，formatValue 会拒绝非 number 输入。应保留原始数值字段并把格式化放在组件层，或者同步迁移页面声明、绑定及组件契约。旧来源表还读取 days 字段，新来源行未提供它。

新计算还把缺失/零 tokens 通过 `or 1` 转成展示值 1，并把占比最小强制为 1%，需要区分“防止除零的分母”和“显示的事实值”。这两项为新增代码静态检查发现，未单独进行界面验证。

增量前端 TypeScript 与主题检查再次通过，说明这类运行时 JSON 类型变化并不会被现有 TypeScript 编译挡住。原全量 19 passed/13 failed 是主扫描时的结果；增量单测的失败单独记录，未将两轮数字合并成一次全量结果。
