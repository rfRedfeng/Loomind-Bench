# R3 A0 基线与成本度量记录

重建夹具与复跑：`PYTHONPATH=. python examples/r3/measure_a0.py`。全部为隔离临时工作空间中的合成数据，未复制真实实例、凭据或私人仓库信息。夹具时钟冻结在 2026-12-15 10:30（Asia/Shanghai）。

## 基线夹具

- 工作空间甲：3 条任务（2 未完成、1 已完成）；今日 1200 tokens，累计 2000；2 个同名项目「核心引擎」；7 条进展。
- 工作空间乙：两个同类任务集合，隐藏项目不可被读者发现，停用 Usage 模块。
- 原始合成数据快照 SHA-256：`2d18fdd73a124083ae55ae5d6df85626e838b1ec6aa6d696dedccf467486c35f`

## 三轮重放结果

场景：`query` = `loomind_data(usage read)`；`create` = `loomind_data(dataset.daily_tasks create)`；`patch` = `loomind_app(mode=patch 局部修改预览)`。口径：紧凑业务 JSON 字节为工具返回业务对象的 UTF-8 紧凑序列化字节；传输字节为独立 MCP 客户端单次工具调用 HTTP 响应体字节（固定声明进程内回放无 HTTP 传输，记未测）；耗时只计单次场景工具调用，不含独立客户端初始化/预热发现；宿主输入、输出 Token 因无真实宿主模型记未测，留待 E1 真实宿主盲测。

| 方式 | 场景 | 会话 | 成功/轮次 | 重试 | 人工修正 | 工具调用 | 紧凑业务 JSON 字节（每次） | 传输字节（每次） | 耗时中位数 ms | 宿主输入 / 输出 Token |
|---|---|---|---:|---:|---:|---:|---|---|---:|---|
| 固定声明回放（进程内） | query | cold | 3/3 | 0 | 0 | 3 | 2278/2278/2278 | 未测 | 1.789 | 未测 / 未测 |
| 固定声明回放（进程内） | query | warm | 3/3 | 0 | 0 | 3 | 2278/2278/2278 | 未测 | 1.68 | 未测 / 未测 |
| 固定声明回放（进程内） | create | cold | 3/3 | 0 | 0 | 3 | 348/348/348 | 未测 | 1.965 | 未测 / 未测 |
| 固定声明回放（进程内） | create | warm | 3/3 | 0 | 0 | 3 | 348/348/348 | 未测 | 1.797 | 未测 / 未测 |
| 固定声明回放（进程内） | patch | cold | 3/3 | 0 | 0 | 3 | 619/619/619 | 未测 | 1.445 | 未测 / 未测 |
| 固定声明回放（进程内） | patch | warm | 3/3 | 0 | 0 | 3 | 619/619/619 | 未测 | 1.3 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | query | cold | 3/3 | 0 | 0 | 3 | 2278/2278/2278 | 6212/6212/6212 | 8.966 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | query | warm | 3/3 | 0 | 0 | 3 | 2278/2278/2278 | 6212/6212/6212 | 8.332 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | create | cold | 3/3 | 0 | 0 | 3 | 344/344/344 | 960/960/960 | 9.317 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | create | warm | 3/3 | 0 | 0 | 3 | 344/344/344 | 960/960/960 | 8.657 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | patch | cold | 3/3 | 0 | 0 | 3 | 618/619/617 | 1613/1615/1611 | 8.484 | 未测 / 未测 |
| 独立 MCP 客户端（Streamable HTTP /mcp） | patch | warm | 3/3 | 0 | 0 | 3 | 619/619/619 | 1615/1615/1615 | 8.391 | 未测 / 未测 |

说明：cold 为每次使用全新隔离工作空间与会话进程（独立客户端每轮重新启动服务、初始化和调用一次）；warm 为同一工作空间与同一会话连续执行三轮。`create` 在 warm 会话中会累计新增任务，但不改变返回结构。

## R2 旧应用、总览引用与授权快照

- 旧版应用：`daily-work`（每日工作），视图 ['open-tasks', 'today-tokens']，config_revision `97d6a6edeb76032a`，固定声明规范哈希 `763fa4605c8c809442923f41d99def6e9b513d4e5cab2d575a403a314e53857b`。
- 旧版总览引用：`daily-work.today-tokens` → status=ready，value=1200，unit=tokens，time_window=today。
- 授权快照：reader 主体 `agent:agent_ro`，权限 ['read']，资源 grants ['dataset.daily_tasks', 'usage']。

### 停用 Usage 前后的可见来源与返回

| 通道 | 停用前 | 停用后 |
|---|---|---|
| Builder 目录（授权 reader） | 数量 4；{'core.datasets:dataset:daily_tasks': 'ready', 'usage:projection:today_cost': 'ready', 'usage:projection:today_tokens': 'ready', 'usage:projection:total_tokens': 'ready'} | 数量 4；{'core.datasets:dataset:daily_tasks': 'ready', 'usage:projection:today_cost': 'capability_unavailable', 'usage:projection:today_tokens': 'capability_unavailable', 'usage:projection:total_tokens': 'capability_unavailable'} |
| MCP loomind_data(usage) | health=ok，today=ready/ok，value=1200，2185 B | health=ok，today=capability_unavailable/disabled，value=None，2257 B |
| 旧版 Python SDK builder.discover() | 数据源 ['dataset.daily_tasks']；组件 6；1601 B | 数据源 ['dataset.daily_tasks']；组件 6；1601 B |
| MCP loomind_app(action=discover 旧无参) | 数据源 ['dataset.daily_tasks']；组件 6；1601 B | 数据源 ['dataset.daily_tasks']；组件 6；1601 B |

## 未测范围

- 宿主模型报告的输入/输出 Token 与真实外部宿主盲测未测（真实宿主盲测归 E1）；本次未启动任何模型。
- 固定声明回放与独立 MCP 客户端均为确定性程序回放，不等同真实宿主首轮成功率。
