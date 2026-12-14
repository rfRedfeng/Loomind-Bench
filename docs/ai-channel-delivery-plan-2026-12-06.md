# AI 通道分阶段实施方案

日期 2026-12-06。状态：阶段 D 核心隔离验收通过；阶段 E 的本地导出、组件打包和 wheel 检查通过，真实实例数据清点、公开字段策略及切换仍待执行。阶段 A 既有的 `server/discover` 检查在当前 MCP SDK 1.26.0 下未通过，待按实际 SDK 能力复核。结论覆盖临时合成数据、本地 ASGI 服务及本地前端构建，不代表已部署或完成线上/浏览器逐页验收。依据 [设计与现状核对](ai-channel-current-review-2026-12-06.md) 和[既有全数据对接设计](ai-channel-integration-plan.md)。本方案确定开工顺序、最小可交付范围及验收门槛。全量字段映射、用量统计口径和迁移清单继续使用既有设计。身份和阶段安排按本方案执行。

## 1. 交付目标与边界

让一个经过授权的 Agent 能先获得实际工作空间信息，再按稳定 ID 修改所需记录。一次提交应能在底层存储、HTTP、MCP、面板或 AI 上下文中读回，并能说明谁改了什么、基于哪个版本。

沿用单一 Python 服务、SQLite、现有业务表和 `site_kv`。同一操作由一处业务函数执行，HTTP 和 MCP 只负责协议适配，Python SDK 封装 HTTP。内置业务通过声明的操作维护事实，自定义资源可独立于页面登记。PageHost、`page.json`、`binding.json`、`layout.json` 和 TSX 继续负责展示。

```mermaid
flowchart LR
    UI[用户面板] --> HTTP[HTTP API]
    SDK[外部程序与 Python SDK] --> HTTP
    Agent[Agent] --> MCP[MCP]
    HTTP --> Access[资源授权与操作服务]
    MCP --> Access
    Access --> SQLite[(现有业务表与自定义 KV)]
    SQLite --> Read[授权快照读取]
    Read --> Views[页面视图与数据绑定]
    Read --> Context[TXT 与 JSON 上下文]
    Views --> UI
    Context --> Agent
```

## 2. 身份与权限方案

| 凭证 | 使用入口 | 权限 |
|---|---|---|
| 用户 `user_token` | 登录页交换现有签名 HttpOnly Cookie | 浏览器会话拥有工作空间完整权限，同一会话保存面板、主题和业务。查看及编辑不再另填 AI 令牌。Cookie 写请求保留 CSRF 和同源检查。 |
| AI `read_token` | REST / HTTP MCP Bearer | 授权范围内的业务读取、上下文和查询工具。 |
| AI `write_token` | REST / HTTP MCP Bearer | 继承读取能力，执行获准的业务操作。已有客户端先按兼容身份迁移。 |
| 独立 Agent 凭证 | REST / HTTP MCP Bearer，或受信任的 stdio 启动配置 | 凭证映射到稳定 `principal_id` 和资源授权。面板配置和覆盖他人认领分别以显式能力授予。 |
| 采集器凭证 | 采集 REST 接口 | 限所登记的插件和来源，校验来源归属。 |

共享 AI 令牌保留为兼容入口，分别映射到共享读、写身份。迁移前盘点配置类工具和采集器对旧写令牌的依赖，提供显式权限映射并验证替代凭证后再收紧。访问来源由服务端记录。旧 `by` 和调用头中的名称可作为显示标签，认领归属、强制操作和审计由已认证身份决定。

已完成的用户登录方式直接延用。会话接口后续补公开的 `principal_id` 和能力摘要，浏览器继续使用 Cookie，AI 使用令牌调用接口。资源权限同样应用于精确读取、上下文输出、报告历史和 SSE。SSE 对有权限的订阅者发最小变更提示，页面仍可用聚焦刷新和轮询兜底。上线前盘点旧 URL 令牌的使用情况，迁移到 Bearer 后关闭该兼容方式。

