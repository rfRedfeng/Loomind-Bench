# 语义发现与关联审阅

本文说明现有可选语义模块与关联审阅。独立 Model 插件的迁移目标见[架构稿 E3](architecture-2026-12-09/README.md#e)。SQLite 保存项目、想法和待办的原始业务记录。可选的 sqlite-vec 组件为这些记录保存可重建的向量，检索只返回标题、短片段、排序和带版本的来源。联想提案另存理由、限制、验证步骤和人工审阅状态。相关排序只用于发现资料。

## 是否需要启用

能用 ID、字段或已有记录回答时直接读取。需要跨项目寻找相似资料时再考虑语义检索。先说明处理范围、模型位置、成本与误命中，未获外发授权时保持本地或关闭。禁止把检索排名自动写成已确认事实。

## 配置现有模块

基础安装继续使用 `pip install .`。需要向量组件时安装 `pip install '.[semantic]'`，并提供已部署且得到授权的 OpenAI 兼容 Embedding 端点。Bench 不启动模型进程。

在实例自己的 `site.json` 中加上以下配置，并把模型名、维度、资源范围换成实际值。

```json
{
  "semantic_search": {
    "enabled": true,
    "endpoint": "http://127.0.0.1:11434/v1/embeddings",
    "model": "your-embedding-model",
    "dimensions": 384,
    "resources": ["projects", "ideas", "actions"],
    "allow_external": false
  }
}
```

默认只接受回环端点。远端端点需要 HTTPS、`allow_external: true` 以及明确授权的 `resources`。检索文字和选中资源的有界文本投影会发往该地址。如果端点需要凭据，通过 `token_env` 指定环境变量名。使用需要输入前缀的模型时可配置 `document_prefix` 和 `query_prefix`。改变配置中的模型名、维度、文档前缀或端点后，重启服务会补建新索引。同名模型就地更换权重时需要显式重建。

## 索引更新

启用后，HTTP 和独立 MCP 服务都会在后台补建已有记录。新增、修改、归档和删除会在原业务事务中登记资源与记录 ID。业务事务提交后，后台批次才会读取记录和调用 Embedding。写入无需等待向量生成。整理前后的记录内容相同且模型相同时，后台可沿用已有向量。

处理中断会保留待更新记录，重启后继续。连接失败时后台会退避重试，并继续清理已归档或删除的向量。源记录发生变更后，旧版本立即退出查询结果，新向量完成前可能看到覆盖不完整。关闭组件后重新启动会停用变更登记。各服务进程应使用同一数据库对应的站点配置。

以下命令用于离线维护和手动排查，日常写入无需运行。

```bash
loomind semantic sync --config instance/site.json
loomind semantic sync --config instance/site.json --resource ideas --id idea-id
loomind semantic purge --config instance/site.json --resource ideas --id idea-id
loomind semantic rebuild --config instance/site.json
```

`sync` 按记录版本及内容 Hash 补建，默认每次处理 32 条，最多 64 条。重复运行直到 `remaining` 为 0。只改状态等非投影字段时可沿用已有向量。当前实现每个资源最多扫描 2,000 条，超过上限会显示覆盖不完整。`rebuild` 清理范围内的派生索引，然后补建第一批。向量行不存标题和正文，删除索引不删除业务记录。基础功能在端点故障或扩展缺失时继续运行，语义请求返回明确的不可用原因。

## 使用

旧 Dashboard 在设置中提供「发现与联想」。登录后输入检索词，或从检索结果点「查找相似」。可打开来源查看项目、想法或待办。结果区域显示索引覆盖，来源被修改、归档、删除或撤权后，旧向量不再作为当前候选返回。

Agent 通过现有 `loomind_data` 调用以下操作。HTTP 对应 `POST /api/v1/data/context/operations`，Python SDK 对应 `Client.search()` 和 `Client.similar()`。这些操作使用读取权限，搜索范围同时受实例配置与调用者权限约束。

```json
{"resource_id":"context","operation":"search","data":{"query":"如何定位偶发的遥测丢帧","resources":["projects","ideas","actions"],"limit":5}}
```

```json
{"resource_id":"context","operation":"similar","data":{"source":{"resource":"ideas","id":"idea-id"},"resources":["projects","actions"],"limit":5}}
```

Agent 读取来源后可提出关联。以下 ID 和版本是示例，应替换为业务读取或检索返回的来源。HTTP 对应 `POST /api/v1/data/associations/operations`，读取用 `GET /api/v1/data/associations`。

```json
{
  "resource_id": "associations",
  "operation": "create",
  "request_id": "hypothesis-001",
  "data": {
    "source": {"resource": "ideas", "id": "idea-id", "revision": 1},
    "target": {"resource": "actions", "id": "action-id", "revision": 2},
    "rationale": "确定性回放可能重现偶发的采样丢帧。",
    "limitations": "需要保留原始输入顺序。",
    "verification": "回放同一份样例两次，对比丢帧位置。"
  }
}
```

登录后的用户可在「关联提案」里写意见并确认或驳回。确认针对关联本身。原项目、想法和待办仍由各自入口维护。普通 Agent 凭据不能以文本代替人的确认。定向读取旧关联时可能看到 `freshness: stale`，当前提案列表不会把它作为有效关联。语义检索关停后仍可读取和审阅已有候选。按 ID 和版本去重及写入回执使用现有操作机制。

本阶段覆盖自动更新、语义排序和有版本的联想审阅。外部资料增量读取见新基线 R2，语义质量评估见 R3，定期整理由 R5 的外部宿主验证。

实现参考 [sqlite-vec Python 指南](https://alexgarcia.xyz/sqlite-vec/python.html)、[余弦距离函数](https://alexgarcia.xyz/sqlite-vec/api-reference.html#vec_distance_cosine)及 [Ollama 兼容接口](https://docs.ollama.com/api/openai-compatibility#v1-embeddings)。

## 合成样本验收

在一个新演示实例中运行 `loomind seed --config <site.json> --file examples/semantic/seed-zh.json`，再启动服务。样本有 7 个项目、12 条想法和 8 条待办。验收使用本机 CPU 上的 `intfloat/multilingual-e5-small` INT8 ONNX 版本，384 维，查询前缀为 `query: `，文档前缀为 `passage: `。模型权重约 113 MiB，初次批量向量化的模型进程峰值内存约 554 MiB。模型只用于验收，项目的安装包不包含权重和推理依赖。[模型资料](https://huggingface.co/intfloat/multilingual-e5-small)

通过 MCP 在全部 12 条想法中查找中文问题的预先选定目标。

| 中文查询 | 目标记录 | 排名 |
|---|---|---:|
| 怎么把现场的输入带回工位，让那个不常发生的读数丢失再出现？ | `packet-replay` | 12 |
| 三次上报都没到，能不能自动叫醒值守人员？ | `gap-alert` | 1 |
| 记录值慢慢偏了，怎样借一个准确的仪表调回来？ | `calibrate-sensors` | 1 |
| 出差时没信号，怎样在笔记本里按词查设备说明？ | `offline-handbook` | 2 |
| 设备恢复联机后把刚才没打出来的工单接着印 | `printer-offline` | 1 |
| 月底我想知道哪些类别花的钱比预计多 | `invoice-tags` | 1 |
| 不用鼠标一个一个跳过输入框，怎么检查顺序？ | `keyboard-order` | 1 |
| 接口版本升级前，怎么知道旧调用方会不会缺少一个键？ | `schema-diff` | 1 |

从三个想法在全部 8 条待办里查找跨项目目标。报文回放 → 复现漏报排第 1，支出归类 → 月末核对超支排第 1，离线手册 → 断网时查操作步骤排第 6，打印机离线待办排在该组首位。用第一组候选完成了 MCP 提案、面板确认并从 MCP 读回的闭环。

该次本地验证没有运行手动同步。启动后自动覆盖 27 条记录，模型处理首批约 324 毫秒，8 次中文查询的 MCP 往返中位数约 14 毫秒。经 MCP 新增和修正记录后首次观察到对应索引分别约 0.41 和 0.51 秒，物理删除后清理约 0.51 秒。以上来自一次小样本，仅用于核验功能和记录误命中。

较早的英文演示使用 `examples/semantic/seed.json` 与 MiniLM-L3 量化 ONNX 权重，三次英文改写查询均命中首位。正式 Agent 的上下文成本、独立数据集上的召回率和外部来源覆盖仍需另行验收。
