# Loomind 外置采集接口统一设计

采集上报只保存该采集器的快照、来源覆盖和健康状态。`kind: ideas` 等业务外观不再触发全局记录导入；需要写业务记录时，由具有对应资源权限的调用方使用统一操作接口，保留版本、幂等和审计。既有业务数据不因升级而删除。

协议版本：`1.0`。本文是外置采集器、服务端、网页与 agent 的共同约定，适用于 Loomind v2 动态服务。旧版静态生成脚本的六态规则不作为本协议实现。

## 1. 职责与数据流

外置采集器负责读取本机、SSH 主机、文件或外部服务，并如实描述采集结果。调度频率由用户通过 cron、systemd timer 或本机任务配置；看板不启动采集器，也不执行注册信息中的命令。

```mermaid
sequenceDiagram
    participant C as 外置采集器
    participant A as Loomind API
    participant D as SQLite
    participant U as 网页 / Agent
    C->>A: POST /plugins/{id}/register
    A->>D: 注册插件、绑定来源
    C->>C: 只读采集
    C->>A: POST /ingest/{id}（报告 ID、状态、快照）
    A->>D: 原子记录运行态、历史、可用快照
    A-->>C: 接收结果（含 duplicate）
    U->>A: GET /connections 或 loomind_connections
    A->>D: 读取快照与运行态
    A-->>U: 按当前时间计算健康状态
```

所有 HTTP 路径均以 `/api/v1` 为前缀。请求使用 `Content-Type: application/json`。接口字段的机器可读类型定义以服务端 `/openapi.json` 为准。

## 2. 身份与鉴权

- `plugin_id`：一个独立上报实例的稳定 ID。多台机器请使用不同 ID，例如 `git-desktop`、`git-server`，避免覆盖快照。
- `source_id`：全站唯一的逻辑来源 ID。一个插件可负责多个来源；一个来源只能绑定一个插件。
- 两种 ID 均匹配 `[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}`，区分大小写。
- 注册使用工作区写令牌；上报可使用专属采集令牌。健康查询、历史查询、MCP 查询需要读权限。
- 开启鉴权时，站点配置可为每个 `plugin_id` 配置 `auth.collector_tokens`。该令牌只允许向对应插件上报，不能注册插件、读取业务数据或修改项目。注册时仍使用 `token_env`（默认 `LOOMIND_WRITE_TOKEN`）；上报可用 `report_token_env` 配置独立环境变量，未配置时沿用 `token_env`。
- 旧式站点写令牌仍可兼容注册和上报。关闭站点鉴权时，API 允许匿名写入；公网部署应开启鉴权并配置采集令牌。
- Cookie 写请求沿用站点 CSRF 校验；插件使用 Bearer 时无需 CSRF 头。

独立调用时，用 SDK 的 `register()` 按需注册，再用 `build_report()` 和 `send_report()` 使用专属采集令牌发送报告。`send_report()` 返回服务端回执；重复发送同一报告必须保留原报告对象及报告 ID。在隔离实例中可用[用量演示脚本](usage-tracker/demo.py)上报合成数据，再按[连接核验步骤](README.md)检查数据连接和用量页。

## 3. 注册与来源绑定

`POST /api/v1/plugins/{plugin_id}/register`

```json
{
  "schema_version": "1.0",
  "name": "桌面 Git 采集器",
  "heartbeat_timeout_seconds": 3600,
  "stale_after_seconds": 86400,
  "sources": [
    {"id": "desktop-git", "name": "桌面项目仓库", "scope": "配置清单内的 Git 分支、工作区与提交记录", "note": "只读采集"}
  ]
}
```

| 字段 | 必填 | 约定 |
|---|---|---|
| `schema_version` | 否 | 默认 `1.0`，其他版本返回 422 |
| `name` | 是 | 插件显示名，1–200 字符 |
| `heartbeat_timeout_seconds` | 否 | 默认 3600，范围 30–2592000；两次有效新上报允许的最大间隔 |
| `stale_after_seconds` | 否 | 默认 86400，范围 30–31536000；数据时间允许的最大年龄 |
| `sources` | 否 | 默认空数组，最多 1000 项；每项需 `id`、`name`，可选 `scope`、`note` |