## 3. 统一业务协议

| 入口 | 用途 |
|---|---|
| `GET /api/v1/data` | 列出当前身份可见资源和允许的操作。 |
| `GET /api/v1/data/{resource}/definition` | 原始 Schema、操作约束、版本要求和上下文策略。 |
| `GET /api/v1/data/{resource}` | 按资源规定的范围、过滤和游标读取。 |
| `GET /api/v1/data/{resource}/records/{id}` | 按稳定标识读取记录及版本，自定义集合按声明的 collection 定位。 |
| `POST /api/v1/data/{resource}/operations` | 调用声明过的业务操作或自定义集合增删改。 |
| `GET /llms.txt`、`GET /llms-full.txt`、`GET /api/v1/context` | 从同一授权快照生成默认文本、完整文本及结构化上下文。 |
| 原页面、业务和采集接口 | 保留兼容路径，逐项改用同一授权与操作层。 |

登记表区分原始资源、单资源兼容页面和只读派生视图。资源定义声明数据 Schema、操作输入、字段权限和输出范围。JSON 配置只引用后端登记的处理器或受控自定义集合。派生页面返回 `data_kind`、实际可用的 `write_via`，保存布局继续使用独立的 `config_revision`。

业务写入使用以下规则：

- 自定义集合的 `create/update/delete` 按稳定 ID 操作。服务端为新记录生成 ID，或接受经过唯一性校验的外部标识。更新只改传入的声明字段，内嵌对象按字段 Schema 定义替换。整体写入显式调用 `replace`。
- 自定义资源沿用资源级 revision。内置记录按需增加记录级 revision，认领的所有权和业务版本分别校验。更新、删除和替换要求 `expected_revision`。兼容请求中的 `revision` 作为别名，两值冲突返回 422。
- 重试使用生成于调用方的稳定 `request_id`。在已认证身份、资源和操作范围内保存请求内容指纹及提交回执。同 ID 同内容返回同一提交结果，内容变化返回 409。回执保留时间独立于最近报告的展示窗口。
- 事实写入、必要事件、版本推进和幂等回执使用同一 SQLite 事务。业务处理器复用这次事务的连接。通知在提交后发送。读取接口使用统一快照构造资源或视图，时间敏感状态附 `as_of` 和有效范围。
- 成功返回 `ok/resource/id/revision/data`。版本冲突返回 `reason: revision_conflict`、当前版本和重读指引。客户端收到 409 后重读、比较、重新提交。旧接口兼容期间保持可解析的错误语义。

第一条自定义验收链路采用 `reading` 资源及 `/records` 集合。即使没有面板，也能创建一条阅读记录、按 ID 补充备注、读取版本并删除测试记录。MCP 和 HTTP 操作使用相同 Schema 与事务。需要展示时再给页面加入绑定。

## 4. 实施顺序与通过条件

