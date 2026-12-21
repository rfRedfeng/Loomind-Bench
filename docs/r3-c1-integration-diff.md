# R3 C1 · Git Tracker 接入差异清单

2026-12-21。以 A2 完成后的工作树为基线，记录把 Git 今日提交指标接入通用提供方所需的全部路径变化；Builder、操作分发、MCP/SDK、React 组件与 Skills 未新增任何 Git 名称分支。

## 按路径变更

| 路径 | 变更 | 归属 |
|---|---|---|
| `plugins/git-tracker/collector.py` | 配置时区（仓库 `timezone` 优先，其次顶层 `timezone`）、可选 `branch`（默认当前 HEAD）；按 committer 时间戳与分支可达范围精确统计当地自然日 `[00:00, 次日 00:00)`；新增 `commits_today`；不可用状态区分空仓库、缺分支、无效时区、日志失败与缺路径；保留旧 `commits` / `commits_30d` 字段 | 采集器 |
| `plugins/git-tracker/config.example.json` | 增加顶层 `timezone` 与示例仓库 `branch` | 配置示例 |
| `plugins/PROTOCOL.md` | 增加 Git 今日提交协议增量：字段、口径、缺失/零值、提供方资源 `git.<slug>`、隐私边界与兼容说明 | 协议文档 |
| `loomind_bench/core/git_provider.py` | 新增受信只读提供方 `git-tracker`：从最新快照派生每仓库 `commits_today.<slug>` 能力，声明单位 `commits` / `time_window=today` / `scope=repository`，读取返回标准投影状态；不返回路径、远端凭据、邮箱或提交正文 | 提供方（唯一业务实现） |
| `loomind_bench/core/providers.py` | `default_provider_registry` 注册 `GitTrackerCapabilityProvider`；目录缓存状态指纹纳入全部插件快照更新时间/状态，避免新采集后命中旧目录缓存 | 通用注册与缓存 |
| `tests/test_r3_c1_git_tracker.py` | 隔离临时仓库夹具：昨日 3 / 今日 15（含 00:00:00 与 23:59:59 边界）、合法零值、空仓库、缺分支、缺路径、无效时区、旧快照、重复上报；提供方目录授权隔离、预览/发布/ViewRef/HTTP/MCP 读取、停用恢复与撤权；断言指标不携带敏感字段 | 离线夹具与验收 |
| `plugins/README.md` | 采集器核对项补充自然日今日提交数 | 入口说明 |
| `docs/r3-development-plan.md` | C1 勾选与验证证据 | 计划记录 |

## 明确未修改的通用路径

- `loomind_bench/core/builder.py`、`operations.py`、`agent/mcp.py`、`sdk.py`、`capabilities.py` 无 Git 名称判断或专用分支；Git 指标通过 A2 的提供方绑定、契约摘要、预览、发布、回退与单指标读取通用路径工作。
- `web/src/**` 组件无 Git 专用代码；Metric 与 ViewRef 使用通用提供方展示与 B2 状态文案。
- `skills/**` 无需新增 Git 条目；通用能力发现与参数/拒绝规则见 `skills/loomind-page/SKILL.md`、`skills/loomind-content-ops/SKILL.md`。

## 口径与边界

- 单位：`commits`；时间窗口：`today`；作用范围：`repository`。
- 计数对象：从选定分支（或 HEAD）可达提交中，committer 时间戳落在当地自然日窗口内的数量；窗口左闭右开，包含 merge 提交。
- 同一快照重复上报只覆盖快照、不累加；没有新采集字段的旧快照显示 `data_unavailable/missing_today_metric`，不按 0 处理。
- 授权资源：每个仓库 `git.<slug>`；未授权仓库不进入目录、不可读取，Builder 预览与 ViewRef 返回 403；停用提供方时保留原引用并显示不可用，恢复后按原能力 ID 读取。