注册是幂等 upsert：同插件可更新显示名、阈值和来源说明；省略旧来源不会删除绑定。已有未绑定的同 ID 来源可被绑定；属于其他插件的来源返回 409，整次注册回滚。当前没有远程解绑或删除接口，迁移所有权由实例管理员处理。

注册来源写入 `site_kv.sources`，`mode` 固定为 `auto`。人工维护和计划接入的来源继续通过实例 seed/导入配置为 `manual`、`planned`。重复导入来源清单时，`set_kv` 会保留已注册绑定。注册不会触发采集，也不会证明来源已连通。

成功返回：

```json
{"ok": true, "schema_version": "1.0", "plugin_id": "git-desktop", "sources": ["desktop-git"]}
```

## 4. 统一采集上报

`POST /api/v1/ingest/{plugin_id}`

```json
{
  "schema_version": "1.0",
  "report_id": "92b27dba-6575-481a-a6bd-f2c660938c39",
  "collected_at": "2026-12-04T15:00:00+08:00",
  "data_at": "2026-12-04T15:00:00+08:00",
  "status": "ok",
  "error": "",
  "source_results": [
    {"source_id": "desktop-git", "status": "ok", "data_at": "2026-12-04T15:00:00+08:00", "count": 12, "error": ""}
  ],
  "payload": {"projects": {}}
}
```

上例时间是格式示意；实际运行必须使用真实采集时间。

| 字段 | 必填 | 语义 |
|---|---|---|
| `schema_version` | 否 | 默认 `1.0` |
| `report_id` | 新客户端应提供 | 1–128 字符的单次报告 ID，推荐 UUID；网络重试必须复用原 ID 和请求体 |
| `collected_at` | 新客户端应提供 | 本轮采集完成时间；必须是带时区的 ISO 8601 时间 |
| `data_at` | 否 | 快照所代表的数据时间；省略时采用 `collected_at`。读取旧导出文件时应传生产方时间，而不是假装文件刚生成 |
| `status` | 否 | `ok`、`partial`、`failed`、`heartbeat`；默认 `ok` |
| `error` | 否 | 可操作的诊断原因，默认空串；避免包含 token 或原始敏感日志 |
| `payload` | 否 | 插件业务快照，JSON 对象，默认 `{}` |
| `source_results` | 否 | 最多 1000 个来源结果；新客户端应上报本轮实际尝试的各来源 |

`source_results` 每项：`source_id` 和 `status` 必填；可选 `data_at`、非负整数 `count`、`error`。来源状态仅允许 `ok`、`partial`、`failed`。`data_at` 省略时继承顶层数据时间。`count: 0` 是合法的成功空结果，`count: null` 表示未知。

约束：

- 顶层 `ok` 不能包含失败/部分失败的来源；顶层 `failed` 不能包含可用来源结果，有可用来源时应使用 `partial`。
- 来源必须已注册给本插件，否则返回 409；同一报告内不能重复来源 ID。
- 本轮未列出的来源保留上次结果，独立计算超时；不会根据插件整体状态推断为成功。
- 任一采集/数据时间超过服务端当前时间 300 秒以上，返回 422。
- 带 `collected_at` 的采集报告若早于此前接受的采集时间，返回 409，避免迟到报告覆盖新状态。旧请求未带时间时不能获得这一保护。
- 未知请求字段和非法状态返回 422。

### 4.1 状态与写入语义

| 上报状态 | 含义 | 快照写入 | 计数行为 |
|---|---|---|---|
| `ok` | 所有实际采集项成功，包括合法的零结果 | 替换本插件快照 | 最近完整成功时间更新，连续非完整成功归零 |
| `partial` | 有可用结果，也有失败 | 替换为本次可用快照，不执行字段级自动合并 | 连续非完整成功加一，完整成功时间不更新 |
| `failed` | 本轮没有可用结果 | 保留上一份快照，忽略本次 payload | 连续非完整成功加一 |
| `heartbeat` | 插件进程存活，本轮没有业务采集 | 不改变快照、数据时间、来源结果或采集状态 | 不改变失败计数、最近成功时间 |

心跳只能携带协议字段、报告 ID、采集时间和空诊断；不得携带非空 `payload`、`source_results` 或 `data_at`。心跳只能避免插件被判上报超时，不能把失败状态变为成功，也不能延长来源结果或快照的新鲜度。

成功返回 `200`：