| 阶段 | 状态 | 工作 | 通过条件 |
|---|---|---|---|
| **A. 现有入口和数据边界** | **核心隔离验收通过；discovery 待复核** | 建立隔离副本和源/产物清单。将页面、组件和自定义静态文件发布收敛到允许的产物及访问规则。将 HTTP MCP 挂到鉴权包装后。统一内置视图的数据源及拒写判定，修采集注册 SQL 和项目决定过滤。沿用已通过的用户会话和面板事务。 | 原隔离记录包含 MCP 2026-07-28 `server/discover`。本轮在已安装的 MCP SDK 1.26.0 重跑时，该方法返回请求校验错误；工具列表、常规 `tools/call` 和采集链路需按 SDK 实际支持范围复核。原记录未覆盖 stdio、真实采集源、线上实例和浏览器视觉验收。 |
| **B. 统一操作最小闭环** | **隔离验收通过** | 新增资源登记和 Principal 解析，抽出授权、Schema、版本和回执公共逻辑。首批支持 `reading` 集合和一个内置项目进度操作。提供实际 HTTP 和 MCP 入口、最小 Python SDK 适配。 | 同一阅读记录经 HTTP、MCP、SDK 读回一致。并发写只有一个版本成功。重复提交返回原提交回执；相同请求 ID 不同内容冲突。业务、事件、版本、编号和回执同事务提交或回滚。浏览器登录后可直接写入。 |
| **C. 内置业务全量维护** | **核心操作及隔离验收通过** | 逐项接入项目/认领/详情、想法和笔记、决定、日程、行动项；接入按插件隔离的采集权限和独立回执；保留旧 HTTP/MCP 写入口作为适配器。对需要新增稳定 ID 的旧记录做可重跑迁移。 | 按原始 ID 可维护已存字段。缺省字段保持原值。决定关闭后阻塞状态一致，日程改期及取消保留身份和来源，项目覆盖认领有专用操作和事件。 |
| **D. 页面、整体上下文和外部使用** | **核心授权上下文及隔离验收通过** | 已补各页来源及数据/定义/绑定/布局版本、连接健康、用量原始快照及日程详情。实现按资源授权的 TXT/JSON 上下文、明确省略和资源分页。增加 Agent 先读上下文、精确读、按期望版本写入并读回的工作流程文档与 SDK 入口。现有采集器保持兼容并使用插件隔离上报令牌。 | 临时数据验证页面版本元数据、正文/笔记/详情/结论/日程备注读取、授权范围过滤、分页和用量空/失败/过期状态。日历视图保留备注、时区、来源并隐藏已取消事项。未访问 8496 或真实采集源。 |
| **E. 导出、安装和切换** | **本地隔离验收通过；真实实例和公开字段策略待完成** | 静态快照经 `PageStore` 读取所选页面最新提交值，附版本/来源/文件哈希清单；标准组件清单改为包内唯一源，前后端构建校验兼容副本与 renderer。真实实例旧数据核对、公开字段级脱敏策略、备份恢复演练和切换仍待完成。 | 本地验证所选页面、最新数据值、离线文件、子目录 URL 解析及干净 wheel 读取/写入。当前导出明确标记 `private_workspace` 并包含选中页面全部字段，因此**不能作为公开发布包**。最终切换还须完成完整旧数据清单、字段策略、恢复和真实实例读回。 |

### 阶段 A 本轮实现记录

- 新增独立的私有静态资源路由，只提供已登记页面的脚本、自定义组件的 `component.json`/`index.js`，以及限定类型的自定义视觉资源；这些入口要求读取身份。原 `instance/pages`、`instance/components` 和自定义静态目录不再整目录挂载。
- HTTP MCP 以精确 `/mcp` 路由进入现有鉴权 ASGI 包装。内置业务视图按后端页面 ID 注册事实来源，`PageStore` 不再以定义文件位置决定读写能力；视图处理器错误不会被当成“无处理器”回退到 KV。
- 首轮隔离检查发现 MCP 页面工具未向 `PageStore` 传入 Agent locale，导致总览文案与 REST 有差异；现已通过 `read_data(..., locale=lc)` 统一。修复后实例覆盖定义场景下 HTTP 与 MCP 数据相同。
- 采集注册 SQL 显式列出 `site_kv` 字段，并在更新时推进 revision。项目详情按 `project_slug` 过滤决定，同时保留 `list_decisions(status)` 的现有调用形式。
- 验收记录：`tests/test_ai_channel_phase_a.py`、`tests/test_user_session.py`、`tests/test_page_system.py`、`tests/test_panel_editor.py`、`tests/test_theme_packages.py` 合计 44 项通过。临时 Uvicorn + SQLite 另通过 9 项 HTTP MCP/REST 检查；`collector_sdk.deliver()` 使用合成报告完成注册/上报/读回。未连接 8496、真实采集源、stdio 宿主或干净 wheel。

A 阶段的静态产物保护和事实来源修复可独立交付；本轮 B 阶段新增的资源写入口只按已实现的 Principal 权限开放。包含复杂数据迁移的改动从 C 阶段开始逐项实施和验收。后端新增职责拆在认证、资源、操作、读取/上下文和 SDK 模块内，避免继续扩大已有服务入口文件。允许的页面及组件产物须与实例登记匹配，带业务数据的原始文件和备份不进入产物路由；新增上下文路径接入服务端路由并排除 SPA 回退。

### 阶段 B 本轮实现与验收记录

- 资源登记在 `core/resources.py`；`custom.reading` 使用 `site_kv['resource:custom.reading']` 和递增 `reading-0001` ID，`projects` 仅开放精确读取与进度操作。共享校验、授权、版本 CAS、幂等回执和事务事件在 `core/operations.py`；事件追加服务端入口 `source`、稳定 `principal_id` 和仅供展示的 `actor_label`。
- HTTP 入口为 `/api/v1/data`、资源 definition/read/records 和 operations 路由；MCP 增加 `loomind_data`，并将旧 `loomind_progress` 接入期望版本和请求 ID 校验。Python SDK 位于 `loomind_bench.sdk`。认领归属按 Principal ID 检查，`by` 只作显示标签；强制释放需要 admin 能力。
- 浏览器继续用已签名会话 Cookie 和 CSRF。旧 `/api/v1/progress` 对浏览器保留兼容；Agent 写入必须提供 `expected_revision` 和 `request_id`。共享 AI 读写令牌按既有兼容身份映射。
- 验收记录：`tests/test_ai_channel_phase_b.py` 5 项通过，覆盖 CRUD/删除、单赢家并发更新、同 ID 幂等与内容冲突、回执/事件/编号回滚、HTTP+Streamable MCP+SDK 一致读回、项目进度跨入口去重、AI 只读拒写和浏览器一次登录写入。另有 `tests/test_page_system.py` 21 项、私有资源与采集兼容 2 项、用户会话 1 项通过。数据全部在 pytest 临时目录；HTTP 走 ASGI transport，未启动外部端口，也未连接 8496。
- 兼容性复核：`tests/test_ai_channel_phase_a.py` 与 `tests/test_user_session.py` 合并运行结果为 3 项通过、1 项失败。失败测试使用的 `server/discover` 请求不在当前 MCP SDK 1.26.0 的请求模型中，返回请求校验错误；本轮记录为阶段 A 的待复核项，不计入阶段 B 通过数。

### 阶段 C 本轮实现与验收记录

- 内置资源注册在 `core/resources.py`；领域处理拆分到 `core/business_ops/`：项目与详情、认领、想法与笔记、决定、日程和行动项。公共事务助手在 `business_ops/common.py` 统一执行 Principal 授权后的期望版本检查、幂等回执、事实变更、事件和提交后通知；新增数据写入均可经 HTTP、MCP 和 SDK 的同一操作路由完成。
- 项目详情按 ID 合并并保留未提交字段；问题/资料及历史日程补入稳定递增 ID。项目归档保留子记录并释放自己的认领。认领版本在释放后继续递增，只有 admin 可以覆盖释放他人认领。决定使用 open/resolved/withdrawn 转换，resolve 保存确认依据并在同一事务改变 blocking 查询结果。日程列表按资源 revision 写入，重复标题不合并，改期/取消保留原 ID 和来源。想法改名不改变 slug，笔记使用原始整数 ID 和独立 revision。
- 采集配置增加 `auth.collector_tokens`；采集令牌仅能为对应 plugin 上报，不能注册插件或写业务资源。最近 100 条展示历史与 30 天采集回执分开保留；相同 report ID 换内容返回冲突。`collector_sdk.py` 增加可选 `report_token_env`，旧 `token_env` 仍兼容注册和上报。
- 旧 `/api/v1/claim`、`release`、`progress`、`ideas`、`decisions` 和 MCP `loomind_claim/release/progress/idea/decision/schedule/project_detail` 已转成共享操作服务的兼容适配器。SDK 增加对应领域客户端，保留 `client.data` 和 `client.projects.progress` 入口。
- 隔离验收：`tests/test_ai_channel_phase_c.py` 8 项通过，覆盖字段保留、笔记 ID、决定阻塞闭环、认领 owner/admin 边界、日程改期/取消、行动项状态、项目详情及可重复迁移、采集隔离令牌/回执和旧 HTTP/MCP 适配。与阶段 B 及阶段 A 已选兼容用例合并运行 16 项通过。所有数据库使用 pytest 临时目录，HTTP 使用 ASGI transport，未访问 8496 或真实采集源。
- UI 基线回归：`tests/test_page_system.py`、`tests/test_panel_editor.py`、`tests/test_theme_packages.py` 合计 40 项通过。
- 旧 `TestClient` 套件启动在 `mcp_session_manager.run()` 时未完成启动握手，本轮中止该组测试并用 ASGI transport 验证本次改动的 HTTP 路径；MCP SDK 1.26.0 的 `server/discover` 已记录为阶段 A 待复核。未在此轮声称完成 stdio、线上实例或浏览器视觉验收。