```json
{"ok": true, "schema_version": "1.0", "plugin_id": "git-desktop", "report_id": "...", "status": "ok", "updated_at": "2026-12-04T15:00:02+08:00", "duplicate": false}
```

这里 `ok: true` 表示服务端接受了报告；`status` 才是采集器报告的结果。失败采集报告被接受也返回 200。

### 4.2 原子性、重试与历史

- 注册和每次上报各自使用 SQLite `BEGIN IMMEDIATE` 事务。
- 快照、运行态、来源结果、历史及回执在同一上报事务中提交；不在上报事务中写业务表，失败则整体回滚。
- `(plugin_id, report_id)` 在 30 天回执窗口内去重，回执与最近 100 条展示历史分开保留。相同内容重试返回 `duplicate: true`，不再写快照或续期；同 ID 换内容返回 409。
- 每插件保留最近 100 次报告，包含心跳，仅保存诊断元数据，不保存历史业务 payload。展示历史淘汰不会清除有效回执；回执过期后，客户端不得再用旧 ID 执行新采集。
- 按接收顺序返回历史；`updated_at` 是服务端接收时间，不能代替 `data_at`。
- `collector_sdk.py` 对网络错误、超时、HTTP 429/5xx 最多尝试三次，使用相同请求体；401/403/409/422 不自动重试。

## 5. 健康查询与状态判定

- `GET /api/v1/connections`：插件、来源、阈值、诊断和插件状态数量汇总。
- `GET /api/v1/plugins/{plugin_id}/reports?limit=20`：最近报告，`limit` 范围 1–100。不存在的插件返回空历史。
- MCP 工具 `loomind_connections`、资源 `loomind://connections`：与 REST 同一份健康视图。
- `/llms.txt`：包含插件健康摘要与来源绑定。
- `/connections`：服务端渲染页面，通过 SSE 处理新上报，并每分钟重新计算超时。

查询不会返回业务 payload；快照由使用它的业务模块读取。`/healthz` 仍只检查服务端数据库及运行环境，不表示采集器健康。

响应结构：

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-04T15:00:02+08:00",
  "summary": {"ok": 1},
  "plugins": [{
    "plugin_id": "git-desktop", "name": "桌面 Git 采集器", "registered": true,
    "health": "ok", "reason": "采集成功且数据未过期",
    "heartbeat_timeout_seconds": 3600, "stale_after_seconds": 86400,
    "last_report_at": "2026-12-04T15:00:02+08:00",
    "last_success_at": "2026-12-04T15:00:02+08:00",
    "data_at": "2026-12-04T15:00:00+08:00", "snapshot_at": "2026-12-04T15:00:02+08:00",
    "report_status": "ok", "error": "", "consecutive_failures": 0,
    "recent_collection_count": 1, "recent_success_rate": 1.0,
    "retained_snapshot": false, "source_ids": ["desktop-git"]
  }],
  "sources": [{
    "id": "desktop-git", "name": "桌面项目仓库", "mode": "auto", "plugin_id": "git-desktop",
    "scope": "配置清单内的 Git 分支、工作区与提交记录", "note": "只读采集",
    "health": "ok", "reason": "采集成功且数据未过期", "health_scope": "source",
    "last_report_at": "2026-12-04T15:00:02+08:00", "last_success_at": "2026-12-04T15:00:02+08:00",
    "data_at": "2026-12-04T15:00:00+08:00", "count": 12, "error": "", "consecutive_failures": 0
  }]
}
```

`summary` 仅统计插件，不含来源。`recent_collection_count` 与 `recent_success_rate` 基于最近 100 条保留报告中的采集报告计算，排除心跳；完整成功率为 0–1，无采集时为 null。`last_success_at` 表示最近一次完整成功；`snapshot_at` 表示最近可用快照的接收时间。来源的 `health_scope: registration` 表示还没有独立采集结果，`source` 表示存在独立结果。

插件状态按下面顺序确定，命中即停止：

1. 无协议运行态：仅有导入快照为 `unverified`，仅有注册为 `empty`。
2. 距最近新上报时间 **大于** 超时阈值：`offline`。
3. 最近采集状态为失败/部分失败：`failed` / `partial`。
4. 无可用快照：`empty`。
5. 无数据时间：`unverified`。
6. 数据年龄 **大于** 新鲜度阈值：`stale`。
7. 其他：`ok`。

来源先判断 `manual`、`planned`，再判断未绑定插件的 `unbound`；插件上报超时则来源为 `offline`；否则按自己的最近结果套用上述超时/失败/过期规则。未上报独立来源结果时为 `empty`。因此插件正常不保证所有来源正常，插件心跳正常也不保证来源仍在采集。

Agent 使用数据前应检查来源状态及数据时间：`ok` 表示采集成功且未过期，不代表业务结论已被验证；`partial` 需要结合来源结果；其他异常状态应在回答中说明数据缺失或旧快照的限制。

## 6. 插件 payload 约定

外层协议统一；业务 payload 按插件用途定义，服务端不对任意插件业务字段做统一推断。

| 插件 / 业务 | 关键 payload | 当前消费者 |
|---|---|---|
| `git-tracker` | `projects: {slug: {is_repo, commits, commits_today, ...}}` | 项目动态，默认固定读取 `git-tracker`，再回退 `legacy-evidence`；`commits_today` 由 R3 通用提供方读取 |
| 用量 | `sources`, `days`, `day_cost`, `models`, `agent_models`, `totals` | 用量页，插件 ID 由 `usage_plugin_id` 配置 |
| 想法同步 | `kind: "ideas"`, `items: [...]` | 通用想法同步，不依赖插件 ID |
| 版本 / CI | `artifacts`, `ci` | 保存快照，当前未提供专用核心消费页面 |

自定义 ID 的 Git 插件可以注册、上报和查健康，但不会自动合并进现有动态页。多实例业务合并需要单独的聚合器。想法同步仅对 `ok` / `partial` 执行；重复报告不会重复触发。`partial` 时调用方应提供完整的可用快照，服务端不会自动补回缺失字段。

### Git 今日提交聚合（R3 增量）

`plugins/git-tracker/collector.py` 在保留旧 `commits`（最近 12 条）与 `commits_30d` 字段的同时，为每个仓库新增 `commits_today`：

```json
{
  "status": "ready",
  "reason": "ok",
  "value": 15,
  "unit": "commits",
  "time_window": "today",
  "timezone": "Asia/Shanghai",
  "date": "2026-12-21",
  "branch": "main",
  "commit_time": "committer",
  "reachable_scope": "branch"
}
```

- 口径：按配置时区（仓库 `timezone` 优先，其次采集器顶层 `timezone`）的当地自然日 `[00:00, 次日 00:00)`，统计选定分支（仓库 `branch` 可选）可达提交中 committer 时间戳落在窗口内的数量；窗口起始含、结束不含。未配置 `branch` 时使用当前 HEAD 所在分支。
- 缺失/不可用：仓库不存在、空仓库、分支不可解析、时区无效或 `git log` 失败时 `status` 为 `data_unavailable`、`value` 为 `null` 并给出 `reason`；合法仓库当天 0 条为 `status: "ready", value: 0`。旧快照缺少 `commits_today` 时提供方显示暂无样本，不推算为 0。
- 提供方：`loomind_bench/core/git_provider.py` 注册 `git-tracker` 能力提供方，每个仓库暴露只读投影 `git-tracker:projection:commits_today.<slug>`，资源 `/api/v1/data/git.<slug>`（授权 grants 需包含 `git.<slug>`）。列表、读取与 UI 状态均经通用提供方路径，不在 Builder、运行时或组件中按 Git 特判。
- 隐私：新指标只含计数、日期、时区、分支与口径，不携带仓库磁盘路径、远端凭据、作者邮箱或提交正文。
- 兼容：旧上报仍可读取（缺少 `commits_today` 时不可用而非 0）；重复上报按服务端快照幂等覆盖，不累加。`tests/test_r3_c1_git_tracker.py` 使用隔离临时仓库提供昨日/今日、零值、空仓库、跨午夜、失败、重复上报与旧快照夹具。

## 7. 用户接入步骤

1. 从 `plugins/*/config.example.json` 复制配置到实例私有目录，填写实际路径与采集参数。
2. 设置 `server_url`、`token_env`、`plugin_id`，并通过 `registration` 配置来源 ID、说明和阈值。
3. 执行 dry-run，检查状态、错误、来源结果与脱敏情况。
4. 正式运行一次；内置插件会先注册，再提交同一协议的报告。
5. 用健康查询确认插件与来源均符合预期，再按需求配置调度。

```bash
python3 plugins/git-tracker/collector.py --config instance/git-tracker.json --dry-run
python3 plugins/git-tracker/collector.py --config instance/git-tracker.json
curl -fsS http://127.0.0.1:8130/api/v1/connections \
  -H "Authorization: Bearer $LOOMIND_READ_TOKEN"
```

内置插件依赖 Python 标准库及同目录树下的 `plugins/collector_sdk.py`，无需导入服务端包。复制插件时应保留目录结构及此文件。真实上报中 `failed` 会以进程退出码 1 结束；dry-run 只输出报告、不联网，退出码为 0。插件无法读取自身配置或无法连到服务端时，无法保证送达失败报告，最终由服务端按超时判定。

内置插件默认把配置中的输入集合视为一个来源；`registration.sources` 中的来源得到相同的集合结果。需要逐仓库或逐文件健康度时，应使用自定义采集器生成独立 `source_results`。Git 插件缺少仓库或必要命令失败、用量来源读取失败、笔记目录不存在、版本/CI 文件缺失均会明确报失败或部分失败。空笔记目录和零 token 用量可以是合法成功。

Git 和笔记的 `data_at` 表示读取时确认的状态；对于 CI 产物或用量导出文件，生产时间与本轮读取时间是不同概念，客户端应尽可能提供可信的生产方时间。内置用量插件优先使用带时区的 `data_at` / `generated_at` / `generated`，本地 JSON 导出缺少这些时间时使用文件修改时间；多个输入取最旧的已知时间。版本/CI 插件使用 CI 报告文件修改时间。没有可信生产时间的命令输出仍使用本轮采集时间；需要更强的新鲜度保证时，应自定义采集器。

### 最小自定义采集器

将脚本放在 `plugins/` 下，复用 `collector_sdk.py`；读取自己的数据时捕获错误并发送失败报告：

```python
import json
from pathlib import Path
from collector_sdk import build_report, deliver

cfg = json.loads(Path("instance/my-collector.json").read_text())
try:
    data_file = Path(cfg["data_file"])
    payload = json.loads(data_file.read_text())
    report = build_report(payload)  # 读取缓存文件时应额外传 data_at=真实生产时间
except Exception as exc:
    report = build_report({}, status="failed", error=str(exc))
raise SystemExit(deliver(cfg, "my-collector", report))
```

配置结构与示例配置一致；`registration.sources` 用来声明这个快照的来源。需要多来源独立结果时，设置 `report["source_results"]`，SDK 会保留调用方提供的结果。

## 8. 错误码、兼容与迁移

| HTTP 状态 | 含义 | 用户处理 |
|---|---|---|
| 200 | 注册成功或报告接受，可能 `duplicate: true` | 检查采集 `status` 和健康视图 |
| 401 | 未认证 | 检查 Bearer token 与鉴权配置 |
| 403 | 没有写权限，或 Cookie CSRF 失败 | 使用写 token；浏览器遵循 CSRF 约定 |
| 409 | 来源归属冲突、未注册的来源结果、采集时间倒序 | 修正注册映射/时间，生成新报告，不盲目重试 |
| 422 | 字段、版本、状态、ID、时区或未来时间非法 | 按 OpenAPI 修正请求 |
| 429 / 5xx / 网络错误 | 限流、服务故障或传输失败 | 对同一报告执行有限次退避重试 |

旧 `{status, error, payload}` 请求继续接受；缺少 `report_id` 时服务端生成 ID，但客户端重试无法去重；缺少可信时间时为 `unverified`。旧插件可以不注册而上报，使用默认阈值，但不会自动绑定来源。

数据库升级仅新增注册、运行态、来源运行态及报告历史表；不会把旧 `plugin_data.status=ok` 自动转成真实采集成功。旧静态 JSON 导入得到的快照也显示为待验证，需完成注册和新协议上报后才能建立新的健康证据。来源 ID 的绑定需显式配置，不能依靠插件名猜测。

新的采集器应按完整 v1 协议接入。上线前至少验证：注册冲突、成功、零结果、部分失败、完全失败、失败保留快照、上报中断超时、心跳不刷新数据、重复报告去重、旧报告拒绝、读写权限和来源独立结果。