### 阶段 D 本轮实现与验收记录

- 授权快照拆在 `core/context_snapshot.py`，只读取 Principal 获准且登记为上下文资源的数据；包含页面来源、定义/绑定/布局版本、数据版本指纹、用量原值与健康、连接健康和完整日程记录。`GET /api/v1/context` 返回 JSON；`/llms.txt` 提供摘要，`/llms-full.txt` 提供完整文本。数组结果带 `offset/limit/total/next_offset`，并明确越权省略及凭证/部署字段排除范围。
- `pages`、`connections`、`usage` 作为只读资源接入 HTTP/MCP/SDK 同一读取登记。用量状态能表达 empty、failed、partial、stale、unverified、ok，并保留失败期间的旧快照和最近错误。SDK 增加 `client.context()`；`loomind://context` 和 `loomind://llms.txt` 使用当前 MCP Principal 生成授权内容。
- 页面目录只输出来源、数据依赖和不含路径的版本信息。`usage` 页面同时暴露原始采集值、快照时间和健康字段。日历投影与组件保留日程备注、时区、来源和稳定 ID，按原始本地日期/时间显示，并过滤取消项。Agent 工作流程记录在 [AI 工作区读写流程](ai-channel-agent-workflow.md)。
- 隔离验收：`tests/test_ai_channel_phase_d.py` 5 项通过；页面系统及阶段 D 相关回归合并 26 项通过。较宽回归首轮为 57 项通过、2 项失败，失败来自新增用量元数据时漏传 `locale`；修复后覆盖阶段 D 和页面系统的重跑结果为 26 项通过。`compileall`、`git diff --check` 均通过。
- 前端 `pnpm run build` 的 TypeScript 检查和 Vite 构建通过，已更新安装用 `webdist` 产物。Vite 报告主 JS chunk 约 523 KB，略高于 500 KB 提示阈值。未访问 8496、线上部署、真实采集源或真实浏览器会话；阶段 A MCP `server/discover` 与 stdio 复核仍待处理。

### 阶段 E 本轮实现与验收记录

- `page_system/static_export.py` 按显式页面列表合并内置与实例定义，避免同 ID 覆盖页重复导出。`--snapshot` 逐页走 `PageStore.read_data()`，包含内置业务视图和自定义页 KV 的最新提交值；文件模式仍不初始化数据库。失败时不留下半成品，已有目标目录拒绝覆盖。
- 每份导出附 `export-manifest.json`：选中页面/资源、定义/绑定/布局/数据版本、时间、引用组件、范围说明和每个产物的 SHA-256。组件注册表只写被选中的组件。数据中发现凭证形状字段即中止。主题与页面绑定分别保存，未复制 site 配置、数据库或源路径。
- 静态包当前保留所选页面全部字段，manifest 的 `audience` 明确为 `private_workspace`；实现没有声称公开字段已脱敏。公开用途和真实旧数据字段清点需基于用户确认的数据副本逐项制定，本轮未连接 8496。
- 标准组件权威清单为 `loomind_bench/page_system/component-manifest.json`，Python 注册表和前端 renderer 均从此文件读取；`web/src/page-system/standard.manifest.json` 作为兼容副本由前端构建脚本比对，同时检查 renderer ID、尺寸约束。该清单已纳入 wheel 的 package-data。
- 验收：阶段 E 新增 6 项通过；A–E、用户会话、面板编辑器、主题和页面系统合并为 67 项通过、1 项失败。唯一失败是既有 `server/discover` 请求不属于 MCP SDK 1.26.0 的模型，与阶段 A 已记录问题一致。新建 wheel 安装到 `/tmp` 后，不依赖仓库 `web/src`，发现 15 个组件、3 个主题、6 个内置页，并完成临时自定义页 revision 0→1 写入/读回。
- `pnpm run build` 通过；Vite 主 JS 约 523 KB，仍高于 500 KB 提示。子目录检查验证相对资源与 workspace URL 可正确解析；未做真实浏览器验收。阶段 E 尚缺完整旧数据清单、公开字段策略、恢复演练、真实实例切换与切换后读回。

## 5. 上下文、页面和数据保留

- **先建立认知。** 默认文本含可用于思考的实际业务内容。日程和日志使用明确时间窗口，容量限制说明已纳入与省略的资源、范围和后续读取入口。完整端点覆盖当前身份获准且实际保存的内容。超过响应上限时给明确分页办法。
- **区分读取权限与数据内容。** TXT 和 JSON 共用快照、权限和版本，凭证、配置原文及敏感采集字段排除在外。可信维护规则与业务记录正文分开。Agent 的归纳和关联建议保留来源及待确认状态。
- **核对六个业务页及管理页。** 总览和详情使用项目、认领和决定的同一事实；想法页保留正文与笔记入口；日历保留完整日程；动态由已提交事件构成；用量消费健康、统计时间及金额单位；连接页使用后端真实健康字段；设置沿用用户会话。现有绑定路径先兼容，新增字段同时更新 Schema 与组件。
- **保护历史与自定义资源。** 迁移保存原始值、旧 ID 映射与关联。对已有实例定义、KV、插件快照逐份盘点。重复或异常旧数据进入迁移报告，导出按显式资源和字段范围生成。自定义记录先用 KV 与资源级 CAS，出现明确负载需求后再评估数据库分表。
- **控制首期外延。** 先交付单语言 Python SDK 和一个运行中的采集实例。增量上下文、多语言 SDK、队列和搜索索引由真实使用需求触发。

## 6. 测试与切换清单

| 要验证的场景 | 证据与通过条件 |
|---|---|
| 入口与身份 | 隔离验证 401/403、合法 Cookie/CSRF、AI 读写、采集边界、stdio 和真实 HTTP MCP 会话，含工具列表、调用、资源读取。 |
| 数据一致读回 | 对照同一操作的 HTTP 和 MCP 响应、SQLite 已提交值、事件、版本及页面/上下文片段。写入前后配置文件哈希一致。 |
| 首次写和并发 | 先后读同一 revision，执行两次竞争写；仅首次提交成功。尝试从内置视图写数据，返回拒绝且没有遗留 KV。 |
| 幂等与失败 | 模拟提交后响应丢失、旧版请求、同 ID 不同内容、事务中途故障和历史报告清理。观察回执、版本、事件和来源一致。 |
| 旧数据与静态 | 在副本执行迁移预检与重复迁移，核对计数、稳定 ID、关联和字段保留。使用最新版 KV 导出，再核对过滤结果、离线入口、子目录及 wheel。 |
| 上线和回退 | 先备份 SQLite、实例配置、页面文件及部署产物。恢复演练在隔离实例完成。8496 切换后验证登录、权限和必要读回；生产写入或数据修复按具体变更单独验收。 |

第一批交付应附入口清单、权限矩阵、隔离验收记录、兼容说明和回退路径。先运通可信、可追踪的最小读写链路，再按阶段补齐覆盖面。
